import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from overlap import Overheard
from router import RoutedVoice
from session import LIVE_MODEL, BridgeError, Live, VoiceTrack
from task_intent import intent, task_followup
from tasks import Task, Tasks
from test_tasks import FakeClient
from text_chat import TextChat


class TestSpeech(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.evt = []
        self.task = Tasks("/unused", lambda *_: None, FakeClient())
        self.task.ready = True
        self.task.ordered = [("aa", "turn")]
        self.task.fetch = AsyncMock(
            return_value=Task("aa", "阅读计划", "active", "turn", "已经核对两章")
        )
        self.rec = Mock()
        self.instance = Mock()
        self.instance.connect = AsyncMock()
        self.instance.mic = VoiceTrack()
        self.instance.narrate = AsyncMock()
        self.instance.close = AsyncMock()
        self.factory = Mock(return_value=self.instance)

    def router(self, local=None, controls=True):
        return RoutedVoice(
            None,
            lambda k, v: self.evt.append((k, v)),
            lambda *_: None,
            self.task,
            self.rec,
            local,
            self.factory,
            controls=controls,
        )

    async def test_one_link_for_chat_tasks_and_chat(self):
        r = self.router()
        await r.connect()
        for q in ("记住二十七", "第一个进展怎么样", "刚才那个数字是多少"):
            self.rec.decode.return_value = q
            await r._answer(bytes(640))
            r.return_audio(b"\x00\x10" * 960)
        self.task.fetch.assert_awaited_once_with("aa")
        self.factory.assert_called_once()
        self.instance.connect.assert_awaited_once()
        self.instance.close.assert_not_awaited()
        self.instance.narrate.assert_awaited_once()
        self.assertIn("阅读计划", self.instance.narrate.await_args.args[0])
        self.assertEqual(self.instance.mic.queue.qsize(), 2)
        self.assertEqual(
            [v for k, v in self.evt if k == "speaker"],
            ["问答 · GPT-Live", "任务 · GPT-Live", "问答 · GPT-Live"],
        )
        await r.close()
        self.instance.close.assert_awaited_once()

    async def test_number_or_spoken_title_with_a_natural_lead_in(self):
        self.task.ordered.append(("bb", "turn2"))
        self.task.snapshot = [
            Task("aa", "天文笔记", "active", "turn"),
            Task("bb", "旅行清单", "active", "turn2"),
        ]
        self.task.fetch.side_effect = lambda tid: next(t for t in self.task.snapshot if t.id == tid)
        r = self.router()
        await r.connect()
        r.task_audio = True
        for phrase, target in (
            ("把前面这段放到一边，我只想听第二项的结果", "bb"),
            ("等你这段讲完了再帮我看看第一项的情况", "aa"),
            ("我更关心第二个", "bb"),
            ("先让我说完，天文笔记到哪一步了", "aa"),
        ):
            r.submit_overlap(Overheard("now", phrase))
            await r.dispatch
            self.assertEqual(self.task.last_focus[0], target)
            self.assertEqual(self.task.fetch.await_args.args[0], target)
        self.assertFalse(self.task.client.actions)
        self.assertTrue(self.instance.mic.queue.empty())
        await r.close()

    async def test_mixed_task_names_and_numbers_clarify(self):
        self.task.ordered.append(("bb", "turn2"))
        self.task.snapshot = [
            Task("aa", "天文笔记", "active", "turn"),
            Task("bb", "旅行清单", "active", "turn2"),
        ]
        r = self.router()
        r.task_audio = True
        for phrase in ("第一个，不对，第二个任务怎么样了", "第二个天文笔记任务的进展"):
            await r._answer(b"", phrase)
            self.assertIn("不止一个", self.instance.narrate.await_args.args[0])
        self.task.fetch.assert_not_awaited()
        self.assertFalse(self.task.client.actions)
        await r.close()

    async def test_task_discussion_does_not_capture_a_new_subject(self):
        r = self.router()
        r.task_audio = True
        self.rec.decode.return_value = "第一个苹果怎么样"
        await r._answer(bytes(640))
        self.task.fetch.assert_not_awaited()
        self.assertEqual(self.instance.mic.queue.qsize(), 1)
        await r.close()

    async def test_interrupted_question_sent_once_as_text(self):
        r = self.router()
        self.instance.ask_overlap = AsyncMock()
        await r.connect()
        r.submit_overlap(Overheard("now", "我先插句嘴，七加八是多少"))
        await r.dispatch
        self.instance.ask_overlap.assert_awaited_once_with("我先插句嘴，七加八是多少")
        self.assertTrue(self.instance.mic.queue.empty())
        self.instance.narrate.assert_not_awaited()
        self.assertFalse(self.task.client.actions)
        await r.close()

    async def test_voice_choice_for_local_queries(self):
        voice = AsyncMock(return_value=bytes(9600))
        r = self.router(voice)
        r.chat.ask = AsyncMock(return_value="二十七")
        for q in ("第一个任务进度", "刚才那个数字是多少"):
            self.rec.decode.return_value = q
            await r._answer(bytes(640))
        r.chat.ask.assert_awaited_once_with("刚才那个数字是多少")
        self.assertEqual(voice.await_count, 2)
        self.assertIn("阅读计划", voice.await_args_list[0].args[0])
        self.factory.assert_not_called()
        self.assertTrue(all("MeloTTS" in v for k, v in self.evt if k == "speaker"))
        await r.close()

    async def test_local_mode_without_task_controls(self):
        voice = AsyncMock(return_value=bytes(9600))
        r = self.router(voice, controls=False)
        r.chat.ask = AsyncMock(return_value="只能问答")
        self.rec.decode.return_value = "第一个任务进度"
        await r._answer(bytes(640))
        self.task.fetch.assert_not_awaited()
        self.factory.assert_not_called()
        self.assertFalse(self.task.client.actions)
        await r.close()

    async def test_no_fallback_when_live_is_unavailable(self):
        r = self.router()
        self.rec.decode.return_value = "第一个任务进度"
        self.instance.narrate.side_effect = BridgeError("不可用")
        await r._answer(bytes(640))
        self.assertEqual(self.evt[-1], ("failed", "不可用"))
        self.assertTrue(any("阅读计划" in text for k, text in self.evt if k == "assistant"))
        self.instance.narrate.assert_awaited_once()
        self.assertIsNone(r.speaker)
        self.assertFalse(self.task.client.actions)
        await r.close()

    async def test_recovered_read_uses_same_call(self):
        r = self.router()
        self.rec.decode.return_value = "先问一句"
        await r._answer(bytes(640))
        r.forwarding("heard", "第一项情况怎么样")
        await r.dispatch
        self.instance.interrupt.assert_called_once()
        self.instance.narrate.assert_awaited_once()
        self.factory.assert_called_once()
        self.task.fetch.assert_awaited_once_with("aa")
        self.assertFalse(self.task.client.actions)
        await r.close()

    async def test_voice_cannot_approve_while_interrupting(self):
        r = self.router()
        self.task.propose("new", "写一份计划")
        r.interrupt()
        self.rec.decode.return_value = "确认创建"
        await r._answer(bytes(640))
        self.assertTrue(self.task.pending)
        self.assertFalse(self.task.client.actions)
        await r.close()
        self.assertIsNone(self.task.pending)

    async def test_interrupted_tail_stays_muted(self):
        client = SimpleNamespace(request=AsyncMock())
        audio = Mock()
        v = Live(client, Mock(), audio)
        v.active = True
        v.tid = "sample"
        try:
            v.interrupt()
            await v.narrate("天文笔记已经完成")
            self.assertIsNotNone(v.suppressed_at)
            v.readback_event({"type": "turn.created", "turn": {"role": "assistant"}})
            self.assertIsNotNone(v.suppressed_at)
            v.resume_after = 0
            v.readback_event({"type": "turn.delta", "delta": "旅行"})
            self.assertIsNotNone(v.suppressed_at)
            v.readback_event({"type": "turn.delta", "delta": "天文"})
            self.assertIsNone(v.suppressed_at)
        finally:
            await v.close()

    async def test_text_chat_keeps_short_numbers(self):
        c = TextChat(SimpleNamespace())
        c.tid = "t"
        c.result = asyncio.get_running_loop().create_future()
        c.event("item/completed", {"threadId": "u", "item": {"type": "agentMessage", "text": "28"}})
        self.assertFalse(c.last)
        c.event("item/completed", {"threadId": "t", "item": {"type": "agentMessage", "text": "27"}})
        c.event("turn/completed", {"threadId": "t", "turn": {"status": "completed"}})
        self.assertEqual(await c.result, "27")

    def test_normal_conversation_after_tasks(self):
        for q in (
            "刚才那个数字是多少",
            "二加三的结果是多少",
            "去上海还要多久",
            "第二个苹果怎么样",
            "第一个办法有什么结果",
            "你说的这两种动物分别在做什么",
        ):
            self.assertIsNone(intent(q), q)
            self.assertIsNone(task_followup(q, True), q)

    def test_no_system_voice_in_application(self):
        src = Path(__file__).resolve().parent.parent / "Sources"
        files = [v.read_text() for v in src.iterdir() if v.is_file()]
        for marker in ("/usr/bin/say", "Tingting", "AVSpeechSynthesizer"):
            self.assertFalse(any(marker in text for text in files))
        self.assertEqual(LIVE_MODEL, "gpt-live-1.1-codex")


if __name__ == "__main__":
    unittest.main()
