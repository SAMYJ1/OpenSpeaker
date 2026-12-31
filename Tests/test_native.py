"""No microphone, external client or user account required."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bridge import Engine
from handoff import Handoff
from hub import Hub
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

    async def test_joined_wake_catches_up_only_after_queued_speech_has_played(self):
        mic = self.live.mic
        self.live.active = False
        self.det.flags = VOICE
        words = [bytes([i + 1, 0]) * 320 for i in range(120)]
        for frame in words:
            self.e.frame(frame)
        self.live.active = True
        mic.paused = False
        self.det.flags = 0
        for frame in words:
            self.e.frame(bytes(640))
            mic.clock = None  # advance one simulated hardware tick
            result = await mic.recv()
            self.assertEqual(bytes(result.planes[0])[:640], frame)
        self.e.frame(bytes(640))
        mic.clock = None
        await mic.recv()
        self.assertLessEqual(mic.queue.qsize(), 2)
        self.assertEqual(mic.seq, 121 * 320)
        self.assertEqual(mic.frames_sent, 121)
        self.det.flags = VOICE
        fresh = b"\x12\x15" * 320
        self.e.frame(fresh)
        for _ in range(3):
            mic.clock = None
            result = await mic.recv()
            if bytes(result.planes[0])[:640] == fresh:
                break
        else:
            self.fail("next speech is still behind connection setup")

    async def test_dont_shorten_missed_voice_or_quiet_short_breaks(self):
        mic = self.live.mic
        mic.paused = False
        self.det.flags = 0
        for frame in [b"\x01\x07" * 320, *[bytes(640)] * 40]:
            self.e.frame(frame)
        first = await mic.recv()
        self.assertEqual(bytes(first.planes[0])[:640], b"\x01\x07" * 320)
        mic.clear()
        for _ in range(9):
            self.e.frame(bytes(640))
        mic.clock = None
        await mic.recv()
        self.assertEqual(mic.queue.qsize(), 8)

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

    async def test_native_emergency_exit_drops_queued_audio_immediately(self):
        self.live.mic.paused = False
        self.live.mic.push(b"c" * 640)
        self.e.signal("nativeEnd", True)
        self.e.frame(b"b" * 640)
        self.assertTrue(self.live.mic.paused)
        self.assertTrue(self.live.mic.queue.empty())
        await self.e.tick()
        self.assertIsNone(self.e.live)
        self.assertEqual(self.e.state, "standby")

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

    def hub(self):
        hub = Hub("/unused", emit=lambda *a: self.notes.append(a))
        hub.tasks = self.t
        hub.engine = SimpleNamespace(
            live=SimpleNamespace(active=True, channel_tasks=self.link), native=True, ended=False
        )
        return hub

    async def test_screen_result_reaches_only_the_original_voice_proposal(self):
        hub = self.hub()
        await self.hear("新建任务，写一份周末计划")
        action = {"cmd": "confirm", "key": self.t.pending.key}
        self.receipt.reset_mock()
        await hub.screen(action)
        await hub.screen(action)
        self.receipt.assert_awaited_once()
        said = self.receipt.await_args.args[0]
        self.assertIn("已创建", said)
        self.assertNotIn("周末计划", said)
        self.assertNotIn(action["key"], said)
        self.assertFalse(self.link.prompt)
        self.assertEqual([n for n, _ in self.t.client.actions].count("turn/start"), 1)

    async def test_screen_only_task_never_reaches_gpt_live(self):
        hub = self.hub()
        self.t.propose("new", "来自面板的私密草稿", scope="screen")
        await hub.screen({"cmd": "confirm", "key": self.t.pending.key})
        self.receipt.assert_not_awaited()

    async def test_an_unfinished_draft_can_only_supply_a_constant_context_hint(self):
        messages = []
        v = NativeVoice(SimpleNamespace(handler=None), Mock(), Mock(), self.t)
        v.active = True
        v.channel = SimpleNamespace(readyState="open", send=messages.append)
        try:
            v.channel_tasks.input(True, False)
            turn = {"id": "u", "role": "user", "transcript": " 新"}
            v.transport_event({"type": "turn.created", "turn": turn})
            for piece in ("建", "任务", "保密内容", "确认创建"):
                v.transport_event({"type": "turn.delta", "turn_id": "u", "delta": piece})
            self.assertEqual(len(messages), 1)
            hint = json.loads(messages[0])
            self.assertEqual(hint["type"], "session.context.append")
            self.assertEqual(hint["channel"], "commentary")
            self.assertNotIn("保密内容", str(hint))
            self.assertNotIn("确认创建", str(hint))
            self.assertFalse(self.t.pending)
            self.assertFalse(self.t.client.actions)
            self.assertTrue(v.channel_tasks.queue.empty())
        finally:
            await v.close()

    async def test_no_partial_hint_for_assistant_stale_or_disabled_turns(self):
        for controls in (True, False):
            messages = []
            v = NativeVoice(SimpleNamespace(handler=None), Mock(), Mock(), self.t, controls)
            v.active = True
            v.channel = SimpleNamespace(readyState="open", send=messages.append)
            try:
                v.channel_tasks.input(True, False)
                for uid, role, start in (
                    ("a", "assistant", "新建任务"),
                    ("u", "user", "怎么"),
                ):
                    turn = {"id": uid, "role": role, "transcript": start}
                    v.transport_event({"type": "turn.created", "turn": turn})
                    v.transport_event({"type": "turn.delta", "turn_id": uid, "delta": "新建任务"})
                v.transport_event({"type": "turn.delta", "turn_id": "old", "delta": "新建任务"})
                if not controls:
                    turn = {"id": "u2", "role": "user", "transcript": "新建任务"}
                    v.transport_event({"type": "turn.created", "turn": turn})
                self.assertFalse(messages)
                self.assertFalse(self.t.client.actions)
            finally:
                await v.close()

    async def test_task_query_waits_for_a_fresh_result_while_number_recall_stays_ordinary(self):
        messages = []
        v = NativeVoice(SimpleNamespace(handler=None), Mock(), Mock(), self.t)
        v.active = True
        v.channel = SimpleNamespace(readyState="open", send=messages.append)
        v.channel_tasks.publish = self.receipt
        try:
            for n, end in enumerate(("数字是多少", "任务完成了吗")):
                key = str(n)
                v.channel_tasks.input(False, False)
                v.channel_tasks.input(True, False)
                turn = {"id": key, "role": "user", "transcript": "刚才那个"}
                v.transport_event({"type": "turn.created", "turn": turn})
                v.transport_event({"type": "turn.delta", "turn_id": key, "delta": end})
                self.assertEqual(len(messages), n)
                if n:
                    v.transport_event({"type": "delegation.created"})
                    await v.channel_tasks.nudge
                    self.assertNotIn("直接回答", self.receipt.await_args.args[0])
                    self.assertIn("核对", self.receipt.await_args.args[0])
            self.assertFalse(self.t.client.actions)
            self.t.fetch.assert_not_awaited()
        finally:
            await v.close()

    async def test_late_screen_receipt_not_replayed_after_wake(self):
        hub = self.hub()
        await self.hear("新建任务，生成周末活动清单")
        self.receipt.reset_mock()
        other = Mock()

        async def switch():
            hub.engine.live = other

        self.t.client.check.side_effect = switch
        await hub.screen({"cmd": "confirm", "key": self.t.pending.key})
        self.receipt.assert_not_awaited()
        self.assertFalse(other.mock_calls)

    async def test_cancel_mirrors_to_voice_without_sending_draft_or_performing_work(self):
        hub = self.hub()
        await self.hear("新建任务，生成活动安排")
        self.receipt.reset_mock()
        await hub.screen({"cmd": "cancel", "key": self.t.pending.key})
        self.receipt.assert_awaited_once()
        self.assertIn("取消", self.receipt.await_args.args[0])
        self.assertFalse(self.t.client.actions)

    async def test_a_stale_panel_cannot_cancel_a_fresh_draft(self):
        self.t.propose("new", "第一份")
        old = self.t.pending.key
        self.t.propose("new", "第二份")
        msg = await self.t.handle(Intent("cancel"), "screen", expected_key=old)
        self.assertIn("变化", msg)
        self.assertEqual(self.t.pending.text, "第二份")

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

    async def test_delegation_cannot_act_or_block_an_ordinary_question(self):
        # GPT-Live may request a handoff for a general knowledge question.
        # Neither the handoff nor partial transcripts authorize a task.
        self.link.input(True, False)
        message = {"type": "delegation.created", "item": {"text": "确认创建"}}
        turn = {"role": "user", "id": "general"}
        self.link.packet({"type": "turn.created", "turn": turn})
        self.link.packet(message)
        await self.link.nudge
        self.link.packet(message)
        await self.link.nudge
        self.receipt.assert_awaited_once()
        self.assertIn("直接回答", self.receipt.await_args.args[0])
        self.assertNotIn("确认创建", self.receipt.await_args.args[0])
        self.link.packet({"type": "turn.done", "turn": {**turn, "transcript": "讲讲篮球规则"}})
        await self.link.worker
        self.assertFalse(self.t.client.actions)
        self.assertIsNone(self.t.pending)
        self.receipt.assert_awaited_once()

    async def test_delegation_after_a_new_turn_does_not_interrupt_it(self):
        self.link.input(True, False)
        turn = {"role": "user", "id": "old"}
        self.link.packet({"type": "turn.created", "turn": turn})
        self.link.packet({"type": "delegation.created"})
        self.link.packet({"type": "turn.created", "turn": {**turn, "id": "latest"}})
        await asyncio.gather(self.link.nudge, return_exceptions=True)
        self.receipt.assert_not_awaited()

    async def test_no_acoustic_source_no_command(self):
        await self.hear("新建任务，写三条建议", origin=False)
        self.assertIsNone(self.t.pending)
        self.receipt.assert_not_awaited()

    async def test_exact_session_exit_fallback_even_with_tasks_off(self):
        self.link.enabled = False
        await self.hear("结束对话", origin=False)
        await self.hear("结束对话", role="assistant")
        await self.hear("你说结束对话是什么意思")
        await self.hear("暂停一下，继续听")
        self.assertNotIn(("nativeEnd", True), self.notes)
        await self.hear("结 束 对 话。")
        self.assertEqual(self.notes.count(("nativeEnd", True)), 1)
        self.receipt.assert_not_awaited()
        self.assertFalse(self.t.client.actions)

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

    async def test_mandarin_homophones_only_help_prepare_an_explicit_draft(self):
        for text in (
            "不要心减一个任务，整理清单",
            "我在想心减一个任务",
            "怎么心减一个任务",
            "新建一个任务的进度怎么样了",
            "新建任务是什么意思",
            "心减一个任务的进度怎么样了",
        ):
            await self.hear(text)
            self.assertIsNone(self.t.pending, text)
        await self.hear("请心减一个任务:整理拍摄清单")
        self.assertIsNotNone(self.t.pending)
        self.assertEqual(self.t.pending.text, "整理拍摄清单")
        self.playback()
        await self.hear("却认创建")
        self.assertFalse(self.t.client.actions)
        self.assertIsNotNone(self.t.pending)
        await self.hear("取消")
        self.assertIsNone(self.t.pending)
        await self.hear("请心减一个任务写七十条海边摄影建议,每条写三句")
        self.assertEqual(self.t.pending.text, "写七十条海边摄影建议,每条写三句")
        self.assertFalse(self.t.client.actions)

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
