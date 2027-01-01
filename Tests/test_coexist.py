"""Behavioral regressions for local and network assistant priority. No devices."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bridge import Engine
from live_tasks import TaskChannel
from test_core import Detection, NoDevice, StubLive
from wakeword import NATIVE, VOICE, WAKE

PCM = bytes(640)


class Coexistence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock = 10.0
        self.io = NoDevice()
        self.det = Detection()
        self.notes = []
        self.make = Mock(side_effect=StubLive)
        self.e = Engine(
            self.io,
            self.det,
            None,
            lambda *a: self.notes.append(a),
            cue=False,
            live_class=self.make,
        )
        self.e.now = lambda: self.clock
        self.e.start()

    async def asyncTearDown(self):
        await self.e.reset()

    async def begin(self):
        self.det.flags = WAKE
        self.e.frame(PCM)
        await self.e.connecting

    async def test_wakes_disabled_until_stock_conversation_is_quiet(self):
        self.det.flags = NATIVE | WAKE
        self.e.frame(PCM)
        self.assertEqual(self.make.call_count, 0)
        self.assertTrue(self.e.stock_busy)
        for _ in range(20):
            self.clock += 0.25
            self.det.flags = VOICE | WAKE
            self.e.frame(PCM)
            await self.e.tick()
        self.assertEqual(self.make.call_count, 0)
        self.clock += 2.5
        self.det.flags = 0
        self.e.frame(PCM)
        self.assertFalse(self.e.stock_busy)
        await self.begin()
        self.assertEqual(self.make.call_count, 1)

    async def test_local_even_without_interruption_mode_releases_output(self):
        await self.begin()
        session = self.e.live
        session.mic.push(PCM)
        self.e.remote(b"\x77\x22" * 960)
        self.assertTrue(self.io.audio)
        self.det.flags = NATIVE
        self.e.frame(PCM)
        self.assertFalse(self.io.audio)
        self.assertTrue(session.mic.queue.empty())
        self.assertTrue(self.e.ended)
        self.e.remote(b"\x77\x22" * 960)
        self.assertFalse(self.io.audio)
        await self.e.tick()
        self.assertTrue(self.e.stock_busy)
        self.assertIsNone(self.e.live)

    async def test_urgent_release_ignores_late_packets_and_late_confirmations(self):
        await self.begin()
        old = self.e.live
        channel = TaskChannel(None, self.e.signal, AsyncMock(), enabled=False)
        old.channel_tasks = channel
        old.native = True
        old.mic.paused = False
        old.mic.push(PCM)
        self.e.buffer.append(PCM)
        self.e.remote(b"\x00\x50" * 960)
        self.det.flags = NATIVE | VOICE
        self.e.frame(PCM)
        self.assertTrue(old.mic.paused)
        self.assertTrue(old.mic.queue.empty())
        self.assertTrue(channel.closed)
        self.assertFalse(self.io.audio or self.e.buffer)
        self.assertFalse(self.e.playing)
        channel.packet({"type": "turn.created", "turn": {"id": "late", "role": "user"}})
        self.assertFalse(channel.active)
        await self.e.tick()
        self.assertIsNone(self.e.live)

    async def test_stock_transcript_with_an_action_cannot_make_a_draft(self):
        service = SimpleNamespace(
            forget_voice=Mock(),
            spoken=AsyncMock(),
            pending=None,
            draft=None,
            expire=Mock(),
            ordered=[],
            last_focus=None,
        )
        ch = TaskChannel(service, lambda *a: self.notes.append(a), AsyncMock(), enabled=True)
        try:
            ch.input(True, False)
            turn = {"role": "user", "id": "native", "transcript": "小爱同学，新建任务，整理资料"}
            for kind in ("turn.created", "turn.done"):
                ch.packet({"type": kind, "turn": turn})
            await asyncio.sleep(0)
            self.assertIn(("stockWake", True), self.notes)
            service.spoken.assert_not_awaited()
            self.assertTrue(ch.queue.empty())
        finally:
            await ch.close()

    async def test_state_change_between_queued_audio_and_rtc_tick(self):
        self.e.can_send = Mock(return_value=True)
        self.e.discard_input = Mock()
        await self.begin()
        mic = self.e.live.mic
        mic.paused = False
        mic.push(b"\x12\x34" * 320)
        self.e.can_send.return_value = False
        frame = await mic.recv()
        self.assertEqual(bytes(frame.planes[0])[:640], bytes(640))
        self.assertTrue(mic.paused and mic.queue.empty())
        self.assertEqual(mic.frames_sent, 0)
        self.e.remote(b"\x12\x34" * 960)
        self.assertFalse(self.io.audio)
        self.e.discard_input.assert_called()
        self.assertTrue(self.e.ended)
        await self.e.tick()
        self.assertIsNone(self.e.live)
        self.e.det.flags = WAKE
        self.e.frame(PCM)
        self.assertEqual(self.make.call_count, 1)

    async def test_early_orphaned_response_cannot_reactivate(self):
        await self.begin()
        old_signal, old_audio = self.make.call_args.args[1:]
        self.e.release_audio(stock=True)
        await self.e.tick()
        self.clock += 5
        self.e.frame(PCM)
        self.clock += 0.5
        await self.begin()
        old_audio(b"\x11\x44" * 960)
        old_signal("stockWake", True)
        self.assertFalse(self.io.audio)
        self.assertFalse(self.e.stock_busy or self.e.ended)

    async def test_handoff_not_permitted_while_stock_busy(self):
        from hub import Hub

        hub = Hub("/unused", emit=lambda *args: None)
        hub.engine = self.e
        await self.begin()
        self.e.release_audio(stock=True)
        self.assertFalse(hub.request_handoff("dot"))
        self.assertFalse(hub.destination)
        self.assertFalse(hub.stop.is_set())

    async def test_guard_disconnects_before_network_shutdown(self):
        from hub import Hub

        hub = Hub("/unused", emit=lambda *args: None)
        hub.engine = self.e
        await self.begin()
        self.e.remote(b"\x11\x44" * 960)
        self.e.live.mic.push(PCM)
        hub.accept({"cmd": "stop"})
        self.assertTrue(hub.stop.is_set())
        self.assertFalse(self.io.audio)
        self.assertTrue(self.e.live.mic.queue.empty())
        self.assertTrue(self.e.ended)

    async def test_usb_flags_report_unavailability_and_latched_reason(self):
        from session import BridgeError
        from terminal import XiaoAIUSB

        device = XiaoAIUSB.__new__(XiaoAIUSB)
        device.io = Mock()
        device.opened = False
        device.io.mb_block_reason.return_value = 0
        self.assertFalse(device.can_send())
        for rc in (-4, -5):
            device.io.mb_open.return_value = rc
            with self.assertRaisesRegex(BridgeError, "USB"):
                device.open()
            self.assertFalse(device.can_send())
        device.io.mb_open.return_value = 0
        device.open()
        self.assertTrue(device.can_send())
        for code, hint in ((1, "静音"), (2, "全零"), (3, "异常")):
            device.io.mb_block_reason.return_value = code
            device.io.mb_input_status.return_value = code
            self.assertFalse(device.can_send())
            with self.assertRaisesRegex(BridgeError, hint):
                device.check_input(poll=True)
        device.close()
        device.io.mb_block_reason.return_value = 0
        self.assertFalse(device.can_send())

    async def test_secondary_stock_detection_is_local_and_post_wake_only(self):
        from stock import StockWake

        rec = Mock()
        rec.decode.return_value = "小 爱 同 学，播报时间。"
        self.e.stock_guard = StockWake(rec)
        self.det.flags = VOICE
        for _ in range(80):
            self.e.frame(b"\x01\x02" * 320)
        self.assertFalse(self.e.stock_guard.frames)
        rec.decode.assert_not_called()
        await self.begin()
        self.det.flags = VOICE
        for _ in range(30):
            self.e.frame(b"\x11\x12" * 320)
        old = self.e.live
        await self.e.stock_guard.worker
        await self.e.tick()
        self.assertIsNone(self.e.live)
        self.assertTrue(self.e.stock_busy)
        self.assertFalse(self.e.stock_guard.frames)
        self.assertTrue(old.mic.queue.empty())
        self.assertNotIn(b"\x01\x02", rec.decode.call_args.args[0])
        self.assertNotIn("播报时间", repr(self.notes))

    async def test_no_stale_stock_votes(self):
        from stock import StockWake

        rec = Mock()
        rec.decode.return_value = "小爱同学"
        det = StockWake(rec)
        for _ in range(90):
            det.push(PCM, True)
        await det.worker
        self.assertLessEqual(len(det.frames), 88)
        det.reset()
        self.assertFalse(det.hit())
        self.assertFalse(det.frames)
        for text in ("小白小白", "小爱音箱", "和小爱同学聊天", "小爱同款"):
            rec.decode.return_value = text
            for _ in range(30):
                det.push(PCM, True)
            await det.worker
            self.assertFalse(det.hit())
            det.reset()

    async def test_stock_can_be_recognized_during_a_quiet_tail(self):
        from stock import StockWake

        rec = Mock()
        rec.decode.side_effect = ["小爱同", "小爱同学"]
        det = StockWake(rec)
        for _ in range(30):
            det.push(PCM, True)
        await det.worker
        self.assertFalse(det.hit())
        for _ in range(8):
            det.push(PCM, False)
        await det.worker
        self.assertTrue(det.hit())
        self.assertFalse(det.hit())
