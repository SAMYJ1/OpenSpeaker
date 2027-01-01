"""Route an on-device wake into the same conversations as the Mac client."""

import asyncio
import ctypes as C
import os
import tempfile
import time
from pathlib import Path

import numpy as np
from agents import AcpClient, AgentSpec
from bridge import Engine
from echo import Duplex
from handoff import Handoff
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


def receiver_gain(pcm, factor):
    if factor <= 1:
        return pcm
    return (
        np.clip(np.frombuffer(pcm, dtype="<i2").astype(np.int32) * min(16, factor), -32768, 32767)
        .astype("<i2")
        .tobytes()
    )


class ExternalChat:
    """One selected ACP session across a spoken follow-up, opened on demand."""

    def __init__(self, spec):
        self.spec = spec
        self.client = None

    async def ask(self, text):
        if self.client is None:
            self.client = AcpClient(self.spec)
            await self.client.open()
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
        self.external = self.spec.key != "codex"
        self.local = self.external or config.get("voice", "codex") == "melo"
        self.tasks = bool(config.get("tasks", True)) and not self.external
        self.turns = self.rec = self.speaker = self.client = self.det = None
        self.acp = None
        self.lock = asyncio.Lock()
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
        c = (TextClient if self.local else Codex)(Path(self.tmp.name))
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
        except BaseException:
            await c.close()
            raise

    def _make(self, client, signal, audio):
        if not self.local:
            return NativeVoice(
                client, signal, audio, self.hub.tasks, controls=self.tasks, handoff=self.handoff
            )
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
        if self.external:
            self.acp = ExternalChat(self.spec)
            local.chat = self.acp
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
                if self.cue and engine.duplex:
                    engine.duplex.render(self.cue, 0)
                last = 0.0
                gain = 16
                while not self.stop.is_set() and io.can_send() and engine.live and not engine.ended:
                    for _ in range(5):
                        raw = io.read()
                        if raw is None or engine.ended:
                            break
                        peak = max(map(abs, memoryview(raw).cast("h")), default=0)
                        if peak > 0:
                            gain = min(gain, max(1, 16000 // peak))
                        pcm = receiver_gain(raw, gain)
                        engine.frame(pcm)
                        if time.monotonic() - last > 0.2:
                            self.hub.send("level", round(min(1.0, peak * gain / 32768), 3))
                            last = time.monotonic()
                    await engine.tick()
                    await asyncio.sleep(0.006)
            finally:
                self.counts.record("stop", None)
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

    def notify(self, key, value):
        if key == "homeBoard":
            self.counts.record("board", value)
            return
        self.hub.send(key, value)
        if key == "home":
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
            if self.client:
                await self.client.close()
            if self.acp:
                await self.acp.shutdown()
            if self.det:
                self.det.close()
            if self.rec:
                await asyncio.to_thread(self.rec.close)
            if self.speaker:
                await asyncio.to_thread(self.speaker.close)
            if self.turns:
                await asyncio.to_thread(self.turns.close)
            self.tmp.cleanup()
