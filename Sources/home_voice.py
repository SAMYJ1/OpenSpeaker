"""Route an on-device wake into the same conversations as the Mac client."""

import asyncio
import ctypes as C
import os
import re
import tempfile
import time
from pathlib import Path

import numpy as np
from agents import AcpClient, AgentSpec
from bridge import Engine
from desktop_relay import (
    BoundTextClient,
    BoundVoiceClient,
    DesktopRelay,
    desktop_request,
)
from echo import Duplex
from handoff import Handoff, canonical
from home_lan import Receiver
from home_storage import InstallationCounts
from live_tasks import NativeVoice
from local_voice import Melo
from router import Recognizer, RoutedVoice
from semantic import TurnModel
from session import BridgeError, Codex
from text_chat import TextClient
from wakeword import DEFAULT_NAME, Detector


def cue_pcm():
    # A single short, low-volume confirmation. Independent of the model connection.
    t = np.arange(5760, dtype=np.float64)
    x = 5600 * np.sin(2 * np.pi * 880 * t / 48000) * np.sin(np.pi * t / (len(t) - 1)) ** 2
    return np.rint(x).astype("<i2").tobytes()


def reply_gain(pcm, db):
    """Scale only the selected assistant. Soft-limit peaks, never alter stock volume."""
    if db <= 0 or not pcm:
        return pcm
    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
    samples *= 10 ** (min(db, 12) / 20)
    magnitude = np.abs(samples)
    hot = magnitude > 16000
    if hot.any():
        samples[hot] = np.copysign(
            16000 + 14000 * np.tanh((magnitude[hot] - 16000) / 14000), samples[hot]
        )
    return np.rint(samples).astype("<i2").tobytes()


def receiver_gain(pcm, factor):
    if factor <= 1:
        return pcm
    return (
        np.clip(np.frombuffer(pcm, dtype="<i2").astype(np.int32) * min(16, factor), -32768, 32767)
        .astype("<i2")
        .tobytes()
    )


class RoomFilter:
    """A single 16 kHz mic stream with a short linear-phase rumble filter."""

    def __init__(self):
        # Preserve 126 past samples between 20 ms frames. Four ms delay.
        pos = np.arange(-63, 64, dtype=float)
        lo = (165 / 8000) * np.sinc(pos * (165 / 8000)) * np.hanning(len(pos))
        self.kernel = -lo / lo.sum()
        self.kernel[63] += 1
        self.past = np.zeros(126, dtype=float)
        self.gain = 48.0

    def process(self, pcm):
        x = np.concatenate((self.past, np.frombuffer(pcm, dtype="<i2")))
        self.past = x[-126:].copy()
        y = np.convolve(x, self.kernel, mode="valid")
        limited = min(48.0, 24000.0 / max(1.0, np.max(np.abs(y))))
        self.gain = min(limited, self.gain * 1.02)
        return np.rint(y * self.gain).astype("<i2").tobytes()


class ExternalChat:
    """One selected ACP session across a spoken follow-up, opened on demand."""

    def __init__(self, spec, recall=""):
        self.spec = spec
        self.recall = recall
        self.client = None

    async def ask(self, text):
        if self.client is None:
            self.client = AcpClient(self.spec)
            await self.client.open()
            text = self.recall + text
            self.recall = ""
        chunks = []
        size = 0

        def delta(message):
            nonlocal size
            if size < 8192:
                part = message[: 8192 - size]
                chunks.append(part)
                size += len(part)

        await self.client.prompt(text, delta)
        return "".join(chunks).strip() or "这个助手没有返回可朗读的内容。"

    async def shutdown(self):
        client, self.client = self.client, None
        if client:
            await client.close()


class HomeEcho(Duplex):
    def reset(self):
        super().reset()
        self.played = np.zeros(len(self.raw) + 32000, dtype=np.float32)


class Household:
    def __init__(self, hub, assets, config):
        self.hub, self.assets, self.config = hub, assets, config
        self.spec = AgentSpec.load(config.get("agent", {}))
        self.aliases = tuple(
            canonical(name)
            for name in re.split(r"[、，,/;；]", config.get("name", DEFAULT_NAME))
            if canonical(name)
        )
        self.external = self.spec.key != "codex"
        self.local = self.external or config.get("voice", "codex") == "melo"
        self.desktop = None
        self.preconnect = config.get("preconnect", 0)
        if self.preconnect not in (0, 20, 180) or self.local:
            self.preconnect = 0
        self.spare = self.watcher = None
        self.expires = 0.0
        self.retiring = set()
        self.phase = None
        self.desktop_id = config.get("desktopThread") if not self.external else None
        self.tasks = bool(config.get("tasks", True)) and not self.external
        self.turns = self.rec = self.speaker = self.client = self.det = None
        self.acp = None
        self.lock = asyncio.Lock()
        self.gain_db = min(12, max(0, int(config.get("replyGain", 8))))
        self.cue = cue_pcm() if config.get("cue", True) else b""
        self.echo = not self.local or config.get("duplex", True)
        self.handoff = Handoff.from_settings(config.get("dot", {}), self.hub.request_handoff)
        self.tmp = None
        self.stop = hub.stop
        self.words = None
        self.counts = InstallationCounts(
            Path(tempfile.gettempdir()), os.environ.get("OPENSPEAKER_COUNTERS", "")
        )

    def emit(self, key, value):
        if key in ("user", "assistant"):
            self.counts.record(key, None)
            if (
                self.hub.tasks.draft
                or self.hub.tasks.pending
                or (
                    key == "user"
                    and self.desktop
                    and desktop_request(value, recent=self.desktop.recent, aliases=self.aliases)
                )
            ):
                self.hub.dialogue.skip()
            else:
                self.hub.dialogue.note(key, value)
        elif key == "recallSent":
            self.counts.record("recall", None)
        elif key in ("desktopCommand", "desktopReply"):
            self.counts.record(key, None)
            self.hub.dialogue.skip()
        elif key == "state" and value == "speaking":
            self.counts.record("speaking", None)
        elif key == "voiceEnd":
            self.counts.record("voiceEnd", None)
        elif key == "taskWorking" and value:
            self.hub.dialogue.skip()
        self.hub.send(key, value)

    def _load(self):
        from Edge.OH2P.voice_alias import token_list

        lib = C.CDLL(str(self.assets / "lib/libSpeakerHub.dylib"))
        names = self.config.get("name", DEFAULT_NAME)
        self.words = token_list(self.assets / "kws", names)
        self.det = Detector(lib, self.assets / "kws", names)
        self.rec = Recognizer(lib, self.assets / "asr")
        if self.local:
            if self.echo:
                self.turns = TurnModel(lib, self.assets / "intent")
            self.speaker = Melo(lib, self.assets / "tts")
            self.speaker.open()

    async def _connect(self):
        if self.external:
            self.hub.send("account", self.spec.name)
            return
        if self.client and self.client.proc and self.client.proc.returncode is None:
            return
        if self.client:
            await self.client.close()
        folder = Path(self.tmp.name)
        if self.desktop_id:
            c = (BoundTextClient if self.local else BoundVoiceClient)(folder, self.desktop_id)
        else:
            c = (TextClient if self.local else Codex)(folder)
        try:
            await c.open()
            if self.tasks:
                service = self.hub.tasks
                if service.ready and service.client.account_scope != c.account_scope:
                    raise BridgeError("语音和任务账号不一致，请核对 Codex 登录。")
                if not service.ready:
                    service.restore(c.account_scope)
            self.hub.send("account", c.plan)
            self.client = c
            if self.desktop_id and c.account_scope:
                prior = self.hub.desktop
                if prior and (prior.scope != c.account_scope or prior.target != self.desktop_id):
                    await prior.close()
                    self.hub.desktop = None
                if not self.hub.desktop:
                    self.hub.desktop = DesktopRelay(
                        self.hub.tasks, self.desktop_id, c.account_scope, self.hub.send
                    )
                self.desktop = self.hub.desktop
                self.desktop.voice_client = c if isinstance(c, BoundVoiceClient) else None
                self.desktop.reader = self.speaker if self.local else None
        except BaseException:
            await c.close()
            raise

    def _discard(self, voice):
        ending = asyncio.create_task(voice.close())
        self.retiring.add(ending)
        ending.add_done_callback(self.retiring.discard)

    def _pop(self):
        voice, self.spare = self.spare, None
        watcher, self.watcher = self.watcher, None
        if watcher and watcher is not asyncio.current_task():
            watcher.cancel()
        if voice:
            self.hub.send("preconnect", "off")
        return voice

    def revoke(self):
        voice = self._pop()
        if voice:
            self._discard(voice)

    async def close_spare(self):
        self.revoke()
        if self.retiring:
            await asyncio.gather(*tuple(self.retiring), return_exceptions=True)

    async def _watch(self, voice):
        try:
            await asyncio.wait_for(asyncio.shield(voice.opening), 29)
            if self.spare is voice and not voice.invalid.is_set():
                self.expires = time.time() + self.preconnect
                self.hub.send("preconnect", "ready")
                self.counts.record("warmReady", None)
                await asyncio.wait_for(voice.invalid.wait(), self.preconnect)
        except (BridgeError, OSError, TimeoutError, RuntimeError, ValueError):
            pass
        finally:
            if self.spare is voice:
                self.revoke()

    def prepare(self):
        if (
            not self.preconnect
            or self.phase != "standby"
            or self.stop.is_set()
            or self.spare
            or self.hub.engine
            or not self.client
            or not self.client.account_scope
            or not self.client.proc
            or self.client.proc.returncode is not None
        ):
            return
        self.hub.send("preconnect", "connecting")
        # Do not attach the task relay, recall, or any speaker callbacks.
        self.spare = NativeVoice(
            self.client,
            lambda *_: None,
            lambda *_: None,
            self.hub.tasks,
            controls=self.tasks,
            handoff=self.handoff,
        )
        self.expires = time.time() + 29
        self.spare.prime(silence=self.preconnect > 20)
        self.watcher = asyncio.create_task(self._watch(self.spare))

    def _make(self, client, signal, play):
        def audio(pcm):
            play(reply_gain(pcm, self.gain_db))

        scope = self.spec if self.external else client.account_scope
        recall = self.hub.dialogue.begin(scope)
        if not self.local:
            voice = self._pop()
            if voice and (
                voice.client is not client
                or voice.done
                or voice.invalid.is_set()
                or time.time() >= self.expires
                or (
                    voice.opening.done()
                    and (voice.opening.cancelled() or voice.opening.exception() is not None)
                )
            ):
                self._discard(voice)
                voice = None
            if voice:
                self.counts.record("warmHit" if voice.opening.done() else "warmJoining", None)
                voice.signal = voice.channel_tasks.signal = signal
                voice.audio = audio
            else:
                voice = NativeVoice(
                    client, signal, audio, self.hub.tasks, controls=self.tasks, handoff=self.handoff
                )
            voice.channel_tasks.desktop = self.desktop
            voice.channel_tasks.aliases = self.aliases
            voice.channel_tasks.clear_dialogue = self.hub.clear_dialogue
            voice.recall = recall
            return voice
        local = RoutedVoice(
            client,
            signal,
            audio,
            self.hub.tasks,
            self.rec,
            self.speaker,
            controls=self.tasks,
            handoff=self.handoff,
        )
        local.quick = not self.external
        local.desktop = self.desktop
        local.aliases = self.aliases
        local.clear_dialogue = self.hub.clear_dialogue
        if self.external:
            self.acp = ExternalChat(self.spec, recall)
            local.chat = self.acp
        else:
            local.chat.recall = recall
        return local

    async def turn(self, io):
        async with self.lock:
            if self.stop.is_set() or not io.can_send():
                return
            self.hub.send("stock", False)
            self.hub.send("homeError", "")
            if self.cue:
                io.write(self.cue)
            await self._connect()
            if self.stop.is_set() or not io.can_send():
                return
            self.det.reset()
            self.counts.record("start", None)
            engine = Engine(
                io,
                self.det,
                self.client,
                self.emit,
                self.config.get("mode", "chat"),
                int(self.config.get("seconds", 45)),
                False,
                duplex=HomeEcho() if self.echo else None,
                overlap_recognizer=self.rec,
                turn_model=self.turns,
                stock_recognizer=self.rec,
                live_class=self._make,
                session_limit=None,
            )
            self.hub.engine = engine
            try:
                engine.wake(time.monotonic())
                if engine.duplex:
                    io.render = engine.duplex.render
                last = 0.0
                conditioner = RoomFilter()
                while not self.stop.is_set() and io.can_send() and engine.live and not engine.ended:
                    for _ in range(5):
                        raw = io.read()
                        if raw is None or engine.ended:
                            break
                        pcm = conditioner.process(raw)
                        engine.frame(pcm)
                        if time.monotonic() - last > 0.2:
                            peak = max(map(abs, memoryview(pcm).cast("h")), default=0)
                            self.hub.send("level", round(min(1.0, peak / 32768), 3))
                            last = time.monotonic()
                    await engine.tick()
                    await asyncio.sleep(0.006)
            finally:
                self.counts.record("stop", io.meters())
                engine.release_audio()
                try:
                    await engine.reset()
                finally:
                    self.hub.engine = None
                    self.hub.tasks.forget_voice()
                    if self.acp:
                        await self.acp.shutdown()
                        self.acp = None
                    self.hub.send("level", 0)
                    self.hub.send("remaining", 0)
                    self.prepare()

    def notify(self, key, value):
        if key == "homeBoard":
            self.counts.record("board", value)
            return
        self.hub.send(key, value)
        if key == "home":
            self.phase = value
            if value == "standby":
                self.prepare()
            elif value != "conversation":
                self.revoke()
            if value == "connected":
                self.counts.record("connected", None)
            self.hub.send("stock", value == "native")
            if value != "conversation":
                self.hub.send("state", "standby" if value == "standby" else "warming")

    async def serve(self, make_receiver=None):
        self.tmp = tempfile.TemporaryDirectory(prefix="openspeaker-home-")
        try:
            self.hub.send("state", "preparing")
            await asyncio.to_thread(self._load)
            if self.stop.is_set():
                return
            self.hub.tasks.details = bool(self.config.get("details", False))
            self.hub.tasks.agent = self.spec
            self.hub.destination = None
            try:
                await self._connect()
            except (OSError, BridgeError, TimeoutError) as exc:
                self.hub.send(
                    "homeError", str(exc) if isinstance(exc, BridgeError) else "等待语音服务恢复"
                )
            if self.stop.is_set():
                return
            if make_receiver is None:
                from home_storage import active_host

                with active_host(self.assets) as folder:
                    server = Receiver(folder, self.turn, self.notify, self.words)
            else:
                server = make_receiver(self.turn, self.notify, self.words)
            await server.run(self.stop)
        finally:
            await self.close_spare()
            if self.client:
                await self.client.close()
            if self.acp:
                await self.acp.shutdown()
            if self.det:
                self.det.close()
            if self.rec:
                await asyncio.to_thread(self.rec.close)
            if self.speaker:
                if self.desktop and self.desktop.reader is self.speaker:
                    self.desktop.reader = None
                self.speaker.forget()
                await asyncio.to_thread(self.speaker.close)
            if self.turns:
                await asyncio.to_thread(self.turns.close)
            self.tmp.cleanup()
