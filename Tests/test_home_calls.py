"""Control and passive continuity after a real wake. No speech leaves this test."""

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from bridge import Engine
from home_lan import HEADER, Link
from home_voice import Household
from hub import Hub
from live_tasks import TaskChannel
from router import RoutedVoice
from session import VoiceTrack
from test_core import Detection


def say(lane, text, *, role="user", voice=True, uid="sample", final=True):
    if voice:
        lane.input(True, True)
    turn = {"role": role, "transcript": text, "id": uid}
    lane.packet({"type": "turn.created", "turn": turn})
    if final:
        lane.packet({"type": "turn.done", "turn": turn})


def end(text, **kw):
    notes = []
    lane = TaskChannel(None, lambda *e: notes.append(e), None, enabled=False)
    say(lane, text, **kw)
    return ("nativeEnd", True) in notes


class Hangup(unittest.IsolatedAsyncioTestCase):
    def test_complete_spoken_request_only(self):
        for text in (
            "你挂断。",
            "挂 断 吧！",
            "挂了吧",
            "请你把电话挂了",
            "帮我挂掉这个电话",
            "那就先挂了，谢谢",
            "请结束本次通话",
            "结束对话",
            "先聊到这儿吧",
            "不聊了",
            "你可以挂断了",
            "好了，就到这里吧。",
            "再见！",
            "Please hang up.",
            "End the call",
        ):
            with self.subTest(positive=text):
                self.assertTrue(end(text))
        for text in (
            "先不要挂断",
            "别挂断啊",
            "不用挂了",
            "你为什么说挂断了",
            "电话挂断了吗",
            "可以不要挂吗",
            "跟他讲你挂断",
            "怎么挂断",
            "你挂断用英文怎么说",
            "你挂断的时候",
            "新建任务，测试挂断",
            "请复述你挂断",
            "再见这个词是什么意思",
            "先停一下",
            "挂断后还能接着问吗",
            "“你挂断”",
            "Don't hang up.",
            "end the call later",
            "你挂断了吗",
        ):
            with self.subTest(negative=text):
                self.assertFalse(end(text))
        self.assertFalse(end("你挂断", role="assistant"))
        self.assertFalse(end("你挂断", voice=False))
        self.assertFalse(end("你挂断", final=False))

    async def test_local_guard_only_acts_on_complete_non_echo_utterances(self):
        from stock import StockWake
        from wakeword import END

        rec = Mock()
        for words, size, playing, expected in (
            ("你挂断", 22, False, END),
            ("请挂断电话", 34, False, END),
            ("不要挂断", 22, False, 0),
            ("你挂断", 90, False, 0),
            ("挂断", 21, True, 0),
            ("你挂断的时候", 34, False, 0),
        ):
            with self.subTest(words=words, size=size, playing=playing):
                rec.decode.return_value = words
                guard = StockWake(rec)
                for i in range(size + 20):
                    guard.push(bytes(640), i < size, playing=playing)
                    if guard.worker:
                        await guard.worker
                    decision = guard.take()
                    if i < size + 14:
                        self.assertEqual(decision, 0)
                    if decision:
                        break
                self.assertEqual(decision, expected)
                self.assertFalse(guard.hit())

    async def test_local_voice_does_not_consult_model_for_a_hangup(self):
        signal = Mock()
        local = RoutedVoice(None, signal, None, Mock(), None, None, controls=False)
        local.chat.ask = AsyncMock(return_value="")
        await local._answer(b"", "请挂断电话吧")
        signal.assert_called_once_with("nativeEnd", True)
        local.chat.ask.assert_not_awaited()

    async def test_device_stops_before_model_teardown_and_cannot_reopen_on_late_audio(self):
        frames = []
        writer = Mock()
        writer.is_closing.return_value = False
        writer.transport.get_write_buffer_size.return_value = 0
        writer.write.side_effect = lambda b: frames.append(HEADER.unpack_from(b)[0])
        entered, released = asyncio.Event(), asyncio.Event()
        notes = []

        async def handler(io):
            engine = Engine(io, Detection(), None, lambda *e: notes.append(e))
            lane = TaskChannel(None, engine.signal, None, enabled=False)
            live = engine.live = SimpleNamespace(
                mic=VoiceTrack(), active=True, native=True, channel_tasks=lane, close=AsyncMock()
            )
            io.write(bytes(960))
            live.mic.push(bytes(640))
            say(lane, "你挂断")
            engine.remote(bytes(1920))
            entered.set()
            await released.wait()
            self.assertTrue(live.mic.paused and live.mic.queue.empty())
            self.assertFalse(io.can_send())
            await engine.reset()
            live.close.assert_awaited_once()

        link = Link(writer, handler, lambda *_: None)
        link.sending = True
        link.epoch = 4
        link.receive(b"U", 4, b"")
        job = link.job
        try:
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(frames, [b"F", b"X"])
            self.assertIsNone(link.voice)
            link.receive(b"P", 4, bytes(640))
            self.assertIsNone(link.voice)
        finally:
            released.set()
            await job
            await link.close()
        self.assertEqual(frames, [b"F", b"X"])


class Continuity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []
        self.h = Hub("/unused", lambda *x: self.events.append(x))
        self.client = SimpleNamespace(account_scope="test-only")
        self.home = Household(self.h, None, {"tasks": False})
        self.home.client = self.client

    async def rules(self):
        voice = self.home._make(self.client, lambda *_: None, lambda _: None)
        try:
            # A prompt parameter alone was ignored in the real V3 voice probe.
            messages = []
            voice.channel = SimpleNamespace(readyState="open", send=messages.append)
            voice.before_audio()
            voice.before_audio()
            if not messages:
                return ""
            self.assertEqual(len(messages), 1)
            packet = json.loads(messages[0])
            self.assertEqual(packet["type"], "session.context.append")
            self.assertEqual(packet["channel"], "commentary")
            return packet["content"][0]["text"]
        finally:
            await voice.close()

    async def test_real_native_voice_gets_previous_exchange_after_factory_handoff(self):
        await self.rules()
        self.home.emit("user", "记住数字七十三。")
        self.home.emit("assistant", "好的，记住了。")
        self.home.emit("user", "你挂断。")
        self.home.notify("home", "native")
        self.home.notify("home", "standby")
        prompt = await self.rules()
        self.assertIn("七十三", prompt)
        self.assertIn("好的，记住了", prompt)
        self.assertNotIn("你挂断。", prompt)
        self.h.accept({"cmd": "clearDialogue"})
        self.assertNotIn("七十三", await self.rules())

    async def test_no_task_authority_credentials_or_cross_account_memory(self):
        await self.rules()
        for text in ("新建任务，买虚构礼物", "确认创建", "我的密码是虚构暗号"):
            self.home.emit("user", text)
            self.home.emit("assistant", "答复也不应转发")
        answer = await self.rules()
        self.assertNotIn("虚构", answer)
        self.assertNotIn("答复也不应转发", answer)
        self.home.emit("user", "记住蓝色风筝")
        self.assertIn("蓝色风筝", await self.rules())
        self.client.account_scope = "different"
        self.assertNotIn("蓝色风筝", await self.rules())

    async def test_voice_clear_does_not_forward_previous_dialogue_or_create_tasks(self):
        await self.rules()
        self.home.emit("user", "记住水仙花")
        self.assertIn("水仙花", await self.rules())
        sig = Mock()
        voice = self.home._make(self.client, sig, lambda _: None)
        try:
            say(voice.channel_tasks, "怎么清除对话记忆", uid="q")
            say(voice.channel_tasks, "清除对话记忆", voice=False, role="assistant", uid="a")
            self.assertIn("水仙花", await self.rules())
            say(voice.channel_tasks, "清除对话记忆", uid="real")
            self.assertNotIn("水仙花", await self.rules())
            sig.assert_any_call("nativeEnd", True)
            self.assertEqual(self.events.count(("dialogueCleared", True)), 1)
        finally:
            await voice.close()

    def test_gain_changes_do_not_reconnect_or_drop_a_call(self):
        self.h.home_service = self.home
        self.h.engine = Mock()
        for selected, actual in ((2, 2), (15, 12), (-5, 0), ("invalid", 0)):
            self.h.accept({"cmd": "replyGain", "db": selected})
            self.assertEqual(self.home.gain_db, actual)
            self.h.engine.release_audio.assert_not_called()
            self.assertFalse(self.h.stop.is_set())

    async def test_same_agent_gets_local_history_once_and_other_agent_gets_none(self):
        from agents import AgentSpec
        from home_voice import ExternalChat

        await self.rules()
        self.home.emit("user", "记住紫色围巾")
        local = Household(self.h, None, {"tasks": False, "voice": "melo"})
        call = local._make(self.client, lambda *_: None, lambda _: None)
        self.assertIn("紫色围巾", call.chat.recall)
        other = AgentSpec("acp", "Demo", "/unused")
        self.assertEqual(self.h.dialogue.begin(other), "")
        self.h.dialogue.note("user", "记住绿茶")
        previous = self.h.dialogue.begin(other)
        with patch("home_voice.AcpClient") as make:
            client = make.return_value
            client.open = AsyncMock()
            client.close = AsyncMock()
            client.prompt = AsyncMock()
            chat = ExternalChat(other, previous)
            await chat.ask("饮料呢")
            await chat.ask("请接着讲")
            self.assertIn("绿茶", client.prompt.await_args_list[0].args[0])
            self.assertEqual(client.prompt.await_args_list[1].args[0], "请接着讲")
            self.assertNotIn("紫色围巾", repr(client.prompt.await_args_list))
            await chat.shutdown()
        self.assertEqual(await self.rules(), "")

    async def test_released_mic_never_sends_a_stale_recap(self):
        await self.rules()
        self.home.emit("user", "记住晴天")
        voice = self.home._make(self.client, Mock(), Mock())
        try:
            voice.channel = Mock()
            voice.mic.gate = lambda: False
            voice.before_audio()
            voice.channel.send.assert_not_called()
        finally:
            await voice.close()

    async def test_bounded_recent_memory_and_idle_expiry(self):
        with patch("call_state.monotonic", return_value=50):
            await self.rules()
            self.home.emit("user", "第一句不再保留")
            for i in range(25):
                self.home.emit("user", f"第{i}句" + "甲" * 420)
                self.home.emit("assistant", "回答" + "乙" * 200)
            prompt = await self.rules()
            self.assertNotIn("第一句不再保留", prompt)
            self.assertIn("第24句", prompt)
            self.assertLess(len(prompt), 4600)
        with patch("call_state.monotonic", return_value=3700):
            self.assertNotIn("第24句", await self.rules())
