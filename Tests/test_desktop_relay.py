"""Isolated desktop submission and receipt tests. Never consult an actual account."""

import asyncio
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

from desktop_relay import DesktopRelay, desktop_request, find_result
from live_tasks import TaskChannel
from session import BridgeError


def turn(key, *, answer="结果为八十八。", state="completed", phase="final_answer"):
    return {
        "status": state,
        "items": [
            {"type": "agentMessage", "text": "核对中", "phase": "commentary"},
            {"type": "userMessage", "clientId": key, "content": []},
            {"type": "agentMessage", "text": answer, "phase": phase},
        ],
    }


class Route(unittest.TestCase):
    def test_only_an_explicit_handoff(self):
        for msg, expected in [
            ("桌面助手，帮我打开计算器", "帮我打开计算器"),
            ("请让桌面助手 用 GitHub 查一下", "用 GitHub 查一下"),
            ("交给桌面助手，查一下刚才的结果", "查一下刚才的结果"),
            ("帮我用 Computer Use 打开计算器", "帮我用 Computer Use 打开计算器"),
            ("请使用 GitHub 插件查这个仓库", "请使用 GitHub 插件查这个仓库"),
            ("别让桌面助手操作", None),
            ("你可以用 Computer Use 吗", None),
            ("桌面助手是什么意思", None),
            ("新建任务，写桌面助手介绍", None),
            ("我说桌面助手的时候你就去做", None),
            ("你挂断", None),
        ]:
            with self.subTest(text=msg):
                self.assertEqual(desktop_request(msg), expected)

    def test_personal_read_requests_are_routed_without_a_special_prefix(self):
        for msg in (
            "核对我的 GitHub 仓库列表。",
            "请帮我查一下我在 Git Hub 上有哪些仓库",
            "我在 GitHub 上有多少个仓库？",
            "我的 GitHub 仓库有哪些",
            "帮我列一下 GitHub 上的项目",
            "查一下我今天的日程",
            "查看我 Gmail 里的未读邮件",
        ):
            with self.subTest(msg=msg):
                self.assertIsNotNone(desktop_request(msg))
        for msg in (
            "GitHub 仓库是什么？",
            "怎么核对我的 GitHub 仓库列表",
            "请不要核对我的 GitHub 仓库列表",
            "查一下 GitHub 仓库是什么意思",
            "删掉我的 GitHub 仓库",
            "查看我的 GitHub 仓库列表，然后删除第一个",
            "给第一个任务追加核对我的 GitHub 仓库列表",
            "我说核对我的 GitHub 仓库列表这句话",
            "新建任务，查一下我今天的日程",
            "今天的天气怎么样？",
            "帮我写一封邮件",
        ):
            with self.subTest(msg=msg):
                self.assertIsNone(desktop_request(msg))

    def test_github_counts_require_complete_attributed_plugin_results(self):
        marker = "fixture"
        repos = [
            {"id": 1, "name": "example-one", "visibility": "public"},
            {"id": 2, "name": "example-two", "visibility": "private"},
        ]
        call = {
            "type": "mcpToolCall",
            "server": "codex_apps",
            "tool": "github.list_repositories_by_affiliation",
            "arguments": {"page_size": 100, "page_offset": 0, "affiliation": "owner"},
            "status": "completed",
            "result": {"structuredContent": {"repositories": repos}},
        }
        row = turn(marker, state="inProgress")
        row["items"].append(call)

        def read():
            return find_result([row], marker, summary_only=True)

        self.assertIsNone(find_result([row], marker))
        result = read()
        self.assertIn("2", result)
        self.assertIn("公开", result)
        self.assertNotIn("example", result)
        changed = dict(call)
        for k, v in (
            ("server", "external"),
            ("status", "failed"),
            ("tool", "github.search_repositories"),
            ("arguments", {**call["arguments"], "page_size": 30}),
            ("arguments", {**call["arguments"], "affiliation": "collaborator"}),
            ("arguments", {**call["arguments"], "page_offset": 1}),
            ("result", {"structuredContent": {"repositories": repos * 50}}),
            ("result", {"structuredContent": {"repositories": [repos[0], repos[0]]}}),
            ("result", {"structuredContent": {"repositories": [{"id": 3}]}}),
            ("error", {"code": 500}),
        ):
            with self.subTest(field=k):
                row["items"][-1] = {**changed, k: v}
                self.assertIsNone(read())
        row["items"][-1] = call
        self.assertIsNone(find_result([row], "another", summary_only=True))

    def test_only_the_matching_completed_answer_is_spoken(self):
        k = str(uuid.uuid4())
        self.assertIsNone(find_result([turn("other")], k))
        self.assertIsNone(find_result([turn(k, phase="commentary")], k))
        self.assertIsNone(find_result([turn(k, state="interrupted")], k))
        self.assertIsNone(find_result([turn(k, state="inProgress")], k))
        mixed = turn(k)
        mixed["items"].insert(2, {"type": "userMessage", "clientId": "unrelated"})
        self.assertIsNone(find_result([mixed], k))
        self.assertIn("八十八", find_result([turn("other"), turn(k)], k))
        self.assertNotIn(
            "browser-complete",
            find_result([turn(k, answer='::browser-complete{title="hidden"}\n已核对。')], k),
        )


class Desktop(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tid = str(uuid.uuid4())
        self.client = SimpleNamespace(
            account_scope="owner", check=AsyncMock(), rpc=AsyncMock(side_effect=self.rpc)
        )
        self.tasks = SimpleNamespace(
            lock=asyncio.Lock(),
            client=self.client,
            ensure=AsyncMock(),
            dirty=asyncio.Event(),
            pending=None,
            draft=None,
        )
        self.meta = {
            "id": self.tid,
            "modelProvider": "openai",
            "ephemeral": False,
            "originator": "Codex Desktop",
            "name": "OpenSpeaker · 桌面助手",
        }
        self.sent = []
        self.events = []
        self.answer = asyncio.Event()
        self.relay = DesktopRelay(
            self.tasks,
            self.tid,
            "owner",
            lambda *e: self.events.append(e),
            interval=0.005,
            timeout=0.2,
        )

    async def asyncTearDown(self):
        await self.relay.close()

    async def rpc(self, method, **kw):
        if method == "thread/list":
            self.assertTrue(kw["currentAccountOnly"])
            self.assertEqual(kw["includedThreadIds"], [self.tid])
            return {"data": [self.meta]}
        self.assertEqual(kw["threadId"], self.tid)
        if method == "thread/queue/add":
            self.sent.append(kw)
            return {
                "queuedSubmission": {
                    "id": "receipt",
                    "clientUserMessageId": kw["clientUserMessageId"],
                }
            }
        if method == "thread/turns/list":
            return {
                "data": [
                    turn(self.sent[-1]["clientUserMessageId"])
                    if self.answer.is_set()
                    else turn("another")
                ]
            }
        raise AssertionError(method)

    async def test_does_not_resume_or_approve_or_duplicate(self):
        result = self.relay.start("打开计算器")
        await asyncio.sleep(0.02)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("打开计算器", self.sent[0]["input"][0]["text"])
        self.assertFalse(result.done())
        self.answer.set()
        self.assertIn("八十八", await result)
        self.assertEqual(len(self.sent), 1)

    async def test_binding_is_pinned_to_one_real_desktop_thread(self):
        for field, value in [
            ("ephemeral", True),
            ("originator", "other"),
            ("id", str(uuid.uuid4())),
            ("modelProvider", "other"),
        ]:
            with self.subTest(field=field):
                before = self.meta[field]
                self.meta[field] = value
                self.assertIn("未发送", await self.relay.start("查一下"))
                self.meta[field] = before
        self.client.account_scope = "other-account"
        self.assertIn("未发送", await self.relay.start("查一下"))
        self.assertFalse(self.sent)

    async def test_warm_channel_stays_pinned_and_never_opens_a_second_client(self):
        warm = SimpleNamespace(
            account_scope="owner",
            check_account=AsyncMock(),
            last_check=1e12,
            rpc=AsyncMock(side_effect=self.rpc),
        )
        self.relay.voice_client = warm
        self.answer.set()
        self.assertIn("八十八", await self.relay.start("核对我的 GitHub 仓库列表"))
        warm.check_account.assert_awaited_once()
        self.tasks.ensure.assert_not_awaited()
        self.assertEqual(
            [v.args[0] for v in warm.rpc.await_args_list][:2], ["thread/list", "thread/queue/add"]
        )
        self.assertTrue(any(v.kwargs.get("itemsView") == "full" for v in warm.rpc.await_args_list))
        warm.account_scope = "another"
        self.assertIn("未发送", await self.relay.start("请核对我的 GitHub 仓库列表"))
        self.assertEqual(len(self.sent), 1)

    async def test_warm_transport_cannot_choose_other_threads_or_start_turns(self):
        from desktop_relay import BoundVoiceClient

        c = BoundVoiceClient("/unused", self.tid)
        c.request = AsyncMock(return_value={})
        for method, params in (
            ("thread/list", {"includedThreadIds": [self.tid]}),
            ("thread/queue/add", {"threadId": str(uuid.uuid4())}),
            ("turn/start", {"threadId": self.tid}),
            ("thread/turns/list", {"threadId": "other"}),
        ):
            with self.assertRaises(BridgeError):
                await c.rpc(method, **params)
        c.request.assert_not_awaited()

    async def test_late_result_can_be_queried_after_the_original_observer_timed_out(self):
        self.relay.timeout = 0.015
        await self.relay.start("核对我的 GitHub 仓库列表")
        self.answer.set()
        self.assertIn("八十八", await self.relay.start("刚才查的结果呢"))
        self.assertEqual(len(self.sent), 1)
        self.relay.clear()
        self.assertFalse(self.relay.recent)
        self.assertNotIn("八十八", self.relay.last)

    async def test_no_full_history_of_an_unrelated_turn_while_request_is_queued(self):
        self.relay.timeout = 0.018
        await self.relay.start("核对我的 GitHub 仓库列表")
        self.assertFalse(
            any(c.kwargs.get("itemsView") == "full" for c in self.client.rpc.await_args_list)
        )

    async def test_unknown_queue_outcome_never_retries(self):
        async def refuse(op, **kw):
            if op == "thread/queue/add":
                self.sent.append(kw)
                raise BridgeError("opaque")
            return await self.rpc(op, **kw)

        self.client.rpc.side_effect = refuse
        reply = await self.relay.start("测试一下")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("未重发", reply)
        self.assertNotIn("opaque", reply)

    async def test_voice_disconnect_does_not_cancel_work_or_replay_private_answer(self):
        signals = []
        send = AsyncMock()
        lane = TaskChannel(self.tasks, lambda *e: signals.append(e), send, enabled=False)
        lane.desktop = self.relay
        lane.input(True, False)
        t = {"id": "turn-a", "role": "user", "transcript": "桌面助手，打开计算器"}
        for k in ("turn.created", "turn.done", "turn.done"):
            lane.packet({"type": k, "turn": t})
        await asyncio.sleep(0.02)
        self.assertEqual(len(self.sent), 1)
        await asyncio.wait_for(lane.close(), 0.1)
        self.answer.set()
        await asyncio.sleep(0.03)
        self.assertNotIn("八十八", str(send.call_args_list))
        self.assertIn("八十八", str(self.events))

    async def test_completed_reply_reaches_only_the_open_voice_once(self):
        send = AsyncMock()
        lane = TaskChannel(self.tasks, lambda *_: None, send, enabled=False)
        lane.desktop = self.relay
        lane.input(True, False)
        turn = {"id": "user-1", "role": "user", "transcript": "桌面助手，读出结果"}
        for k in ("turn.created", "turn.done", "turn.done"):
            lane.packet({"type": k, "turn": turn})
        self.answer.set()
        await asyncio.gather(*tuple(lane.desktop_waits))
        self.assertEqual(len(self.sent), 1)
        send.assert_awaited_once()
        self.assertIn("八十八", send.call_args.args[0])
        await lane.close()

    async def test_local_voice_uses_same_desktop_without_a_second_model(self):
        from router import RoutedVoice

        self.tasks.expire = lambda: None
        call = RoutedVoice(None, lambda *_: None, None, self.tasks, None, None, controls=False)
        call.chat.ask = AsyncMock()
        call._speak = AsyncMock()
        call.desktop = self.relay
        self.answer.set()
        await call._answer(b"", "桌面助手，请读出刚才的结果")
        call.chat.ask.assert_not_awaited()
        call._speak.assert_awaited_once()
        self.assertIn("八十八", call._speak.call_args.args[0])
        self.assertEqual(len(self.sent), 1)

    async def test_foreign_reply_and_queue_ack_do_not_mean_success(self):
        self.relay.timeout = 0.02
        result = await self.relay.start("只读查询")
        self.assertIn("暂未收到", result)
        self.assertNotIn("八十八", result)
        self.assertEqual(len(self.sent), 1)

    async def test_a_slow_desktop_job_announces_progress_then_reads_the_matched_result(self):
        send = AsyncMock()
        lane = TaskChannel(self.tasks, lambda *_: None, send, enabled=False)
        lane.desktop = self.relay
        lane.progress_after = 0.015
        lane.input(True, False)
        t = {"id": "slow", "role": "user", "transcript": "核对我的 GitHub 仓库列表"}
        for k in ("turn.created", "turn.done", "turn.done"):
            lane.packet({"type": k, "turn": t})
        await asyncio.sleep(0.04)
        self.assertTrue(lane.busy)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("仓库", self.sent[0]["input"][0]["text"])
        self.assertEqual(send.await_count, 1)
        self.assertNotIn("八十八", str(send.call_args))
        self.answer.set()
        await asyncio.gather(*tuple(lane.desktop_waits))
        self.assertEqual(send.await_count, 2)
        self.assertIn("八十八", str(send.call_args))
        await lane.close()

    async def test_followup_after_another_wake_uses_result_without_requeue(self):
        self.answer.set()
        await self.relay.start("核对我的 GitHub 仓库列表")
        send = AsyncMock()
        lane = TaskChannel(self.tasks, lambda *_: None, send, enabled=False)
        lane.desktop = self.relay
        lane.input(True, False)
        t = {"id": "follow", "role": "user", "transcript": "刚才的结果呢？"}
        for k in ("turn.created", "turn.done"):
            lane.packet({"type": k, "turn": t})
        await asyncio.gather(*tuple(lane.desktop_waits))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("八十八", str(send.call_args))
        await lane.close()

    async def test_one_lookup_for_two_wakes_and_no_result_after_hangup(self):
        one = self.relay.start("核对我的 GitHub 仓库列表")
        await asyncio.sleep(0.015)
        two = self.relay.start("核对我的 Github 仓库列表。")
        self.assertIs(one, two)
        self.answer.set()
        self.assertIn("八十八", await two)
        self.assertEqual(len(self.sent), 1)

    async def test_in_progress_question_gets_an_update_without_another_submission(self):
        send = AsyncMock()
        lane = TaskChannel(self.tasks, lambda *_: None, send, enabled=False)
        lane.desktop = self.relay
        lane.input(True, False)
        for seq, speech in enumerate(["核对我的 GitHub 仓库列表", "刚才的结果呢"]):
            t = {"id": str(seq), "role": "user", "transcript": speech}
            for k in ("turn.created", "turn.done"):
                lane.packet({"type": k, "turn": t})
            await asyncio.sleep(0.018)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(send.await_count, 1)
        self.assertNotIn("八十八", str(send.call_args))
        self.answer.set()
        await asyncio.gather(*tuple(lane.desktop_waits))
        self.assertEqual(send.await_count, 2)
        await lane.close()

    async def test_unattributed_or_partial_turns_never_submit(self):
        lane = TaskChannel(self.tasks, lambda *_: None, AsyncMock(), enabled=False)
        lane.desktop = self.relay
        for role in ("assistant", "user"):
            t = {"id": role, "role": role, "transcript": "桌面助手，打开计算器"}
            for k in ("turn.created", "turn.done"):
                lane.packet({"type": k, "turn": t})
        lane.input(True, False)
        lane.packet(
            {
                "type": "turn.created",
                "turn": {"id": "partial", "role": "user", "transcript": "桌面助手，打开计算器"},
            }
        )
        await asyncio.sleep(0.015)
        self.assertFalse(self.sent)
        await lane.close()
