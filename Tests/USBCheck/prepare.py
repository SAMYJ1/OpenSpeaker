"""Create test-only prompts on this Mac. No playback, capture or network."""

import ctypes as C
import sys
from pathlib import Path

import numpy as np
from local_voice import Melo
from wakeword import DEFAULT_NAME, keywords


def make(assets, out):
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    speech = Melo(lib, assets / "tts")
    speech.open()
    try:
        for filename, text in {
            "prompt.pcm": "这是小白的本地播放测试。请现在叫原来的助手，问它现在几点了。听到唤醒后，我会停止播报，把声音交给它。",
            "mute.pcm": "现在请短按一次禁麦键，只按一下，不要长按。确认灯亮以后请先保持，等窗口显示测试结果再恢复。",
        }.items():
            x = np.frombuffer(speech.generate(text), "<i2").astype(float)
            if not 3 * 48000 <= len(x) <= 12 * 48000:
                raise ValueError("unexpected prompt length")
            y = np.clip(x * min(0.8, 24000 / max(1, np.max(np.abs(x)))), -26000, 26000).astype(
                "<i2"
            )
            (out / filename).write_bytes(y.tobytes())
        (out / "key.txt").write_text(keywords(assets / "kws", DEFAULT_NAME))
    finally:
        speech.close()


if __name__ == "__main__":
    make(*map(Path, sys.argv[1:]))
