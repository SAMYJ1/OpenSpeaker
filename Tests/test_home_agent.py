"""Isolated home voice routing, no account calls."""

import asyncio
import sys
import unittest
from pathlib import Path

import numpy as np
from agents import AgentSpec
from home_voice import ExternalChat, cue_pcm, receiver_gain


class AgentChat(unittest.IsolatedAsyncioTestCase):
    async def test_selected_agent_gets_the_first_question_and_followup(self):
        spec = AgentSpec(
            "acp",
            "Lab",
            sys.executable,
            ("-I", "-B", str(Path(__file__).with_name("acp_fixture.py").resolve())),
        )
        chat = ExternalChat(spec)
        try:
            self.assertEqual(await chat.ask("你好"), "测试通过")
            previous = chat.client
            self.assertEqual(await chat.ask("刚才的数字呢"), "测试通过")
            self.assertIs(chat.client, previous)
        finally:
            await chat.shutdown()
        self.assertIsNone(chat.client)

    def test_array_gain_has_headroom_and_silent_is_silent(self):
        self.assertEqual(receiver_gain(bytes(640), 16), bytes(640))
        values = np.array([100, -100, 32000, -32768], dtype="<i2")
        self.assertEqual(
            list(np.frombuffer(receiver_gain(values.tobytes(), 16), dtype="<i2")),
            [1600, -1600, 32767, -32768],
        )
        self.assertEqual(len(cue_pcm()), 6 * 1920)

    def test_empty_invocation_does_not_start_agent(self):
        spec = AgentSpec("acp", "Lab", "/nonexistent", ())
        handler = ExternalChat(spec)
        self.assertIsNone(handler.client)


class BootTests(unittest.IsolatedAsyncioTestCase):
    async def test_host_disconnect_and_restart_are_independent_of_usb(self):
        import tempfile
        from unittest.mock import patch

        from hub import Hub

        with tempfile.TemporaryDirectory() as d:
            events = []
            h = Hub(Path(d) / "home", lambda *args: events.append(args))
            starts = []

            class Fixture:
                def __init__(self, hub, assets, config):
                    self.hub = hub

                async def serve(self):
                    starts.append(True)
                    await self.hub.stop.wait()

            with (
                patch("home_voice.Household", Fixture),
                patch("hub.XiaoAIUSB", side_effect=AssertionError),
            ):
                for _ in range(2):
                    h.accept({"cmd": "home"})
                    await asyncio.sleep(0.01)
                    self.assertIsNotNone(h.voice)
                    h.accept({"cmd": "stop"})
                    await asyncio.wait_for(h.voice, 2)
            self.assertEqual(starts, [True, True])


class ProofTests(unittest.TestCase):
    def test_first_setup_records_counts_only_and_detaches_when_unlinked(self):
        import tempfile

        from home_storage import InstallationCounts

        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            observer = InstallationCounts(path, "a" * 24)
            observer.record("board", {"up": 2, "down": 4, "answer": "hidden", "key": "hidden"})
            observer.record("user", "hidden")
            observer.record("assistant", "hidden")
            f = next(path.iterdir())
            self.assertEqual(f.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("hidden", f.read_text())
            self.assertNotIn("answer", f.read_text())
            f.unlink()
            observer.record("board", {"up": 8})
            self.assertFalse(list(path.iterdir()))

    def test_no_observation_by_default(self):
        from home_storage import InstallationCounts

        c = InstallationCounts(Path("/not-a-host"), "")
        self.assertIsNone(c.path)
