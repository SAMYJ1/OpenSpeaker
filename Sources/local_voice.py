"""Generate Chinese speech on this Mac. No system voices and no audio files."""

import asyncio
import ctypes as C
import re
import threading

import numpy as np
from session import BridgeError


class Waveform(C.Structure):
    _fields_ = [
        ("samples", C.POINTER(C.c_float)),
        ("n", C.c_int32),
        ("rate", C.c_int32),
    ]


def pronounce(text):
    text = re.sub(r"(?i)codex", "扣戴克斯", text)
    text = re.sub(r"(?i)chatgpt", "chat G P T", text)
    text = re.sub(r"(?i)gpt", "G P T", text)
    return text.replace("…", "。").strip()


class Melo:
    """A single lazy model per listening window, with serial, cancellable chunk reads."""

    def __init__(self, lib, path):
        self.lib = lib
        self.path = path
        self.lock = threading.Lock()
        self.tts = None
        self.closed = False
        lib.mb_speaker_new.argtypes = [C.c_char_p]
        lib.mb_speaker_new.restype = C.c_void_p
        lib.mb_speak.argtypes = [C.c_void_p, C.c_char_p]
        lib.mb_speak.restype = C.POINTER(Waveform)
        lib.mb_speech_free.argtypes = [C.POINTER(Waveform)]
        lib.mb_speech_free.restype = None
        lib.mb_speaker_free.argtypes = [C.c_void_p]
        lib.mb_speaker_free.restype = None

    def open(self):
        with self.lock:
            if not self.closed and not self.tts:
                self.tts = self.lib.mb_speaker_new(str(self.path).encode())
            if not self.tts:
                raise BridgeError("无法打开本地 MeloTTS 模型，请核对应用资源。")

    def close(self):
        with self.lock:
            self.closed = True
            if self.tts:
                self.lib.mb_speaker_free(self.tts)
                self.tts = None

    def generate(self, text):
        with self.lock:
            if not self.tts:
                raise BridgeError("本地语音未就绪。")
            chunk = self.lib.mb_speak(self.tts, pronounce(text).encode())
            if not chunk:
                raise BridgeError("本地语音合成失败，请查看字幕。")
            try:
                info = chunk.contents
                if not info.samples or not (
                    8000 <= info.rate <= 96000 and 0 < info.n <= info.rate * 60
                ):
                    raise BridgeError("本地语音格式异常。")
                data = np.ctypeslib.as_array(info.samples, (info.n,))
                if not np.isfinite(data).all():
                    raise BridgeError("本地语音无法播放。")
                return pcm48(data, info.rate)
            finally:
                self.lib.mb_speech_free(chunk)

    async def __call__(self, text):
        return await asyncio.to_thread(self.generate, text)


def pcm48(samples, rate):
    size = round(len(samples) * 48000 / rate)
    raw = np.interp(np.arange(size) * (rate / 48000), np.arange(len(samples)), samples)
    gain = min(4.0, 0.55 / max(float(np.abs(raw).max(initial=0)), 0.001))
    return np.clip(raw * (30000 * gain), -32767, 32767).astype("<i2").tobytes()
