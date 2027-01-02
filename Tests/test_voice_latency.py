"""Synthetic timing and audio-gate checks. No actual microphone or subscription."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from session import BridgeError, Codex, Live, VoiceTrack


class Startup(unittest.IsolatedAsyncioTestCase):
    async def test_backlog_sent_in_order_faster_than_realtime_then_nominal(self):
        mic = VoiceTrack()
        samples = [bytes([n + 1, 10]) * 320 for n in range(75)]
        for b in samples:
            mic.push(b)
        mic.paused = False
        ticks = []
        loop = asyncio.get_running_loop()
        instant = [loop.time()]

        async def sleep(delay):
            instant[0] += max(0, delay)

        with (
            patch.object(loop, "time", side_effect=lambda: instant[0]),
            patch("session.asyncio.sleep", sleep),
        ):
            for j, raw in enumerate(samples):
                frame = await mic.recv()
                ticks.append(instant[0])
                self.assertEqual(bytes(frame.planes[0])[:640], raw)
                self.assertEqual(frame.pts, j * 320)
            self.assertLess(ticks[59] - ticks[0], 0.70)
            self.assertAlmostEqual(ticks[-1] - ticks[-2], 0.02, places=5)
        mic.push(samples[0])
        mic.gate = lambda: False
        self.assertEqual(bytes((await mic.recv()).planes[0])[:640], bytes(640))
        self.assertTrue(mic.queue.empty())

    async def test_negotiation_overlaps_refresh_but_media_waits_for_both(self):
        client = Codex("/unused")
        client.plan = "plus"
        client.account_scope = "owner"
        client.check_account = AsyncMock()
        release = asyncio.Event()
        client.refresh_limits = AsyncMock(side_effect=release.wait)
        client.request = AsyncMock(side_effect=AssertionError("no live RPC in unit tests"))
        ready = asyncio.Event()
        voice = Live(client, Mock(), Mock())

        async def negotiate():
            self.assertTrue(client.check_account.await_count)
            ready.set()

        voice.negotiate = negotiate
        voice.before_audio = Mock()
        task = asyncio.create_task(voice.connect())
        try:
            for _ in range(6):
                await asyncio.sleep(0)
            self.assertTrue(ready.is_set())
            self.assertTrue(voice.mic.paused)
            self.assertFalse(voice.active)
            voice.before_audio.assert_not_called()
            release.set()
            await task
            self.assertTrue(voice.active)
            self.assertFalse(voice.mic.paused)
            voice.before_audio.assert_called_once()
        finally:
            release.set()
            await asyncio.gather(task, return_exceptions=True)
            await voice.close()

    async def test_genuine_queued_speech_can_route_after_a_slow_connection(self):
        from live_tasks import NativeVoice

        for spoken in (True, False):
            with self.subTest(spoken=spoken):
                service = SimpleNamespace(draft=None, pending=None)
                v = NativeVoice(
                    SimpleNamespace(handler=None), Mock(), Mock(), service, controls=False
                )
                q = v.channel_tasks
                try:
                    t = [12.0]
                    q.clock = lambda t=t: t[0]
                    q.input(True, False)
                    q.input(False, False)
                    v.mic.push(b"\x05\x05" * 320 if spoken else bytes(640), quiet=not spoken)
                    t[0] += 12
                    v.before_audio()
                    q.packet({"type": "turn.created", "turn": {"id": "a", "role": "user"}})
                    self.assertEqual(bool(q.active.get("a")), spoken)
                finally:
                    await v.close()

    async def test_refresh_error_cancels_handshake_and_never_releases_media(self):
        c = SimpleNamespace(
            plan="plus",
            account_scope="valid",
            last_check=0,
            handler=None,
            check_account=AsyncMock(),
            refresh_limits=AsyncMock(side_effect=BridgeError("no allowance")),
        )
        voice = Live(c, Mock(), Mock())
        voice.negotiate = asyncio.Event().wait
        voice.before_audio = Mock()
        try:
            with self.assertRaises(BridgeError):
                await asyncio.wait_for(voice.connect(), 0.5)
            voice.before_audio.assert_not_called()
            self.assertFalse(voice.active)
            self.assertTrue(voice.mic.paused)
        finally:
            await voice.close()
