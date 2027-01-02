"""General local answers and verified desktop replay. No system or cloud voice."""

import asyncio
import datetime
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from desktop_relay import desktop_request, inventory
from router import RoutedVoice


class ShortQueries(unittest.IsolatedAsyncioTestCase):
    def test_time_and_small_arithmetic(self):
        from express import direct_answer

        now = datetime.datetime(2027, 1, 2, 16, 9)
        for query, expected in [
            ("一百二十三加四十六等于多少", "一百六十九"),
            ("28减去39等于几", "负十一"),
            ("18 × 3？", "五十四"),
            ("五十六除以七是多少", "八"),
            ("现在几点了？", "十六点零九分"),
            ("今天星期几", "星期六"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(direct_answer(query, now).strip("。"), expected)
        for text in (
            "把数字记住",
            "怎么教孩子计算四加五",
            "你说五加七是什么意思",
            "1+2+3",
            "三除以零",
            "三除以七",
            "如果二加四等于几",
            "新建任务，核对仓库",
            "你看到我几点醒了吗",
            "如果明天下雨怎么办",
        ):
            self.assertIsNone(direct_answer(text, now))

    def test_very_short_number_is_not_rendered_as_an_isolated_syllable(self):
        from local_voice import pronounce

        self.assertEqual(pronounce("二。"), "是二。")
        self.assertEqual(pronounce("五。"), "是五。")
        self.assertEqual(pronounce("第二个。"), "第二个。")

    async def test_low_energy_tail_only_commits_complete_non_mutating_queries(self):
        for text, expected in [
            ("七十二减三十等于多少", True),
            ("核对我的 GitHub 仓库列表", True),
            ("新建任务给家人写封信", False),
            ("核对我的", False),
            ("请把这段话", False),
            ("桌面助手，打开文件", False),
        ]:
            tasks = Mock(pending=None, draft=None)
            v = RoutedVoice(None, Mock(), Mock(), tasks, Mock(), None, controls=False)
            v.quick = True
            v.desktop = Mock(recent=True)
            v.recognizer.decode.return_value = text
            v._answer = AsyncMock()
            for x in [120] * 8 + [2900] * 44 + [95] * 17:
                v.mic.push(x.to_bytes(2, "little") * 320)
            v.try_quick()
            await asyncio.sleep(0.02)
            v.try_quick()
            await asyncio.sleep(0)
            self.assertEqual(v._answer.await_count, int(expected), text)
            await v.close()

    async def test_no_early_dispatch_if_the_speaker_continues(self):
        v = RoutedVoice(
            None, Mock(), Mock(), Mock(pending=None, draft=None), Mock(), None, controls=False
        )
        v.quick = True
        v.recognizer.decode.return_value = "二十五乘三"
        v._answer = AsyncMock()
        for x in [2900] * 44 + [95] * 11:
            v.mic.push(x.to_bytes(2, "little") * 320)
        v.try_quick()
        await asyncio.sleep(0.025)
        for _ in range(10):
            v.mic.push(b"\x40\x12" * 320)
        v.try_quick()
        await asyncio.sleep(0)
        v._answer.assert_not_awaited()
        await v.close()

    def test_readback_modifier_homophones_do_not_change_arithmetic(self):
        from express import direct_answer

        for s in ["请只回答数字", "请指回答数字", "请至回答数字", "请知回答数字", "请之回答数字"]:
            self.assertEqual(direct_answer("三十三加十等于几，" + s), "四十三。")
        self.assertIsNone(direct_answer("三十三加十请你回答小明的问题"))

    def test_asr_abbreviation_only_with_an_explicit_repository(self):
        from express import normalize_repository

        for spelling in ("G H", "Git Tub", "Gitub", "GITTUB", "GitHub"):
            self.assertTrue(inventory(normalize_repository(f"核对我的 {spelling} 仓库列表")))
        self.assertFalse(inventory(normalize_repository("核对我的 GitLab 仓库列表")))
        self.assertFalse(desktop_request(normalize_repository("G H 是什么？")))
        self.assertFalse(desktop_request(normalize_repository("不要核对我的 G H 仓库列表")))

    async def test_answer_is_computed_and_unknown_questions_reach_selected_agent(self):
        tasks = Mock(pending=None, draft=None)
        send = Mock()
        v = RoutedVoice(None, send, Mock(), tasks, None, None, controls=False)
        v.quick = True
        v.chat.ask = AsyncMock(return_value="云端回复")
        v._speak = AsyncMock()
        await v._answer(b"", "七十一加十五等于多少")
        v.chat.ask.assert_not_awaited()
        self.assertIn("八十六", v._speak.await_args.args[0])
        await v._answer(b"", "为什么天空是蓝色？")
        v.chat.ask.assert_awaited_once()

    async def test_uncertain_repository_provider_asks_for_clarification_without_sending(self):
        tasks = Mock(draft=None, pending=None)
        v = RoutedVoice(None, Mock(), Mock(), tasks, None, None, controls=False)
        v.desktop = Mock(recent=True)
        v.quick = True
        v._speak = AsyncMock()
        v.chat.ask = AsyncMock(return_value="other")
        await v._answer(b"", "核对我的 GIT A 仓库列表")
        v.desktop.start.assert_not_called()
        v.chat.ask.assert_not_awaited()
        self.assertIn("平台", v._speak.await_args.args[0])

    async def test_no_late_voice_and_no_duplicate_query(self):
        tasks = Mock(pending=None, draft=None)
        send = Mock()
        v = RoutedVoice(None, send, Mock(), tasks, None, None, controls=False)
        v.quick = True
        v._speak = AsyncMock()
        answer = asyncio.get_running_loop().create_future()
        v.desktop = SimpleNamespace(recent=False, start=Mock(return_value=answer))
        task = asyncio.create_task(v._answer(b"", "核对我的 GitHub 仓库列表"))
        try:
            await asyncio.sleep(0.15)
            self.assertTrue(task.done())
            self.assertTrue(v._speak.await_count)
            self.assertNotIn("已完成", str(v._speak.await_args))
            self.assertFalse(answer.done())
            await v.close()
            answer.set_result("共七项。")
            await asyncio.sleep(0.01)
            self.assertNotIn("七项", str(v._speak.call_args_list))
        finally:
            if not answer.done():
                answer.set_result("已完成。")
            await asyncio.gather(task, return_exceptions=True)
