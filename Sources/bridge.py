"""Local wake, post-wake speech gate and subscription voice session lifecycle."""

import asyncio
import json
import time
from collections import deque

from session import BridgeError, Live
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
        live_class=Live,
        duplex=None,
    ):
        self.io = terminal
        self.det = detector
        self.codex = client
        self.emit = emit
        self.cue = cue
        self.make_live = live_class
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

    def state_change(self, name):
        if self.state != name:
            self.state = name
            self.emit("state", name)

    def start(self):
        self.state_change("standby")

    def signal(self, name, value):
        if not self.live or self.ended:
            return
        if name == "failed":
            self.fault = BridgeError(value)
            return
        if name == "speaker":
            self.emit("speaker", value)
            return
        if name == "task_takeover":
            self.io.flush()
            if self.duplex:
                self.duplex.stop_playback()
            self.playing = False
            self.out_speech = False
            self.buffer.clear()
            self.prev_voice = False
            self.state_change("waiting")
            return
        if name in ("user", "assistant"):
            self.emit(name, value)
            return
        if name == "resumed":
            self.utterance = 0
            self.window.last = self.now()
            self.state_change("listening")
            return
        if name == "connecting_voice":
            self.state_change("connecting")
            return
        if name == "forwarded":
            self.state_change("waiting")
            self.window.last = self.now()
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
        now = self.now()
        if not pcm:
            return
        peak = max(map(abs, memoryview(pcm).cast("h")), default=0)
        if peak > 125:
            if not self.out_speech:
                self.buffer.clear()
                self.prev_voice = False
                if self.duplex:
                    self.duplex.begin()
                    self.det.reset()
                self.state_change("speaking")
            self.out_speech = True
            self.recent_audio = now
        if self.out_speech and now - self.recent_audio < 0.28:
            if self.duplex:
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
        self.utterance = 0
        self.ended = False
        self.num_wakes += 1
        self.buffer.clear()
        self.det.reset()
        self.prev_voice = False
        self.out_speech = False
        self.last_wait = None
        self.live = self.make_live(self.codex, self.signal, self.remote)
        self.state_change("connecting")
        self.connecting = asyncio.create_task(self.connect(self.live))

    def during_reply(self, pcm, now):
        # The old playback is cancelled, never a running task. Keep the words
        # leading up to VAD's decision, so short follow-ups retain their onset.
        clean = self.duplex.process(pcm)
        flags = self.det.push(clean)
        prior = self.duplex.consider(clean, flags & VOICE, flags & (END | NATIVE | WAKE))
        if not prior:
            return
        self.io.flush()
        self.duplex.stop_playback()
        self.live.interrupt()
        self.barge_count += 1
        self.emit("barge", self.barge_count)
        self.playing = False
        self.out_speech = False
        self.ignore_until = 0
        self.buffer.clear()
        if flags & (END | NATIVE):
            self.ended = True
            return
        self.prev_voice = True
        self.window.replied(now)
        self.utterance = 1
        self.state_change("listening")
        for frame in prior:
            self.live.mic.push(frame)

    def frame(self, pcm):
        if len(pcm) != 640:
            raise BridgeError("音频帧不完整。")
        now = self.now()
        if self.ended:
            return
        if self.out_speech:
            if self.duplex and self.live and self.live.active:
                self.during_reply(pcm, now)
            return
        if now < self.ignore_until:
            return
        if self.duplex and self.duplex.tail:
            pcm = self.duplex.residual(pcm)

        flags = self.det.push(pcm)
        if flags & NATIVE:
            if self.live:
                self.ended = True
            else:
                self.ignore_until = now + 2.0
                self.det.reset()
            return
        if not self.live:
            if flags & WAKE:
                self.wake(now)
            return
        if flags & END:
            self.ended = True
            return
        if getattr(self.live, "busy", False) or getattr(self.live, "remote_wait", False):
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
        self.ended = True
        self.cue_after = 0
        self.buffer.clear()
        self.prev_voice = False
        self.out_speech = False
        self.io.flush()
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
        self.ignore_until = self.now() + 0.28
        self.ended = False
        self.utterance = 0
        self.state_change("standby")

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
        if self.ended or now - self.window.woke >= 180:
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
        if self.out_speech:
            if getattr(self.live, "local_speaking", False):
                return
            if now - self.recent_audio > 0.85 and self.io.pending() <= 0.002:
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
                if self.window.one and not getattr(self.live, "voice_confirmation", False):
                    await self.reset()
                    return
                self.state_change("listening")
            return
        if self.prev_voice:
            return
        if hasattr(self.live, "flush_sentence"):
            self.live.flush_sentence()
            if self.live.busy or self.live.remote_wait:
                if self.live.remote_wait:
                    age = now - self.live.remote_since
                    if getattr(self.live, "task_audio", False) and age > 14:
                        raise BridgeError("GPT-Live 未返回任务语音。请核对窗口里的回执，未重复提交。")
                    if age > 45:
                        raise BridgeError("问答未返回音频，请重新唤醒。")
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
