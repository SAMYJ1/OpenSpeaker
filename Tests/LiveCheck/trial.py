"""Post-wake counters for an explicitly initiated physical-device trial.

The code in Resources/Sources, WebRTC, CoreAudio and the voice models are
unchanged. Neither transcripts, PCM, thread identifiers nor transport secrets
are sent to the UI or recorded here.
"""

import asyncio
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "Sources"), str(ROOT / "packages")]
import hub
from session import LIVE_MODEL, BridgeError

trial = None
server = None


def now():
    return int(time.monotonic() * 1000)


def packet(kind, **fields):
    # Keep the pipe strictly to named events and bounded numeric counters.
    row = {"event": kind, "ms": now() - trial.start, "step": trial.step, **fields}
    print(json.dumps(row, separators=(",", ":")), flush=True)


def init(step):
    global trial
    trial = SimpleNamespace(
        step=step,
        start=now(),
        starts=0,
        wakes=0,
        peer=None,
        users=0,
        answers=0,
        speech_runs=0,
        conns=0,
        rtc=False,
        written=0,
        last_loud=0,
        tx_at_release=-1,
        release=0,
        stopped=False,
        hardware=0,
        stock=0,
        rearmed=False,
        closed=False,
        ack=False,
        reason="none",
        last_error=False,
        post_write=0,
        usb_closed=False,
        connected=False,
    )


class Client(hub.Codex):
    async def request(self, method, params, limit=12):
        if method == "thread/realtime/start":
            if (
                trial.starts
                or self.plan is None
                or params.get("model") != LIVE_MODEL
                or (params.get("transport") or {}).get("type") != "webrtc"
                or params.get("version") != "v3"
                or params.get("outputModality") != "audio"
            ):
                raise BridgeError("单轮只允许一个订阅语音连接。")
            trial.starts += 1
            packet("start", model=LIVE_MODEL)
        result = await super().request(method, params, limit)
        if method == "thread/realtime/start":
            trial.rtc = True
            packet("accepted")
        if method == "thread/realtime/stop":
            trial.ack = True
            packet("stop_ack")
        return result


class Voice(hub.NativeVoice):
    def __init__(self, *args, **kwargs):
        if kwargs.get("controls") is not False or kwargs.get("handoff") is not None:
            raise BridgeError("测试期间不允许任务或呼叫。")
        super().__init__(*args, **kwargs)
        trial.peer = self

    async def close(self):
        await super().close()
        trial.closed = self.peer.connectionState == "closed"
        packet(
            "peer_closed",
            closed=trial.closed,
            queue=self.mic.queue.qsize(),
            tx=self.mic.frames_sent,
            paused=self.mic.paused,
        )


def read_gate(io):
    reason = io.io.mb_block_reason()
    if reason and not trial.hardware:
        trial.hardware = reason
        packet("gate", code=reason)
    return reason


class Device(hub.XiaoAIUSB):
    def close(self):
        read_gate(self)
        super().close()
        trial.usb_closed = not self.opened and not self.io.mb_ready()
        packet("usb_closed", closed=trial.usb_closed)


class Observe(hub.Engine):
    def wake(self, stamp):
        if trial.wakes:
            server.stop.set()
            return
        trial.wakes += 1
        return super().wake(stamp)

    def signal(self, key, value):
        if key == "ready" and self.live and self.live.active and not self.ended:
            trial.conns += 1
            trial.connected = self.live.peer.connectionState == "connected"
            packet("connected", webrtc=trial.connected)
        return super().signal(key, value)

    def remote(self, pcm):
        if not self.live or not self.live.active or self.ended:
            return super().remote(pcm)
        if pcm and len(pcm) >= 2:
            loud = max(map(abs, memoryview(pcm).cast("h")), default=0) > 125
            before = self.out_speech
            super().remote(pcm)
            if self.playing and self.out_speech and not self.ended:
                if not before:
                    trial.speech_runs += 1
                    packet(
                        "playback",
                        count=trial.speech_runs,
                        tx=self.live.mic.frames_sent,
                        ready=self.live.peer.connectionState == "connected",
                    )
                if now() - self.recent_audio * 1000 < 280:
                    trial.written += len(pcm) // 2
                    if loud:
                        trial.last_loud = now()
                    if trial.release:
                        trial.post_write += 1
            return
        return super().remote(pcm)

    def release_audio(self, *, stock=False):
        if not trial.release and self.live:
            when = now()
            trial.release = when
            trial.tx_at_release = self.live.mic.frames_sent
            reason = read_gate(self.io)
            trial.reason = (
                "stock" if stock else "zero" if reason == 2 else "mute" if reason == 1 else "other"
            )
            was_speaking = self.out_speech
            backlog = round(self.io.pending() * 1000)
            age = when - trial.last_loud if trial.last_loud else -1
            state = self.live.peer.connectionState == "connected"
            super().release_audio(stock=stock)
            packet(
                "release",
                reason=trial.reason,
                was_speaking=was_speaking,
                last_loud_ms=age,
                live=state,
                pending_ms=backlog,
                latency_ms=now() - when,
                tx=trial.tx_at_release,
                queued=self.live.mic.queue.qsize(),
                paused=self.live.mic.paused,
                buffer=len(self.buffer),
                pending_after_ms=round(self.io.pending() * 1000),
            )
        else:
            super().release_audio(stock=stock)

    async def reset(self):
        await super().reset()
        if trial.wakes and not self.stock_busy:
            server.stop.set()


def emit(k, v):
    if k == "state" and v in (
        "preparing",
        "checking",
        "warming",
        "standby",
        "connecting",
        "listening",
        "speaking",
        "waiting",
    ):
        packet("state", value=v)
    elif k == "account":
        packet(
            "account",
            plan=v
            if v in ("pro", "plus", "proLite", "team", "business", "enterprise", "edu")
            else "unknown",
        )
    elif k in ("user", "assistant"):
        if k == "user":
            trial.users += 1
        else:
            trial.answers += 1
        packet("turn", role=k, number=trial.users if k == "user" else trial.answers)
    elif k == "barge":
        packet("overlap", count=int(v))
    elif k == "stock":
        if v:
            trial.stock = now()
        elif trial.stock:
            trial.rearmed = True
            server.stop.set()
        packet("stock", active=bool(v))
    elif k == "error":
        if server and server.engine:
            read_gate(server.engine.io)
        trial.last_error = True
        # Never log arbitrary provider strings.
        label = (
            "mute"
            if trial.hardware in (1, 2)
            else "device"
            if "USB" in v
            else "permission"
            if "麦克风" in v
            else "quota"
            if "额度" in v
            else "subscription"
            if "订阅" in v
            else "service"
        )
        packet("error", code=label)
    elif k == "stopped":
        trial.stopped = True
        packet("stopped")


def finish():
    peer = trial.peer
    after = peer.mic.frames_sent - trial.tx_at_release if peer and trial.tx_at_release >= 0 else -1
    packet(
        "finish",
        wakes=trial.wakes,
        starts=trial.starts,
        accepted=trial.rtc,
        webrtc=trial.connected,
        connections=trial.conns,
        users=trial.users,
        assistant=trial.answers,
        bursts=trial.speech_runs,
        output_samples=trial.written,
        stock=bool(trial.stock),
        rearmed=trial.rearmed,
        gate=trial.hardware,
        release=trial.reason,
        after_tx=after,
        post_write=trial.post_write,
        peer_closed=trial.closed,
        stop_ack=trial.ack,
        usb_closed=trial.usb_closed,
        stopped=trial.stopped,
        had_error=trial.last_error,
    )


async def run(step):
    global server
    init(step)
    hub.Codex, hub.NativeVoice, hub.Engine, hub.XiaoAIUSB = Client, Voice, Observe, Device
    with tempfile.TemporaryDirectory(prefix="openspeaker-trial-") as folder:
        server = hub.Hub(Path(folder) / "unused", emit=emit)

        def stop():
            if not server.stop.is_set():
                server.accept({"cmd": "stop"})

        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, stop)
        loop.add_signal_handler(signal.SIGINT, stop)
        loop.add_reader(sys.stdin.fileno(), stop)
        timer = loop.call_later(120, stop)

        async def after_stock():
            while not server.stop.is_set():
                await asyncio.sleep(0.12)
                if trial.stock and now() - trial.stock > 18000:
                    stop()

        cancel = asyncio.create_task(after_stock())
        try:
            await server.microphone(
                {
                    "voice": "codex",
                    "name": "小白小白、你好小白",
                    "tasks": False,
                    "details": False,
                    "dot": {"enabled": False},
                    "mode": "chat",
                    "seconds": 45,
                    "limit": 120,
                    "cue": True,
                    "volume": 0.33,
                }
            )
        finally:
            timer.cancel()
            cancel.cancel()
            loop.remove_reader(sys.stdin.fileno())
            await asyncio.gather(cancel, return_exceptions=True)
            await server.tasks.close()
            finish()


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--self-test"]:
        from session import environment

        init(0)
        assert not any(k.endswith("API_KEY") for k in environment())
        assert hub.ASSETS == ROOT / "assets"
        emit("user", "PRIVATE")
        emit("assistant", "PRIVATE")
        emit("error", "PRIVATE")
        assert trial.users == 1 and trial.answers == 1
        raise SystemExit(0)
    if len(sys.argv) != 3 or sys.argv[1] != "--subscription-usb" or sys.argv[2] not in ("1", "2"):
        raise SystemExit(2)
    asyncio.run(run(int(sys.argv[2])))
