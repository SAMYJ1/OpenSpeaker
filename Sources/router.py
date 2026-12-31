"""Separate local task dialogue from a normal subscription voice call."""

import asyncio
import contextlib
import ctypes as C
import re
import tempfile
import threading
import time
import wave
from collections import deque
from pathlib import Path

from session import BridgeError, Live
from task_intent import intent


class Recognizer:
    def __init__(self, lib, folder):
        self.lib = lib
        self.lock = threading.Lock()
        lib.mb_recognizer_new.argtypes = [C.c_char_p]
        lib.mb_recognizer_new.restype = C.c_void_p
        lib.mb_recognizer_free.argtypes = [C.c_void_p]
        lib.mb_recognizer_free.restype = None
        lib.mb_recognize.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.c_void_p, C.c_int]
        lib.mb_recognize.restype = C.c_int
        self.handle = lib.mb_recognizer_new(str(folder).encode())
        if not self.handle:
            raise BridgeError("本地中文模型加载失败。")

    def decode(self, data):
        result = C.create_string_buffer(8192)
        with self.lock:
            if not self.handle or not self.lib.mb_recognize(
                self.handle, data, len(data) // 2, result, len(result)
            ):
                raise BridgeError("未听清指令，请重试。")
        text = re.sub(r"<\|[^>]*\|>", "", result.value.decode("utf8", "replace"))
        return text.strip()

    def close(self):
        with self.lock:
            if self.handle:
                self.lib.mb_recognizer_free(self.handle)
                self.handle = None


async def synthesize(text):
    """Only sanitized short replies. No input recording or shell interpolation."""
    text = re.sub(r"[\[\]<>\x00-\x1f]", " ", text)[:178]
    with tempfile.TemporaryDirectory(prefix="openspeaker-reply-") as d:
        dest = Path(d) / "reply.wav"
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/say",
            "-v",
            "Tingting",
            "-r",
            "238",
            "-f",
            "-",
            "-o",
            str(dest),
            "--file-format=WAVE",
            "--data-format=LEI16@48000",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(proc.communicate(text.encode()), 10)
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                await proc.wait()
        if proc.returncode != 0:
            raise BridgeError("本地语音合成失败，请安装普通话声音 Tingting。")
        with wave.open(str(dest), "rb") as wav:
            if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (48000, 1, 2):
                raise BridgeError("本地语音格式不符。")
            raw = wav.readframes(48000 * 50)
        if not raw:
            raise BridgeError("没有生成本地回答。")
        return raw


class SpeechBuffer:
    def __init__(self):
        self.frames = deque()
        self.queue = self
        self.last = 0

    def push(self, b):
        if len(self.frames) >= 1200:
            raise BridgeError("这句指令太长，请分句说。")
        self.frames.append(b)
        self.last = time.monotonic()

    def empty(self):
        return not self.frames

    def clear(self):
        self.frames.clear()


class RoutedVoice:
    """Classifies one post-wake utterance locally. Never trusts model output as a command."""

    def __init__(
        self, client, signal, audio, tasks, recognizer, speaker=synthesize, live_type=Live
    ):
        self.client = client
        self.signal = signal
        self.audio = audio
        self.tasks = tasks
        self.recognizer = recognizer
        self.speaker = speaker
        self.live_type = live_type
        self.active = False
        self.done = False
        self.mic = SpeechBuffer()
        self.remote = None
        self.dispatch = None
        self.local_speaking = False
        self.remote_wait = False
        self.external_answer = None
        self.remote_since = 0
        self.defer_cue = True
        self.replied_local = False
        self.handled = 0

    @property
    def busy(self):
        return bool(self.dispatch and not self.dispatch.done())

    @property
    def voice_confirmation(self):
        p = self.tasks.pending
        return bool(self.tasks.draft or (p and p.scope == "voice" and p.voice_ok))

    async def connect(self):
        self.active = True
        self.signal("ready", "")

    def flush_sentence(self):
        if self.done or self.busy or self.mic.empty() or self.remote_wait:
            return
        if time.monotonic() - self.mic.last < 0.20:
            return
        data = b"".join(self.mic.frames)
        self.mic.clear()
        self.dispatch = asyncio.create_task(self._answer(data))

    async def _stop_remote(self):
        obj = self.remote
        self.remote = None
        self.remote_wait = False
        if obj:
            await obj.close()

    def forwarding(self, k, v):
        if self.done or not self.remote:
            return
        if k in ("user", "assistant", "failed"):
            self.signal(k, v)

    def return_audio(self, pcm):
        if self.done or not self.remote or self.local_speaking:
            return
        if self.remote_wait and max(map(abs, memoryview(pcm).cast("h")), default=0) > 125:
            self.remote_wait = False
        self.audio(pcm)

    async def _speak(self, msg):
        self.signal("assistant", msg)
        self.local_speaking = True
        try:
            reply = await self.speaker(msg)
            started = time.monotonic()
            for pos in range(0, len(reply), 9600):
                if self.done:
                    return
                self.audio(reply[pos : pos + 9600])
                await asyncio.sleep(
                    max(0, started + (pos + 9600) / 96000 - time.monotonic() - 0.18)
                )
        finally:
            self.local_speaking = False

    async def _answer(self, pcm):
        try:
            text = await asyncio.to_thread(self.recognizer.decode, pcm)
            if self.done:
                return
            self.tasks.expire()
            action = intent(text, self.tasks.pending is not None)
            if not text or text in ("嗯。", "。", "啊。"):
                return
            self.handled += 1
            if action or self.tasks.pending or self.tasks.draft:
                self.signal("user", text[:380])
                await self._stop_remote()
                if self.done:
                    return
                try:
                    reply = await self.tasks.spoken(text)
                except (BridgeError, TimeoutError, OSError, ValueError):
                    reply = "未收到可靠回执，请查看 Codex。不会自动重试。"
                if not self.done:
                    await self._speak(reply)
                return
            if re.search("任务|追加要求|确认新建|确认追加|[Cc]odex", text):
                self.signal("user", text[:380])
                await self._speak("没听清任务口令，请说列出任务、查询进度、新建任务，或追加要求。")
                return
            # A generic question keeps the direct subscription conversation. Do not
            # upload stored task records, assistant responses, or local control commands.
            if not self.remote:
                self.remote = self.live_type(self.client, self.forwarding, self.return_audio)
                self.signal("connecting_voice", "")
                await asyncio.wait_for(self.remote.connect(), 28)
            if self.done:
                return
            self.remote_wait = True
            self.remote_since = time.monotonic()
            self.signal("forwarded", "")
            for pos in range(0, len(pcm), 640):
                while self.remote.mic.queue.qsize() > 280 and not self.done:
                    await asyncio.sleep(0.02)
                if self.done:
                    return
                self.remote.mic.push(pcm[pos : pos + 640])
        except asyncio.CancelledError:
            raise
        except BridgeError as err:
            self.signal("failed", str(err))
        except Exception as err:  # noqa: BLE001 - the UI must not receive raw provider errors
            self.signal("failed", "语音处理失败 · " + type(err).__name__)

    async def close(self):
        self.done = True
        self.active = False
        self.mic.clear()
        if self.dispatch and not self.dispatch.done():
            self.dispatch.cancel()
            await asyncio.gather(self.dispatch, return_exceptions=True)
        await self._stop_remote()
        self.tasks.forget_voice()
