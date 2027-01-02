"""Isolation, ordering and fallback of preconnected Home voice. No network."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from home_voice import Household
from hub import Hub
from live_tasks import NativeVoice
from session import BridgeError, VoiceTrack


class Parked(unittest.IsolatedAsyncioTestCase):
    async def test_no_silence_or_speech_before_claim(self):
        t = VoiceTrack()
        t.park()
        queued = asyncio.create_task(t.recv())
        try:
            await asyncio.sleep(0.04)
            self.assertFalse(queued.done())
            self.assertEqual(t.seq, 0)
            self.assertEqual(t.frames_sent, 0)
            t.push(b"\x01\x08" * 320)
            t.activate()
            first = await asyncio.wait_for(queued, 0.2)
            self.assertEqual(bytes(first.planes[0])[:640], b"\x01\x08" * 320)
            self.assertEqual(first.pts, 0)
        finally:
            queued.cancel()
            await asyncio.gather(queued, return_exceptions=True)

    async def test_no_stale_media_or_task_on_inactive_channel(self):
        c = SimpleNamespace(
            plan="plus",
            account_scope="verified",
            last_check=1e12,
            handler=None,
            check_account=AsyncMock(),
        )
        v = NativeVoice(c, Mock(), Mock(), None, controls=False)
        v.negotiate = AsyncMock()
        try:
            await v.prime()
            v.transport_event({"type": "turn.created", "turn": {"role": "user", "id": "old"}})
            self.assertFalse(v.channel_tasks.active)
            self.assertTrue(v.mic.paused)
            self.assertFalse(v.active)
            v.signal.assert_not_called()
            v.mic.gate = lambda: False
            await v.connect()
            self.assertTrue(v.mic.paused)
            self.assertFalse(v.active)
            self.assertEqual(v.negotiate.await_count, 1)
        finally:
            await v.close()

    async def test_held_track_cannot_send_room_audio_in_silence_mode(self):
        mic = VoiceTrack()
        mic.park(silence=True)
        mic.push(b"\x09\x12" * 320)
        sample = await mic.recv()
        self.assertEqual(bytes(sample.planes[0])[:640], bytes(640))
        self.assertEqual(mic.frames_sent, 0)
        self.assertEqual(mic.queue.qsize(), 1)
        mic.activate()
        self.assertEqual(bytes((await mic.recv()).planes[0])[:640], b"\x09\x12" * 320)
        self.assertEqual(mic.frames_sent, 1)

    async def test_recheck_account_before_activation_and_context(self):
        c = SimpleNamespace(
            plan="plus",
            account_scope="verified",
            last_check=1e12,
            handler=None,
            check_account=AsyncMock(),
        )
        v = NativeVoice(c, Mock(), Mock(), None, controls=False)
        v.negotiate = AsyncMock()
        v.before_audio = Mock()
        try:
            await v.prime()
            c.check_account.side_effect = BridgeError("changed")
            with self.assertRaises(BridgeError):
                await v.connect()
            v.before_audio.assert_not_called()
            self.assertTrue(v.mic.paused)
        finally:
            await v.close()


class OnStandby(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.log = []
        self.h = Hub("/unused", lambda *e: self.log.append(e))
        self.service = Household(self.h, None, {"preconnect": 180, "tasks": False})
        self.c = self.service.client = SimpleNamespace(
            plan="plus",
            account_scope="verified",
            last_check=1e12,
            handler=None,
            check_account=AsyncMock(),
            proc=SimpleNamespace(returncode=None),
        )
        self.network = AsyncMock()
        self.patch = patch.object(NativeVoice, "negotiate", self.network)
        self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop()
        await self.service.close_spare()

    async def warm(self):
        self.service.notify("home", "standby")
        await asyncio.sleep(0.025)
        self.assertIsNotNone(self.service.spare)
        return self.service.spare

    async def test_exactly_one_connection_used_and_only_after_wake(self):
        self.h.dialogue.begin("verified")
        self.h.dialogue.note("user", "记住红色月亮")
        spare = await self.warm()
        self.service.notify("home", "standby")
        self.assertEqual(self.network.await_count, 1)
        self.assertEqual(spare.recall, "")
        spare.channel = SimpleNamespace(send=Mock(), readyState="open")
        self.service.notify("home", "conversation")
        signal = Mock()
        v = self.service._make(self.c, signal, Mock())
        self.assertIs(v, spare)
        self.assertIsNone(self.service.spare)
        v.mic.gate = lambda: True
        try:
            await v.connect()
            self.assertEqual(self.network.await_count, 1)
            self.assertTrue(v.active)
            self.c.check_account.assert_awaited()
            signal.assert_called_with("ready", "")
            v.channel.send.assert_not_called()
            v.channel_tasks.input(True, False)
            v.on_first_speech()
            v.on_first_speech()
            self.assertIn("红色月亮", str(v.channel.send.call_args))
            self.assertEqual(v.channel.send.call_count, 1)
        finally:
            await v.close()

    async def test_warm_start_drops_unprompted_output_before_first_user(self):
        await self.warm()
        self.service.notify("home", "conversation")
        play = Mock()
        signal = Mock()
        v = self.service._make(self.c, signal, play)
        pcm = b"\xff\x09" * 960
        try:
            await v.connect()
            v.deliver_audio(pcm)
            v.transport_event(
                {
                    "type": "turn.done",
                    "turn": {"role": "assistant", "id": "uninvited", "transcript": "unexpected"},
                }
            )
            self.assertNotIn("unexpected", str(signal.call_args_list))
            play.assert_not_called()
            v.channel_tasks.input(True, False)
            v.on_first_speech()
            v.deliver_audio(pcm)
            play.assert_not_called()
            v.transport_event({"type": "turn.created", "turn": {"role": "user", "id": "first"}})
            v.deliver_audio(pcm)
            play.assert_called_once()
        finally:
            await v.close()

    async def test_mute_native_disconnect_or_stop_release_the_reservation(self):
        for phase in ("muted", "native", "searching", "quiet", "offline"):
            old = await self.warm()
            self.service.notify("home", phase)
            await asyncio.sleep(0.02)
            self.assertTrue(old.done)
            self.assertIsNone(self.service.spare)

    async def test_remote_idle_close_is_immediate_even_when_rtc_is_connected(self):
        v = await self.warm()
        v.transport_event({"type": "session.closed"})
        self.assertTrue(v.invalid.is_set())
        await asyncio.sleep(0.03)
        self.assertIsNone(self.service.spare)
        self.assertTrue(v.done)
        self.assertIn(("preconnect", "off"), self.log)

    async def test_expiry_does_not_reconnect_forever(self):
        self.service.preconnect = 0.045
        old = await self.warm()
        await asyncio.sleep(0.09)
        self.assertIsNone(self.service.spare)
        self.assertEqual(self.network.await_count, 1)
        self.assertTrue(old.done)
        v = self.service._make(self.c, Mock(), Mock())
        try:
            await v.connect()
            self.assertTrue(v.active)
        finally:
            await v.close()

    async def test_half_open_handshake_can_be_claimed_without_duplicate_start(self):
        event = asyncio.Event()
        self.network.side_effect = event.wait
        old = await self.warm()
        self.service.notify("home", "conversation")
        voice = self.service._make(self.c, Mock(), Mock())
        self.assertIs(voice, old)
        task = asyncio.create_task(voice.connect())
        try:
            await asyncio.sleep(0.01)
            self.assertFalse(task.done())
            self.assertTrue(voice.mic.paused)
            event.set()
            await asyncio.wait_for(task, 0.5)
            self.assertEqual(self.network.await_count, 1)
        finally:
            event.set()
            await voice.close()

    async def test_failure_reverts_to_cold_voice_and_never_auto_retries(self):
        self.network.side_effect = BridgeError("unavailable")
        self.service.notify("home", "standby")
        await asyncio.sleep(0.04)
        self.assertIsNone(self.service.spare)
        self.assertEqual(self.network.await_count, 1)
        self.network.side_effect = None
        v = self.service._make(self.c, Mock(), Mock())
        try:
            await v.connect()
            self.assertTrue(v.active)
        finally:
            await v.close()

    async def test_disabled_or_local_does_not_open_live(self):
        for config in ({"preconnect": 0}, {"voice": "melo", "preconnect": 180}):
            s = Household(self.h, None, config)
            s.client = self.c
            s.notify("home", "standby")
            await asyncio.sleep(0.02)
            await s.close_spare()
        self.network.assert_not_awaited()
