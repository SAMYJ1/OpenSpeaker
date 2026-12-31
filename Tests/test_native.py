"""No microphone, external client or user account required."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bridge import Engine
from handoff import Handoff
from live_tasks import NativeVoice, TaskChannel
from session import BridgeError, VoiceTrack
from task_intent import Intent
from tasks import Task, Tasks
from test_core import Detection, NoDevice
from test_tasks import FakeClient
from wakeword import END, NATIVE, VOICE


class Stream(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.time = 1.0
        self.events = []
        self.det = Detection()
        self.channel = TaskChannel(
            None, lambda *a: None, AsyncMock(), enabled=False, clock=lambda: self.time
        )
        self.io = NoDevice()
        self.aec = Mock()
        self.aec.tail = 0
        self.aec.process.side_effect = lambda x: x
        self.aec.residual.side_effect = lambda x: x
        self.model = Mock()
        self.e = Engine(
            self.io,
            self.det,
            None,
            lambda *a: self.events.append(a),
            duplex=self.aec,
            turn_model=self.model,
        )
        self.e.now = lambda: self.time
        self.live = SimpleNamespace(
            active=True,
            native=True,
            channel_tasks=self.channel,
            voice_confirmation=False,
            busy=True,
            remote_wait=True,
            mic=VoiceTrack(),
            interrupt=Mock(),
            close=AsyncMock(),
        )
        self.e.live = self.live
        self.e.window.reset(self.time)

    async def asyncTearDown(self):
        await self.e.reset()

    async def test_audio_while_speaker_and_task_active(self):
        self.e.remote(b"\x00\x20" * 960)
        self.det.flags = VOICE
        frames = [bytes([j]) * 640 for j in range(65)]
        for x in frames:
            self.e.frame(x)
            self.time += 0.02
            await self.e.tick()
        self.assertEqual([self.live.mic.queue.get_nowait() for _ in frames], frames)
        self.aec.consider.assert_not_called()
        self.model.predict.assert_not_called()
        self.live.interrupt.assert_not_called()
        self.assertGreater(self.aec.process.call_count, 20)

    async def test_even_non_vad_frames_stream_after_wake(self):
        self.det.flags = 0
        self.e.frame(b"\x02" * 640)
        self.assertEqual(self.live.mic.queue.get_nowait(), b"\x02" * 640)
        self.assertFalse(self.channel.origin)

    async def test_explicit_local_end_or_native_still_wins(self):
        for flag in (END, NATIVE):
            self.e.ended = False
            self.e.live = self.live
            self.e.out_speech = True
            self.det.flags = flag
            self.e.frame(bytes(640))
            self.assertTrue(self.e.ended)
            self.assertTrue(self.live.mic.queue.empty())
            await self.e.tick()
            self.assertIsNone(self.e.live)

    async def test_silent_timeout(self):
        self.time += 46
        await self.e.tick()
        self.assertIsNone(self.e.live)

    async def test_no_suppression_or_mic_clearing_on_receipts(self):
        c = SimpleNamespace(handler=None, request=AsyncMock())
        v = NativeVoice(c, Mock(), Mock(), None, controls=False)
        v.active = True
        v.tid = "voice"
        v.mic.push(b"c" * 640)
        await v.publish_receipt("example")
        self.assertEqual(v.mic.queue.get_nowait(), b"c" * 640)
        self.assertEqual(c.request.await_args.args[0], "thread/realtime/appendText")
        await v.close()


class NativeTaskRouting(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.notes = []
        self.receipt = AsyncMock()
        self.t = Tasks("/unused", lambda *_: None, FakeClient())
        self.t.ready = True
        self.t.snapshot = [Task("one", "虚构练习", "active", "a1", "正在检查")]
        self.t.ordered = [("one", "a1")]
        self.t.refresh = AsyncMock(return_value=self.t.snapshot)
        self.t.fetch = AsyncMock(return_value=self.t.snapshot[0])
        self.clock = 100.0
        self.link = TaskChannel(
            self.t,
            lambda *x: self.notes.append(x),
            self.receipt,
            enabled=True,
            clock=lambda: self.clock,
        )
        self.index = 0

    async def asyncTearDown(self):
        await self.link.close()

    def say(self, text, *, origin=True, overlap=False, identifier=None, role="user"):
        self.index += 1
        if origin:
            self.link.input(False, False)
            self.link.input(True, overlap)
        t = {"id": identifier or str(self.index), "role": role, "transcript": text}
        self.link.packet({"type": "turn.created", "turn": t})
        self.link.packet({"type": "turn.done", "turn": t})

    async def hear(self, text, **kw):
        self.say(text, **kw)
        if self.link.worker:
            await self.link.worker

    def playback(self):
        self.clock += 1
        self.link.output()
        self.clock += 1

    async def test_close_and_ordinary_questions_do_not_modify(self):
        await self.hear("帮我看看今天的日期")
        self.receipt.assert_not_awaited()
        self.assertFalse(self.t.client.actions)
        self.assertFalse(self.t.pending)

    async def test_final_user_only_and_no_duplicates(self):
        self.link.input(True, False)
        self.link.packet({"type": "input_transcript.added", "item": {"text": "新建任务，写一首诗"}})
        self.link.packet({"type": "turn.delta", "delta": "确认创建"})
        self.link.packet(
            {
                "type": "turn.done",
                "turn": {"id": "unknown", "role": "user", "transcript": "新建任务写诗"},
            }
        )
        await self.hear("新建任务，列一份计划", role="assistant")
        self.assertFalse(self.t.pending)
        await self.hear("第一个进度怎么样了", identifier="same")
        await self.hear("第一个进度怎么样了", identifier="same")
        self.t.fetch.assert_awaited_once_with("one")
        self.assertFalse(self.t.client.actions)

    async def test_no_acoustic_source_no_command(self):
        await self.hear("新建任务，写三条建议", origin=False)
        self.assertIsNone(self.t.pending)
        self.receipt.assert_not_awaited()

    async def test_creation_after_prompt_and_fresh_speech(self):
        await self.hear("新 建 任 务 ，只写一行。")
        self.assertIsNotNone(self.t.pending)
        self.assertFalse(self.t.client.actions)
        await self.hear("确认创建")
        self.assertFalse(self.t.client.actions)
        self.playback()
        await self.hear("确认创建", overlap=True)
        self.assertFalse(self.t.client.actions)
        self.playback()
        await self.hear("确认创建")
        await self.hear("确认创建")
        self.assertEqual([name for name, _ in self.t.client.actions].count("turn/start"), 1)

    async def test_replaced_confirmation_fails_under_lock(self):
        self.t.propose("new", "初始草稿")
        old = self.t.pending.key
        self.t.propose("new", "新草稿")
        msg = await self.t.handle(Intent("confirm_new"), expected_key=old)
        self.assertIn("变化", msg)
        self.assertFalse(self.t.client.actions)

    async def test_audio_and_transcript_not_blocked_on_slow_lookup(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def stall(tid):
            started.set()
            await release.wait()
            return self.t.snapshot[0]

        self.t.fetch = stall
        self.say("查看第一个任务进度")
        await asyncio.wait_for(started.wait(), 0.5)
        self.say("二十七加一")
        self.assertIn(("user", "二十七加一"), self.notes)
        self.assertTrue(self.link.busy)
        release.set()
        await self.link.worker
        self.receipt.assert_awaited_once()

    async def test_handoff_custom_phrase_only(self):
        calls = []
        self.link.handoff = Handoff("呼叫点点", lambda x: calls.append(x) or True)
        await self.hear("不要呼叫点点")
        await self.hear("呼叫点点", role="assistant")
        self.assertFalse(calls)
        await self.hear("呼 叫 点 点。", identifier="dot1")
        await self.hear("呼叫点点。", identifier="dot1")
        self.assertEqual(calls, ["dot"])
        self.assertFalse(self.t.client.actions)
        self.receipt.assert_not_awaited()
        self.assertIsNone(Handoff.from_settings({"enabled": False}, lambda *_: None))
        with self.assertRaises(BridgeError):
            Handoff("确认创建", lambda *_: None)

    async def test_closing_drops_unsubmitted_turns(self):
        self.say("新建任务，写一份简短计划")
        await self.link.close()
        self.assertFalse(self.t.client.actions)
        self.assertIsNone(self.t.pending)
        self.assertTrue(self.link.queue.empty())


if __name__ == "__main__":
    unittest.main()
