import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge import Engine, Window
from session import (
    BridgeError,
    VoiceTrack,
    allowance,
    command,
    environment,
    subscription,
)
from wakeword import END, NATIVE, VOICE, WAKE, aliases, keywords


class Preferences(unittest.TestCase):
    def test_multiple(self):
        self.assertEqual(aliases("小白小白、你好小白"), ["小白小白", "你好小白"])
        self.assertEqual(aliases("你好星河, hello bridge"), ["你好星河", "hello bridge"])
        for invalid in ["", "咦", "A.B", "甲乙,丙丁,戊己,庚辛,壬癸", "name@x", "foo\n@END"]:
            with self.assertRaises(ValueError):
                aliases(invalid)

    def test_pinyin(self):
        with tempfile.TemporaryDirectory() as d:
            t = Path(d) / "tokens.txt"
            t.write_text(
                "\n".join(
                    f"{x} {i}"
                    for i, x in enumerate(
                        [
                            "x",
                            "iǎo",
                            "b",
                            "ái",
                            "n",
                            "ǐ",
                            "h",
                            "ǎo",
                            "ài",
                            "t",
                            "óng",
                            "x",
                            "ué",
                            "j",
                            "ié",
                            "sh",
                            "ù",
                            "d",
                            "uì",
                            "uà",
                        ]
                    )
                )
            )
            s = keywords(d, "小白小白， 你好小白,小白小白")
            self.assertEqual(s.count("@WAKE"), 2)
            self.assertIn("x iǎo b ái x iǎo b ái @WAKE0", s)
            for forbidden in ["小爱同学", "小爱", "结束对话"]:
                with self.assertRaises(ValueError):
                    keywords(d, forbidden)

    def test_auth(self):
        self.assertEqual(subscription({"type": "chatgpt", "planType": "pro"}), "pro")
        for a in [{}, {"type": "apiKey"}, {"type": "chatgpt", "planType": "unknown"}]:
            with self.assertRaises(BridgeError):
                subscription(a)
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "test",
                "OPENAI_BASE_URL": "example.invalid",
                "CODEX_API_KEY": "fake",
            },
        ):
            self.assertFalse(
                any(
                    k in environment()
                    for k in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "CODEX_API_KEY")
                )
            )

    def test_providers(self):
        for cfg in [
            {"model_provider": "other"},
            {"chatgpt_base_url": "invalid"},
            {"model_providers": {"openai": {}}},
        ]:
            with self.assertRaises(BridgeError):
                command(cfg)

    def test_budget(self):
        w = {"usedPercent": 26}
        self.assertTrue(allowance({"rateLimits": {"primary": w}}))
        for q in [
            {},
            {"primary": {"usedPercent": 96}},
            {"primary": w, "spendControlReached": True},
            {"secondary": w, "rateLimitReachedType": "other"},
            {"secondary": w, "primary": {"usedPercent": 100}},
        ]:
            with self.assertRaises(BridgeError):
                allowance({"rateLimits": q})

    def test_times(self):
        for secs in (30, 45, 60):
            w = Window("chat", secs)
            w.reset(10)
            w.replied(15)
            self.assertEqual(w.remaining(15 + secs - 1), 1)
            self.assertEqual(w.remaining(15 + secs), 0)
            self.assertFalse(w.one)
        w = Window("auto", 45)
        w.reset(10)
        w.speak(10.2)
        self.assertTrue(w.one)
        w.reset(20)
        w.speak(22)
        self.assertFalse(w.one)
        self.assertTrue(Window("each", 45).one)
        for config in [("invalid", 45), ("each", 61), ("chat", 10)]:
            with self.assertRaises(ValueError):
                Window(*config)


class NoDevice:
    def __init__(self):
        self.audio = []

    def write(self, p):
        self.audio.append(p)

    def pending(self):
        return 0

    def flush(self):
        self.audio.clear()


class Detection:
    flags = 0

    def push(self, b):
        return self.flags

    def reset(self):
        self.flags = 0


class StubLive:
    def __init__(self, client, signal, audio):
        self.signal = signal
        self.mic = VoiceTrack()
        self.active = False

    async def connect(self):
        self.active = True
        self.signal("ready", "")

    async def close(self):
        self.active = False
        self.mic.clear()


class Privacy(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = 1.0
        self.io = NoDevice()
        self.e = Engine(
            self.io, Detection(), None, lambda k, v: None, cue=False, live_class=StubLive
        )
        self.e.now = lambda: self.clock
        self.e.start()

    async def asyncTearDown(self):
        await self.e.reset()

    async def trigger(self):
        self.e.det.flags = WAKE
        self.e.frame(b"w" * 640)
        await self.e.connecting
        self.clock += 1

    async def test_wake_and_followup(self):
        for _ in range(55):
            self.e.det.flags = VOICE
            self.e.frame(b"b" * 640)
        self.assertIsNone(self.e.live)
        await self.trigger()
        self.assertTrue(self.e.live.mic.queue.empty())
        self.e.det.flags = VOICE
        self.e.frame(b"c" * 640)
        self.assertEqual(self.e.live.mic.queue.get_nowait(), b"c" * 640)
        self.e.remote(b"x" * 1920)
        self.assertEqual(self.e.state, "speaking")
        self.e.frame(b"z" * 640)
        self.assertTrue(self.e.live.mic.queue.empty())
        self.clock += 1
        await self.e.tick()
        self.assertEqual(self.e.state, "listening")
        self.clock += 44
        await self.e.tick()
        self.assertTrue(self.e.live)
        self.clock += 1
        await self.e.tick()
        self.assertIsNone(self.e.live)

    async def test_stop_and_native(self):
        for key in [NATIVE, END]:
            self.clock += 0.4
            if self.e.stock_busy:
                self.e.det.flags = WAKE
                self.e.frame(b"w" * 640)
                self.assertIsNone(self.e.live)
                self.clock += 4.0
                self.e.frame(bytes(640))
                self.assertFalse(self.e.stock_busy)
            await self.trigger()
            self.e.det.flags = key
            self.e.frame(b"q" * 640)
            await self.e.tick()
            self.assertFalse(self.e.live)
            self.assertEqual(self.e.stock_busy, key == NATIVE)

    async def test_single(self):
        self.e.window = Window("each", 30)
        await self.trigger()
        self.e.remote(b"s" * 1920)
        self.clock += 1
        await self.e.tick()
        self.assertIsNone(self.e.live)

    async def test_bounded(self):
        q = VoiceTrack()
        with self.assertRaises(BridgeError):
            q.push(b"bad")
        for _ in range(650):
            q.push(bytes(640))
        with self.assertRaises(BridgeError):
            q.push(bytes(640))
        await q.recv()
        self.assertEqual(q.frames_sent, 0)
        q.clear()
        self.assertTrue(q.queue.empty())

    async def test_speaking_before_timeout(self):
        await self.trigger()
        self.clock = 45.9
        self.e.det.flags = VOICE
        self.e.frame(b"c" * 640)
        self.clock = 47
        await self.e.tick()
        self.assertIsNotNone(self.e.live)


if __name__ == "__main__":
    unittest.main()
