import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from activity import observed
from narration import brief, narration, voice_safe
from references import References, scope_for
from router import RoutedVoice
from task_intent import intent
from tasks import Task, Tasks
from test_tasks import FakeClient


class CleanProgress(unittest.TestCase):
    def test_no_host_decorations(self):
        markers = [
            '::browser-complete{title="Checked progress"}',
            "browser complete",
            'visualize{"path":"x"}',
            "<oai-mem-citation>private note</oai-mem-citation>",
            '{"type":"response_item","value":"raw"}',
            "~~~sh\ngit diff\n~~~",
            "mcp__computer.run()",
            "python3 test.py",
            "<tool_call>internal</tool_call>",
        ]
        for m in markers:
            self.assertEqual(narration(m), "", m)
            self.assertNotIn("browser", voice_safe(m).lower())

    def test_mixed_text(self):
        text = '第一步已经完成。\n::browser-complete{title="noise"}\n~~~python\nprint(40)\n~~~\n现在检查下一步。'
        self.assertEqual(narration(text), "第一步已经完成。现在检查下一步")
        self.assertNotIn("print", brief(text, 60))
        self.assertNotIn("status", narration("核对`git status`结果。"))
        self.assertNotIn("private", narration("结果保存在 /private/scratch/file.py 当中。"))

    def test_skip_latest_marker(self):
        with tempfile.TemporaryDirectory() as d:
            tid = "01234567-0000-4000-8000-000000000000"
            f = Path(d) / ("rollout-sample-" + tid + ".jsonl")
            with f.open("w") as h:
                h.write(
                    json.dumps(
                        {
                            "type": "event_msg",
                            "payload": {"type": "task_started", "turn_id": "aa"},
                        }
                    )
                    + "\n"
                )
                for t in ("正在检查音频连接。", '::browser-complete{title="Done"}'):
                    ev = {
                        "type": "item_completed",
                        "turn_id": "aa",
                        "item": {
                            "type": "AgentMessage",
                            "phase": "commentary",
                            "content": [{"type": "text", "text": t}],
                        },
                    }
                    h.write(json.dumps({"type": "event_msg", "payload": ev}) + "\n")
            with patch("activity.ROOT", Path(d)):
                self.assertEqual(observed(f, tid, True).note, "正在检查音频连接")


class CrossWake(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.p = Path(temp.name)
        self.rows = [
            Task("alpha", "第一个测试", "active", "t1", managed=True),
            Task("beta", "第二个测试", "active", "t2"),
        ]
        self.scope = scope_for({"account": {"type": "chatgpt", "email": "local@example.invalid"}})
        self.a = await self.create()

    async def create(self):
        c = FakeClient()
        c.plan = "pro"
        c.account_scope = self.scope
        c.open = AsyncMock()
        obj = Tasks(self.p / "scratch", lambda *_: None, c, self.p / "state")
        await obj.ensure()

        async def fetch(tid):
            return next((q for q in self.rows if q.id == tid), None)

        obj.fetch = fetch
        obj.refresh = AsyncMock(return_value=self.rows)
        return obj

    async def test_user_repro(self):
        await self.a.spoken("小白小白，现在有几个任务在跑")
        self.a.forget_voice()
        self.rows.reverse()
        with patch("tasks.time.monotonic", return_value=time.monotonic() + 901):
            self.assertIn("第一个测试", await self.a.spoken("第一个会话任务进度怎么样"))
        b = await self.create()
        self.assertIn("第一个测试", await b.spoken("第一个任务进度怎么样了"))
        self.assertIn("第一个测试", await b.spoken("刚才那个进度怎么样"))
        self.assertEqual(b.ordered[0][0], "alpha")
        # Only explicitly listing again should renumber the tasks.
        await b.spoken("现在有哪些任务在跑")
        self.assertIn("第二个测试", await b.spoken("第一个呢"))

    async def test_later_turn_read_but_write_requires_review(self):
        await self.a.spoken("有哪些任务在跑")
        self.rows[0].turn = "t3"
        reply = await self.a.spoken("给第一个任务追加要求，保持简洁")
        self.assertIn("换了一轮", reply)
        self.assertFalse(self.a.pending)
        self.rows[0].state = "completed"
        self.assertIn("已完成", await self.a.spoken("第一个任务进度"))
        self.assertIn("不能追加", await self.a.spoken("给第一个任务追加要求，注意安全"))
        self.assertFalse(self.a.client.actions)

    async def test_no_skip_to_another_task(self):
        await self.a.describe()
        self.rows.pop(0)
        self.assertIn("不可见", await self.a.spoken("第一个任务进度"))
        self.assertEqual(self.a.ordered[0][0], "alpha")

    async def test_index_holds_ids_only(self):
        await self.a.describe()
        await self.a.spoken("给第一个任务追加要求，不保存这句话")
        self.a.forget_voice()
        data = self.a.refs.path.read_text()
        self.assertEqual(self.a.refs.path.stat().st_mode & 0o077, 0)
        self.assertNotIn("测试", data)
        self.assertNotIn("example", data)
        self.assertNotIn("保存", data)
        self.assertIsNone((await self.create()).pending)
        self.assertEqual(References(self.p / "state", "a" * 64).load(), ([], None))
        await self.a.spoken("清除任务编号")
        self.assertFalse(self.a.refs.path.exists())

    async def test_bad_file_is_not_accepted(self):
        await self.a.describe()
        self.a.refs.path.write_text('{"order":[["a","b"],["a","c"]],"version":1}')
        self.assertEqual(self.a.refs.load(), ([], None))


class Interrupt(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_narration_not_task(self):
        started = asyncio.Event()

        async def block(text):
            started.set()
            await asyncio.sleep(10)

        tasks = Tasks("/unused", lambda *_: None, FakeClient())
        tasks.propose("new", "测试内容")
        r = RoutedVoice(None, lambda *_: None, lambda *_: None, tasks, None, speaker=block)
        await r.connect()
        r.dispatch = asyncio.create_task(r._speak("音箱正在回答，请稍后。"))
        await started.wait()
        r.interrupt()
        await asyncio.gather(r.dispatch, return_exceptions=True)
        self.assertTrue(r.dispatch.cancelled())
        self.assertFalse(r.local_speaking)
        self.assertTrue(tasks.pending)
        self.assertFalse(tasks.client.actions)
        await r.close()

    async def test_interrupt_command_cleanup(self):
        action = intent("停一下，第二个任务进度怎么样？")
        self.assertEqual((action.op, action.number), ("status", 2))


class QueryRepair(unittest.IsolatedAsyncioTestCase):
    async def test_local_short_phrases(self):
        from task_intent import task_followup

        for phrase in (
            "那第一个近战怎么样",
            "请问第一个进展怎么样",
            "第一项的情况呢",
            "第二个呢",
        ):
            self.assertEqual(task_followup(phrase, True).op, "status")
        self.assertIsNone(task_followup("第一个呢", False))
        self.assertIsNone(task_followup("请给第一个追加要求", True))

    async def test_final_input_only_and_read_only(self):
        t = Tasks("/unused", lambda *_: None, FakeClient())
        t.ready = True
        t.ordered = [("abc", "def")]
        t.fetch = AsyncMock(return_value=Task("abc", "原始任务", "active", "def", "核对中"))
        heard = []

        async def synth(_):
            return bytes(9600)

        r = RoutedVoice(
            None,
            lambda k, v: heard.append((k, v)),
            lambda *_: None,
            t,
            None,
            speaker=synth,
        )
        r.remote = AsyncMock()
        r.allow_query_correction = True
        for message in (
            "新建任务，输出一份计划",
            "给第一个追加要求，下午提交",
            "确认追加",
            "取消",
            "忘记任务编号",
        ):
            r.forwarding("heard", message)
            self.assertIsNone(r.dispatch)
        r.forwarding("assistant", "第一个进展怎么样")
        self.assertIsNone(r.dispatch)
        r.forwarding("heard", "第一个进展怎么样")
        r.forwarding("user", "第一个进展怎么样")
        await r.dispatch
        t.fetch.assert_awaited_once_with("abc")
        self.assertIn(("task_takeover", ""), heard)
        self.assertTrue(any("原始任务" in v for k, v in heard if k == "assistant"))
        self.assertFalse(t.client.actions)
        await r.close()

    async def test_unqualified_progress_preserves_numbers(self):
        t = Tasks("/unused", lambda *_: None, FakeClient())
        t.ready = True
        a, b = (
            Task("first", "第一项", "completed", "a"),
            Task("second", "第二项", "active", "b"),
        )
        t.ordered = [(a.id, a.turn), (b.id, b.turn)]
        t.fetch = AsyncMock(side_effect=[a, b])
        info = await t.spoken("那进展怎么样")
        self.assertIn("第1个，已完成", info)
        self.assertIn("第2个，正在执行", info)
        self.assertEqual(t.ordered[0][0], a.id)


if __name__ == "__main__":
    unittest.main()
