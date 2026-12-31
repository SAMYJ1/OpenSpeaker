import asyncio
import json
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import activity
import narration
from task_intent import Intent, intent
from tasks import Task, Tasks


class ChineseCommands(unittest.TestCase):
    def test_queries(self):
        for phrase in (
            "小白小白，现在有哪些任务在跑？",
            "列出任务",
            "你好小白，正在执行哪些任务",
            "我有什么任务在跑",
            "查询任务列表",
        ):
            self.assertEqual(intent(phrase).op, "list", phrase)
        self.assertEqual(intent("有哪些任务在跑，进度怎么样了").op, "summary")
        for phrase, n in [
            ("第一项现在进度如何", 1),
            ("第十二个呢", 12),
            ("第 2 个任务怎么样了", 2),
            ("刚才那个任务的进展", 0),
        ]:
            self.assertEqual(intent(phrase), Intent("status", number=n))

    def test_actions(self):
        self.assertEqual(intent("帮我新建一个任务，写三条建议"), Intent("new", "写三条建议"))
        self.assertEqual(
            intent("给第一个任务追加一条要求，只用中文。"),
            Intent("append", "只用中文", 1),
        )
        self.assertEqual(intent("新建一个任务"), Intent("new"))
        self.assertEqual(intent("确认创建").op, "confirm_new")
        self.assertEqual(intent("确认追加").op, "confirm_append")
        self.assertIsNone(intent("取消"))
        self.assertEqual(intent("取消", True).op, "cancel")

    def test_non_commands(self):
        for text in (
            "小白小白，月亮为什么会发光",
            "怎么创建一个任务",
            "不要新建任务",
            "记住数字二十七",
            "确认创建是什么意思",
            "不要给第一个任务追加要求",
            "什么是任务管理",
        ):
            self.assertIsNone(intent(text), text)


class LocalActivity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tid = str(uuid.uuid4())
        self.file = self.root / f"rollout-local-{self.tid}.jsonl"
        self.scope = patch.object(activity, "ROOT", self.root)
        self.scope.start()
        self.addCleanup(self.scope.stop)

    def put(self, kind, **kw):
        with self.file.open("a", encoding="utf8") as f:
            f.write(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": dict(type=kind, turn_id="turn1", **kw),
                    }
                )
                + "\n"
            )

    def inspect(self, open_file=True):
        return activity.observed(str(self.file), self.tid, open_file)

    def test_does_not_infer_by_time(self):
        self.put("task_started", started_at=1)
        self.assertEqual(self.inspect(False).state, "unknown")
        self.assertEqual(self.inspect().state, "active")
        self.put("turn_aborted")
        self.assertEqual(self.inspect().state, "interrupted")

    def test_outcome_and_progress(self):
        self.put("task_started")
        self.put(
            "item_completed",
            item={
                "type": "AgentMessage",
                "phase": "commentary",
                "content": [{"type": "text", "text": "正在校验"}],
            },
        )
        self.put(
            "item_completed",
            item={"type": "Reasoning", "content": [{"text": "not for display"}]},
        )
        self.put(
            "item_completed",
            item={"type": "CommandExecution", "content": "not for display"},
        )
        self.assertEqual(self.inspect().note, "正在校验")
        self.put("task_complete", last_agent_message="校验完成")
        self.assertEqual(self.inspect().note, "校验完成")
        self.assertEqual(self.inspect().state, "completed")

    def test_file_guards(self):
        self.put("task_started")
        self.assertEqual(
            activity.observed(str(self.file), str(uuid.uuid4()), True).state, "unknown"
        )
        with patch.object(activity, "ROOT", self.root / "different"):
            self.assertEqual(self.inspect().state, "unknown")
        self.file.rename(self.root / "private")
        self.file.symlink_to(self.root / "private")
        self.assertEqual(self.inspect().state, "unknown")

    def test_privacy(self):
        s = narration.safe("测试 https://example.invalid/private 密码:12345678 0123456789123")
        self.assertNotIn("private", s)
        self.assertNotIn("123456", s)


class FakeClient:
    proc = None

    def __init__(self):
        self.actions = []
        self.check = AsyncMock()

    async def rpc(self, op, **kw):
        self.actions.append((op, kw))
        if op == "thread/start":
            return {
                "modelProvider": "openai",
                "sandbox": {"type": "readOnly", "networkAccess": False},
                "thread": {"id": "new"},
            }
        if op == "turn/start":
            return {"turn": {"id": "first", "status": "inProgress"}}
        if op == "thread/name/set":
            return {}
        if op == "turn/steer":
            return {"turnId": kw["expectedTurnId"]}
        if op == "thread/queue/add":
            return {
                "queuedSubmission": {
                    "id": "q",
                    "clientUserMessageId": kw["clientUserMessageId"],
                }
            }
        raise AssertionError(op)


class GuardedTasks(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = FakeClient()
        self.events = []
        self.m = Tasks(Path("/unused"), lambda *args: self.events.append(args), self.client)
        self.m.ready = True
        self.first = Task("a", "写作", "active", "turn-a", managed=True)
        self.second = Task("b", "阅读", "active", "turn-b")
        self.rows = [self.first, self.second]

        async def fetch(tid):
            return next((x for x in self.rows if x.id == tid), None)

        self.m.refresh = AsyncMock(return_value=self.rows)
        self.m.fetch = fetch

    async def test_pinned_number_after_reorder(self):
        await self.m.spoken("现在有哪些任务在跑")
        self.rows.reverse()
        await self.m.spoken("给第一个任务追加要求，输出三条")
        self.assertEqual(self.m.pending.target.id, "a")
        self.assertFalse(self.client.actions)
        await self.m.spoken("确认追加")
        self.assertEqual(self.client.actions[0][1]["expectedTurnId"], "turn-a")
        self.assertEqual(self.client.actions[0][1]["threadId"], "a")

    async def test_stale_turn_and_completed(self):
        for attr, value in [("turn", "changed"), ("state", "completed")]:
            self.first.turn = "turn-a"
            self.first.state = "active"
            await self.m.describe()
            await self.m.spoken("给第一个任务追加要求，记得检查")
            setattr(self.first, attr, value)
            reply = await self.m.spoken("确认追加")
            self.assertIn("未发送", reply)
            self.assertFalse(self.client.actions)

    async def test_only_explicit_confirmation(self):
        await self.m.spoken("新建任务，写三条建议")
        for phrase in ("好", "确认", "确认追加"):
            await self.m.spoken(phrase)
            self.assertFalse(self.client.actions)
        await self.m.spoken("确认创建")
        self.assertEqual(self.m.last_focus, ("new", "first"))
        await self.m.spoken("确认创建")
        self.assertEqual(len([m for m, k in self.client.actions if m == "turn/start"]), 1)

    async def test_ambiguous_target(self):
        await self.m.describe()
        reply = await self.m.spoken("给刚才的任务追加要求，列个表格")
        self.assertIn("编号", reply)
        self.assertIsNone(self.m.pending)
        self.m.forget()
        await self.m.spoken("给第一个任务追加要求，列个表格")
        self.assertIsNone(self.m.pending)

    async def test_cancel_and_expiry(self):
        await self.m.spoken("新建任务，写三条建议")
        await self.m.spoken("取消")
        await self.m.spoken("确认创建")
        await self.m.spoken("新建任务，写一篇短文")
        self.m.pending.deadline = time.monotonic() - 1
        await self.m.spoken("确认创建")
        self.assertFalse(self.client.actions)

    async def test_follow_up_draft(self):
        await self.m.spoken("新建一个任务")
        self.assertTrue(self.m.draft)
        await self.m.spoken("写一篇短文")
        self.assertEqual(self.m.pending.text, "写一篇短文")
        self.m.forget_voice()
        self.assertIsNone(self.m.pending)

    async def test_other_session_needs_screen_and_correct_nonce(self):
        await self.m.describe()
        await self.m.spoken("给第二个任务追加要求，列个表格")
        key = self.m.pending.key
        await self.m.spoken("确认追加")
        await self.m.handle(Intent("confirm", "wrong"), "screen")
        self.assertFalse(self.client.actions)
        msg = await self.m.handle(Intent("confirm", key), "screen")
        self.assertIn("队列", msg)
        self.assertEqual(self.client.actions[0][0], "thread/queue/add")

    async def test_no_fallback_after_timeout(self):
        await self.m.describe()
        await self.m.spoken("给第一个任务追加要求，附上来源")
        self.client.rpc = AsyncMock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError):
            await self.m.spoken("确认追加")
        self.assertIsNone(self.m.pending)
        await self.m.spoken("确认追加")
        self.assertEqual(self.client.rpc.call_count, 1)

    async def test_secret_blocked(self):
        await self.m.spoken("新建任务，密码:不要说")
        self.assertIsNone(self.m.pending)

    async def test_duplicate_confirms(self):
        await self.m.spoken("新建任务，写读书清单")
        await asyncio.gather(self.m.spoken("确认创建"), self.m.spoken("确认创建"))
        self.assertEqual(len([m for m, k in self.client.actions if m == "turn/start"]), 1)

    async def test_old_ui_does_not_retarget(self):
        self.m.propose("new", "最初的请求", scope="screen")
        key = self.m.pending.key
        self.m.propose("new", "第二个请求", scope="screen")
        await self.m.handle(Intent("confirm", key), "screen")
        self.assertFalse(self.client.actions)
        self.assertEqual(self.m.pending.text, "第二个请求")


if __name__ == "__main__":
    unittest.main()
