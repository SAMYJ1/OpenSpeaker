"""Local wake, post-wake speech gate and subscription voice session lifecycle."""

import asyncio
import contextlib
import ctypes as C
import json
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

from session import BridgeError, Codex, Live
from terminal import Terminal, XiaoAIUSB, beep_pcm
from wakeword import DEFAULT_NAME, END, NATIVE, VOICE, WAKE, Detector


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
        if name in ("user", "assistant"):
            self.emit(name, value)
            return
        if name == "ready":
            now = self.now()
            self.window.last = now
            if self.cue and not self.prev_voice and not self.utterance:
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
                self.state_change("speaking")
            self.out_speech = True
            self.recent_audio = now
        if self.out_speech and now - self.recent_audio < 0.28:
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

    def frame(self, pcm):
        if len(pcm) != 640:
            raise BridgeError("音频帧不完整。")
        now = self.now()
        if self.ended or now < self.ignore_until or self.out_speech:
            return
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
        # Only the post-trigger buffer can be submitted. Empty RTC packets contain silence.
        voice = bool(flags & VOICE)
        if not voice:
            self.prev_voice = False
            self.buffer.append(pcm)
            return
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
        self.buffer.clear()
        self.prev_voice = False
        self.out_speech = False
        self.io.flush()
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
        if self.out_speech:
            if now - self.recent_audio > 0.85 and self.io.pending() <= 0.002:
                self.out_speech = False
                self.io.flush()
                self.playing = False
                self.det.reset()
                self.buffer.clear()
                self.prev_voice = False
                self.window.replied(now)
                self.utterance = 0
                self.ignore_until = now + 0.09
                if self.window.one:
                    await self.reset()
                    return
                self.state_change("listening")
            return
        if self.prev_voice:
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
        json.dumps({"event": k, "value": v}, ensure_ascii=False, separators=(",", ":")), flush=True
    )


async def run(io, det, cwd, cfg, emit=send):
    stop = asyncio.Event()
    client = Codex(cwd)
    engine = Engine(io, det, client, emit, cfg["mode"], int(cfg["seconds"]), bool(cfg["cue"]))
    loop = asyncio.get_running_loop()

    def cancel():
        line = sys.stdin.buffer.readline()
        if not line or line.strip() == b"stop":
            stop.set()
        elif line.strip() == b"end":
            engine.ended = True

    loop.add_reader(sys.stdin.fileno(), cancel)
    try:
        emit("state", "checking")
        opening = asyncio.create_task(client.open())
        stopping = asyncio.create_task(stop.wait())
        await asyncio.wait([opening, stopping], return_when=asyncio.FIRST_COMPLETED)
        if stop.is_set():
            opening.cancel()
            await asyncio.gather(opening, return_exceptions=True)
            return
        stopping.cancel()
        await opening
        emit("account", client.plan)
        io.open()
        emit("device", True)
        engine.start()
        start = prev = check = level = time.monotonic()
        peak = 0
        live_time = 0
        while not stop.is_set():
            now = time.monotonic()
            if now - check > 0.55:
                if not io.alive() or now - prev > 2.5:
                    raise BridgeError("USB 音箱连接已断开或收音暂停。")
                check = now
            if now - start >= cfg["limit"]:
                break
            for _ in range(6):
                b = io.read()
                if b is None:
                    break
                prev = now
                peak = max(peak, max(map(abs, memoryview(b).cast("h")), default=0))
                engine.frame(b)
            await engine.tick()
            if now - level >= 0.15:
                if engine.live:
                    live_time += now - level
                if live_time >= 300:
                    raise BridgeError("本次语音累计已达 5 分钟，已停止。")
                emit("level", round(peak / 32768, 3))
                level = now
                peak = 0
            await asyncio.sleep(0.01)
    finally:
        loop.remove_reader(sys.stdin.fileno())
        io.close()
        try:
            await engine.reset()
        finally:
            await client.close()
            det.close()


async def main():
    # The only application input is a small set of local preferences, never credentials.
    cfg = json.loads(sys.stdin.buffer.readline(4096))
    cfg["limit"] = max(15, min(3600, int(cfg.get("limit", 900))))
    root = Path(__file__).resolve().parent.parent
    folder = root / "assets"
    io = XiaoAIUSB(
        folder / "lib/libaudio.dylib", min(0.65, max(0.02, float(cfg.get("volume", 0.3))))
    )
    if not io.device():
        raise BridgeError("请用数据线连接一台小爱音箱 Pro。不会切到内置麦克风。")
    lib = C.CDLL(str(folder / "lib/libSpeakerHub.dylib"))
    det = Detector(lib, folder / "kws", cfg.get("name", DEFAULT_NAME))
    with tempfile.TemporaryDirectory(prefix="openspeaker-empty-") as cwd:
        await run(io, det, cwd, cfg)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BridgeError as e:
        send("error", str(e))
    except ValueError as e:
        send(
            "error",
            str(e)[:84] if any("\u4e00" <= x <= "\u9fff" for x in str(e)) else "无法读取偏好设置。",
        )
    except BrokenPipeError:
        pass
    except Exception as e:  # noqa: BLE001 - redact provider details at the UI boundary
        send("error", "本次语音未连接 · " + type(e).__name__)
    finally:
        with contextlib.suppress(BrokenPipeError):
            send("stopped", True)
