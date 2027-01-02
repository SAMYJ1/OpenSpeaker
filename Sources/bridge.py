"""Local wake, post-wake speech gate and subscription voice session lifecycle."""

import asyncio
import json
import time
from collections import deque

from live_tasks import NativeVoice
from overlap import Overlap
from session import BridgeError
from stock import StockWake
from terminal import Terminal, beep_pcm
from wakeword import END, NATIVE, VOICE, WAKE


class Window:
    def __init__(self, mode, seconds):
        if mode not in ("chat", "each", "auto") or seconds not in range(30, 61):
            raise ValueError("请检查对话模式及追问时间。")
        self.mode = mode
        self.seconds = seconds
        self.reset(0)

    def reset(self, now):
        self.woke = now
        self.last = now
        self.early = False
        self.got_response = False

    def speak(self, now):
        if not self.got_response and now - self.woke < 0.85:
            self.early = True
        self.last = now

    def replied(self, now):
        self.got_response = True
        self.last = now

    @property
    def one(self):
        return self.mode == "each" or (self.mode == "auto" and self.early)

    def remaining(self, now):
        return max(0, self.last + self.seconds - now)


class Engine:
    def __init__(
        self,
        terminal: Terminal,
        detector,
        client,
        emit,
        mode="chat",
        seconds=45,
        cue=True,
        live_class=None,
        duplex=None,
        overlap_recognizer=None,
        turn_model=None,
        stock_recognizer=None,
        session_limit=180,
    ):
        self.session_limit = session_limit
        self.io = terminal
        self.can_send = getattr(terminal, "can_send", None)
        self.discard_input = getattr(terminal, "discard_input", None)
        self.det = detector
        self.detect_in_call = getattr(detector, "in_call", detector.push)
        self.codex = client
        self.emit = emit
        self.cue = cue
        self.make_live = live_class or (lambda c, s, a: NativeVoice(c, s, a, None, controls=False))
        self.window = Window(mode, seconds)
        self.state = None
        self.live = None
        self.connecting = None
        self.buffer = deque(maxlen=18)
        self.recent_audio = 0
        self.ignore_until = 0
        self.out_speech = False
        self.prev_voice = False
        self.utterance = 0
        self.ended = False
        self.num_wakes = 0
        self.last_wait = None
        self.playing = False
        self.now = time.monotonic
        self.fault = None
        self.cue_after = 0.0
        self.duplex = duplex
        self.barge_count = 0
        self.turn_model = turn_model
        self.overlap_recognizer = overlap_recognizer
        self.overlap = None
        self.after_reply = None
        self.native_input = False
        self.native_confirmed_response = False
        self.native_overlap = False
        self.stock_busy = False
        self.stock_until = 0.0
        self.activity = getattr(detector, "activity", detector.push)
        self.stock_guard = StockWake(stock_recognizer) if stock_recognizer else None

    def in_session(self, pcm):
        flags = self.detect_in_call(pcm)
        if self.live and self.stock_guard and not flags & (NATIVE | END):
            self.stock_guard.push(pcm, bool(flags & VOICE), playing=self.playing or self.out_speech)
        return flags

    @property
    def native(self):
        return bool(getattr(self.live, "native", False))

    def state_change(self, name):
        if self.state != name:
            self.state = name
            self.emit("state", name)

    def start(self):
        self.state_change("standby")

    def signal(self, name, value):
        if not self.live or self.ended:
            return
        if self.can_send and not self.can_send():
            self.release_audio()
            return
        if name == "failed":
            self.fault = BridgeError(value)
            return
        if name == "stockWake":
            self.release_audio(stock=True)
            return
        if name == "nativeEnd":
            self.emit("voiceEnd", True)
            self.release_audio()
            return
        if name in (
            "taskInfo",
            "taskError",
            "taskWorking",
            "handoff",
            "recallSent",
            "desktopCommand",
            "desktopReply",
        ):
            self.emit(name, value)
            return
        if name == "nativeInput":
            self.native_input = bool(value)
            if value:
                self.native_confirmed_response = False
                if self.out_speech:
                    self.native_overlap = True
                    self.barge_count += 1
                    self.emit("barge", self.barge_count)
                    self.emit("overlap", "live")
            else:
                self.window.last = self.now()
                if self.native_overlap:
                    self.emit("overlap", "")
                    self.native_overlap = False
            return
        if name == "assistant" and self.native:
            self.native_confirmed_response = True
        if name == "speaker":
            self.emit("speaker", value)
            return
        if name in ("user", "assistant"):
            self.emit(name, value)
            return
        if name == "resumed":
            self.utterance = 0
            self.window.last = self.now()
            self.state_change("listening")
            return
        if name == "ready":
            now = self.now()
            self.window.last = now
            if self.cue and getattr(self.live, "defer_cue", False):
                self.cue_after = now + 0.38
            elif self.cue and not self.prev_voice and not self.utterance:
                self.io.write(beep_pcm())
                self.ignore_until = now + 0.22
                self.playing = True
            self.state_change("listening" if not self.utterance else "waiting")

    def remote(self, pcm):
        if not self.live or self.ended or not self.live.active:
            return
        if self.can_send and not self.can_send():
            self.release_audio()
            return
        now = self.now()
        if not pcm:
            return
        peak = max(map(abs, memoryview(pcm).cast("h")), default=0)
        if peak > 125:
            if self.native:
                self.live.channel_tasks.output()
            if not self.out_speech:
                self.buffer.clear()
                self.prev_voice = False
                if self.duplex:
                    self.duplex.begin()
                    if not self.native:
                        self.det.reset()
                if self.native:
                    self.emit("speaker", "原生全双工 · GPT-Live")
                self.state_change("speaking")
            self.out_speech = True
            self.recent_audio = now
        if self.out_speech and now - self.recent_audio < 0.28:
            if self.duplex and not getattr(self.io, "render", None):
                self.duplex.render(pcm, self.io.pending())
            self.io.write(pcm)
            self.playing = True
        if self.out_speech:
            self.ignore_until = max(self.ignore_until, now + self.io.pending() + 0.12)

    async def connect(self, live):
        try:
            await asyncio.wait_for(live.connect(), 32)
        except asyncio.CancelledError:
            raise
        except BridgeError as err:
            self.fault = err
        except TimeoutError:
            self.fault = BridgeError("连接超时，请检查网络和 Codex 登录。")
        except Exception as err:  # noqa: BLE001 - external session failures must stop the input path
            self.fault = BridgeError("订阅语音连接异常 · " + type(err).__name__)

    def wake(self, now):
        self.window.reset(now)
        self.native_input = False
        self.native_confirmed_response = False
        self.native_overlap = False
        self.utterance = 0
        self.ended = False
        self.num_wakes += 1
        self.buffer.clear()
        self.det.reset()
        self.prev_voice = False
        self.out_speech = False
        self.last_wait = None
        # Bind callbacks to this wake only. A late receipt from a released
        # session cannot start playback or a handoff in a subsequent one.
        generation = self.num_wakes

        def current(callback):
            def deliver(*args):
                if self.num_wakes == generation:
                    callback(*args)

            return deliver

        self.live = self.make_live(self.codex, current(self.signal), current(self.remote))
        if self.can_send and hasattr(self.live.mic, "gate"):
            self.live.mic.gate = self.can_send
        self.state_change("connecting")
        self.connecting = asyncio.create_task(self.connect(self.live))

    def drop_overlap(self):
        if self.overlap:
            self.overlap.close()
        if self.overlap or self.after_reply:
            self.emit("overlap", "")
        self.overlap = None
        self.after_reply = None

    def release_audio(self, *, stock=False):
        # Silence output and discard queued audio before awaiting network or
        # task cleanup. A late response must not start the speaker again.
        self.ended = bool(self.live)
        self.cue_after = 0
        self.buffer.clear()
        self.drop_overlap()
        if self.stock_guard:
            self.stock_guard.reset()
        if self.live:
            if self.native:
                self.live.mic.paused = True
                self.live.channel_tasks.suspend()
            elif hasattr(self.live, "suspend"):
                self.live.suspend()
            self.live.mic.clear()
        self.io.flush()
        if self.discard_input:
            self.discard_input()
        if self.live and hasattr(self.io, "end_call"):
            self.io.end_call()
        self.playing = self.out_speech = self.prev_voice = False
        if stock:
            self.stock_busy = True
            self.stock_until = self.now() + 4.0
            self.det.reset()
            self.emit("stock", True)

    def during_reply(self, pcm, now):
        # Keep playback and the echo reference alive until a full utterance
        # warrants an interruption. Nothing here is sent to a model or a task.
        clean = self.duplex.process(pcm) if self.out_speech else self.duplex.residual(pcm)
        flags = self.in_session(clean)
        if flags & NATIVE:
            self.release_audio(stock=True)
            return
        if self.overlap:
            if flags & END and self.duplex.echo < 0.56:
                self.release_audio()
                return
            voiced = bool(flags & VOICE)
            self.overlap.push(clean, self.duplex.near_speech(voiced) if self.out_speech else voiced)
            return
        prior = self.duplex.consider(clean, flags & VOICE, flags & (END | NATIVE | WAKE))
        if not prior:
            return
        if flags & END:
            self.release_audio()
            return
        rec = self.overlap_recognizer or getattr(self.live, "recognizer", None)
        if rec and self.turn_model:
            self.overlap = Overlap(rec, prior, self.turn_model)
            self.emit("overlap", "listening")
            self.window.last = now

    def release_playback(self, now):
        self.out_speech = False
        if self.duplex:
            self.duplex.stop_playback()
        self.io.flush()
        self.playing = False
        self.det.reset()
        self.buffer.clear()
        self.prev_voice = False
        self.window.replied(now)
        self.utterance = 0
        self.ignore_until = now + 0.09

    def send_followup(self, turn):
        self.emit("overlap", "")
        self.utterance = 1
        self.state_change("waiting")
        self.live.submit_overlap(turn)

    def cut_answer(self, now):
        self.live.interrupt()
        self.barge_count += 1
        self.emit("barge", self.barge_count)
        self.io.flush()
        self.duplex.stop_playback()
        self.out_speech = False
        self.playing = False
        self.ignore_until = 0
        self.prev_voice = False
        self.buffer.clear()
        self.window.replied(now)
        self.utterance = 0

    def resolve_overlap(self, now, finished):
        before = self.overlap.hint
        item = self.overlap.poll()
        if not item:
            if self.overlap.hint != before:
                self.emit("overlap", self.overlap.hint)
            return False
        if item.kind == "pause":
            self.after_reply = None
            if not finished:
                self.cut_answer(now)
            else:
                self.release_playback(now)
            # Do not reset VAD, the candidate, or its audio on an early pause.
            self.state_change("listening")
            self.emit("overlap", "paused")
            return False
        paused = self.overlap.paused
        self.overlap.close()
        self.overlap = None
        self.duplex.rearm()
        self.det.reset()
        if paused:
            self.window.replied(now)
            if item.kind in ("keep", "stop"):
                self.emit("overlap", "")
                if item.kind == "stop":
                    self.emit("user", item.text)
                self.state_change("listening")
            else:
                self.send_followup(item)
            return False
        if item.kind in ("keep", "later"):
            if item.kind == "later":
                self.after_reply = item
            self.emit("overlap", "queued" if self.after_reply else "")
            return True
        self.after_reply = None
        if not finished:
            self.cut_answer(now)
        else:
            self.release_playback(now)
        if item.kind == "stop":
            self.emit("overlap", "")
            self.emit("user", item.text)
            self.state_change("listening")
        else:
            self.send_followup(item)
        return False

    def native_frame(self, pcm, now):
        # No local turn classifier, sentence buffering or assistant muting.
        # Only echo removal and explicit local stop / native wake precede the peer.
        if self.duplex:
            pcm = self.duplex.process(pcm) if self.out_speech else self.duplex.residual(pcm)
        flags = self.in_session(pcm)
        if flags & (END | NATIVE):
            self.release_audio(stock=bool(flags & NATIVE))
            return
        voice = bool(flags & VOICE)
        self.live.channel_tasks.input(voice, self.out_speech)
        if voice:
            if getattr(self.live, "context_pending", False):
                self.live.on_first_speech()
            if not self.prev_voice:
                self.utterance += 1
            self.cue_after = 0
            self.window.speak(now)
        self.prev_voice = voice
        if not self.live.active and not self.utterance:
            # Only post-trigger audio is eligible during connection setup.
            self.buffer.append(pcm)
            return
        if self.buffer:
            for frame in self.buffer:
                # The setup buffer holds only post-wake, non-voiced frames.
                self.live.mic.push(frame, quiet=True)
            self.buffer.clear()
        # Always deliver both talkers' time, even during a slow task lookup
        # or assistant playback. The model owns interruption decisions.
        self.live.mic.push(pcm, quiet=not voice)

    def frame(self, pcm):
        if len(pcm) != 640:
            raise BridgeError("音频帧不完整。")
        now = self.now()
        if self.ended:
            return
        if self.can_send and not self.can_send():
            self.release_audio()
            return
        if self.stock_busy:
            # USB does not provide a reliable stock-assistant busy signal.
            # Require a quiet interval, then a *new* wake from a clean stream.
            if self.activity(pcm) & VOICE:
                self.stock_until = max(self.stock_until, now + 1.25)
            if now < self.stock_until:
                return
            self.stock_busy = False
            self.det.reset()
            self.emit("stock", False)
            return
        if self.native:
            if not self.out_speech and self.playing and now < self.ignore_until:
                if self.detect_in_call(pcm) & NATIVE:
                    self.release_audio(stock=True)
                else:
                    self.live.mic.push(bytes(640))
            else:
                self.native_frame(pcm, now)
            return
        if self.out_speech or self.overlap:
            if self.duplex and self.live and self.live.active:
                self.during_reply(pcm, now)
            elif self.live:
                flags = self.in_session(pcm)
                if flags & (END | NATIVE):
                    self.release_audio(stock=bool(flags & NATIVE))
            return
        if now < self.ignore_until:
            if self.detect_in_call(pcm) & NATIVE:
                self.release_audio(stock=True)
            return
        if self.duplex and self.duplex.tail:
            pcm = self.duplex.residual(pcm)

        flags = self.in_session(pcm)
        if flags & NATIVE:
            self.release_audio(stock=True)
            return
        if not self.live:
            if flags & WAKE:
                self.wake(now)
            return
        if flags & END:
            self.release_audio()
            return
        if getattr(self.live, "busy", False):
            return
        # Only the post-trigger buffer can be submitted. Empty RTC packets contain silence.
        voice = bool(flags & VOICE)
        if not voice:
            self.prev_voice = False
            self.buffer.append(pcm)
            return
        self.cue_after = 0
        self.window.speak(now)
        if not self.prev_voice:
            self.utterance += 1
            if self.live.active:
                self.state_change("listening")
            for b in self.buffer:
                self.live.mic.push(b)
            self.buffer.clear()
        self.prev_voice = True
        self.live.mic.push(pcm)

    async def reset(self):
        self.release_audio()
        self.ended = True
        if self.native:
            self.emit("overlap", "")
            self.emit("taskWorking", False)
        if self.duplex:
            self.duplex.reset()
        self.playing = False
        self.det.reset()
        if self.connecting:
            self.connecting.cancel()
            await asyncio.gather(self.connecting, return_exceptions=True)
            self.connecting = None
        l = self.live
        self.live = None
        if l:
            await l.close()
        if self.stock_busy:
            self.stock_until = max(self.stock_until, self.now() + 1.25)
        if self.discard_input:
            self.discard_input()
        self.ignore_until = self.now() + 0.28
        self.ended = False
        self.utterance = 0
        self.state_change("standby")

    async def native_tick(self, now):
        channel = self.live.channel_tasks
        channel.maintain()
        if self.out_speech:
            if now - self.recent_audio <= 0.85 or self.io.pending() > 0.002:
                return
            self.out_speech = False
            if self.duplex:
                self.duplex.stop_playback()
            self.io.flush()
            self.playing = False
            self.ignore_until = 0
            self.window.replied(now)
            self.utterance = 0
            self.state_change("listening")
        if self.prev_voice:
            self.state_change("listening")
            return
        if (
            self.window.one
            and self.window.got_response
            and self.native_confirmed_response
            and not self.native_input
            and not self.utterance
            and not channel.busy
            and not self.live.voice_confirmation
            and now - self.recent_audio > 1.35
        ):
            await self.reset()
            return
        remaining = int(self.window.remaining(now) + 0.99)
        if remaining <= 0:
            await self.reset()
            return
        if self.utterance or channel.busy:
            self.state_change("waiting")
        else:
            self.state_change("listening")
        if remaining != self.last_wait:
            self.last_wait = remaining
            self.emit("remaining", remaining)

    async def tick(self):
        now = self.now()
        if self.fault:
            raise self.fault
        if (
            self.playing
            and not self.out_speech
            and self.io.pending() == 0
            and now >= self.ignore_until
        ):
            self.io.flush()
            self.playing = False
        if not self.live:
            return
        if not self.ended and self.stock_guard:
            action = self.stock_guard.take()
            if action == NATIVE:
                self.release_audio(stock=True)
            elif action == END:
                self.signal("nativeEnd", True)
        if self.ended or (
            self.session_limit is not None and now - self.window.woke >= self.session_limit
        ):
            await self.reset()
            return
        if not self.live.active:
            return
        if self.cue_after and now >= self.cue_after and not self.out_speech:
            self.cue_after = 0
            if not self.prev_voice and not self.utterance:
                self.io.write(beep_pcm())
                self.buffer.clear()
                self.ignore_until = now + 0.22
                self.playing = True
        if self.native:
            await self.native_tick(now)
            return
        if self.out_speech or self.overlap:
            finished = not self.out_speech or (
                not getattr(self.live, "local_speaking", False)
                and now - self.recent_audio > 0.85
                and self.io.pending() <= 0.002
            )
            if self.overlap and not self.resolve_overlap(now, finished):
                return
            if finished:
                self.release_playback(now)
                if self.after_reply:
                    item, self.after_reply = self.after_reply, None
                    self.send_followup(item)
                    return
                if self.window.one and not getattr(self.live, "voice_confirmation", False):
                    await self.reset()
                    return
                self.state_change("listening")
            return
        if self.prev_voice:
            if getattr(self.live, "quick", False) and self.live.try_quick():
                self.prev_voice = False
                self.state_change("waiting")
            return
        if hasattr(self.live, "flush_sentence"):
            self.live.flush_sentence()
            if self.live.busy:
                if self.state != "connecting":
                    self.state_change("waiting")
                return
        remaining = int(self.window.remaining(now) + 0.99)
        if remaining <= 0:
            await self.reset()
            return
        if self.utterance and self.live.mic.queue.empty():
            self.state_change("waiting")
        if self.last_wait != remaining:
            self.last_wait = remaining
            self.emit("remaining", remaining)


def send(k, v):
    print(
        json.dumps({"event": k, "value": v}, ensure_ascii=False, separators=(",", ":")),
        flush=True,
    )
