"""Speech over a reply is provisional until there is a reason to change playback."""

import ctypes as C
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from bridge import Engine
from overlap import Overlap, TurnPolicy
from semantic import Prediction, TurnModel
from test_core import Detection, NoDevice


class PartialIntent(unittest.TestCase):
    def test_confidence_and_stability(self):
        p = TurnPolicy()
        self.assertFalse(p.observe(Prediction("pause", 0.999, 0.98), 1))
        self.assertFalse(p.observe(Prediction("fragment", 0.99, 0.96), 2))
        self.assertTrue(p.observe(Prediction("pause", 0.97, 0.95), 3))
        self.assertFalse(p.observe(Prediction("pause", 0.99, 0.98), 4))
        self.assertEqual(p.finalize("sample").kind, "stop")

    def test_change_needs_consistent_evidence(self):
        p = TurnPolicy()
        self.assertFalse(p.observe(Prediction("change", 0.96, 0.95), 5))
        self.assertFalse(p.observe(Prediction("keep", 0.96, 0.95), 6))
        self.assertFalse(p.observe(Prediction("change", 0.95, 0.9), 7))
        self.assertTrue(p.observe(Prediction("change", 0.96, 0.9), 9))

    def test_uncertainty_is_not_a_command(self):
        p = TurnPolicy()
        for label in ("question", "pause", "fragment", "change", "keep"):
            self.assertFalse(p.observe(Prediction(label, 0.42, 0.05), 12))
            self.assertEqual(p.finalize("sample").kind, "keep")


def make_model():
    assets = Path(os.environ.get("OPEN_SPEAKER_BUILD", "build")).resolve() / "assets"
    return TurnModel(C.CDLL(str(assets / "lib/libSpeakerHub.dylib")), assets / "intent")


class SemanticTurns(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = make_model()
        cls.addClassCleanup(cls.model.close)

    def test_unseen_pauses(self):
        training = (Path(__file__).resolve().parents[1] / "Training" / "turns.txt").read_text()
        for text in ("停一下", "等一下", "听一下"):
            self.assertNotIn(text, training)
            p = TurnPolicy()
            prediction = self.model.predict(text)
            self.assertTrue(p.observe(prediction, len(text)), (text, prediction))

    def test_avoid_cutting_on_interjections_and_negation(self):
        for q in (
            "我没叫你停",
            "不用停你接着说",
            "我没意见你接着说",
            "嗯你继续讲",
            "我没要求你停下",
            "对对对你接着讲",
        ):
            p = TurnPolicy()
            for i in range(1, len(q) + 1):
                self.assertFalse(p.observe(self.model.predict(q[:i]), i), (q, i))
            self.assertEqual(p.finalize(q).kind, "keep", q)

    def test_no_training_prompts_in_runtime(self):
        src = Path(__file__).resolve().parents[1] / "Sources"
        code = " ".join(f.read_text() for f in src.glob("*.py"))
        for expression in ("停一下", "听一下", "等一下", "打住", "先别说了", "turns.txt"):
            self.assertNotIn(expression, code)

    def test_incremental_regression(self):
        training = set(
            (Path(__file__).resolve().parents[1] / "Training" / "turns.txt")
            .read_text()
            .splitlines()
        )
        dataset = Path(__file__).parent / "turns_eval.tsv"
        expected = {
            "pause": ("pause", "stop"),
            "change": ("pause", "now", "stop"),
            "keep": ("keep",),
            "question": ("now",),
            "later": ("later",),
        }
        errors = []
        items = dataset.read_text().splitlines()
        self.assertEqual(len(items), 100)
        for line in items:
            category, q = line.split("\t")
            self.assertNotIn(q, training)
            policy = TurnPolicy()
            for n in range(2, len(q), 2):
                policy.observe(self.model.predict(q[:n]), n)
            policy.observe(self.model.predict(q), len(q))
            action = "pause" if policy.paused else policy.finalize(q).kind
            if action not in expected[category]:
                errors.append((category, action, q))
        print(f"Semantic turn regression: {len(items) - len(errors)}/{len(items)}")
        self.assertLessEqual(len(errors), 8, errors)
        self.assertFalse(
            any(label == "keep" and action == "pause" for label, action, _ in errors), errors
        )


class EvolvingTurn(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = make_model()
        cls.addClassCleanup(cls.model.close)

    async def asyncSetUp(self):
        self.decoder = Mock()
        self.decoder.decode.return_value = "嗯"
        self.io = NoDevice()
        self.time = 10
        self.events = []
        self.live = SimpleNamespace(
            active=True,
            mic=Mock(),
            interrupt=Mock(),
            submit_overlap=Mock(),
            close=AsyncMock(),
            local_speaking=True,
            voice_confirmation=False,
        )
        self.engine = Engine(
            self.io, Detection(), None, lambda k, v: self.events.append((k, v)), duplex=Mock()
        )
        self.engine.live = self.live
        self.engine.now = lambda: self.time
        self.engine.window.reset(self.time)
        self.engine.remote(b"\x00\x10" * 960)
        self.turn = Overlap(self.decoder, [bytes(640)] * 15, self.model)
        self.engine.overlap = self.turn

    async def asyncTearDown(self):
        await self.engine.reset()

    async def advance(self, count, voiced, text=None):
        if text is not None:
            self.decoder.decode.return_value = text
        for _ in range(count):
            if self.engine.overlap:
                self.turn.push(bytes(640), voiced)
            self.time += 0.02
            await self.engine.tick()
            if self.turn.worker:
                await self.turn.worker
                await self.engine.tick()

    async def test_explicit_stop_is_early_and_tail_delivered_once(self):
        await self.advance(2, True, "停")
        self.live.interrupt.assert_not_called()
        await self.advance(10, True, "停一下")
        self.live.interrupt.assert_called_once()
        self.assertFalse(self.io.audio)
        self.assertTrue(self.turn.paused)
        self.assertIsNotNone(self.engine.overlap)
        self.live.submit_overlap.assert_not_called()
        await self.advance(25, True, "停一下，第二个任务的进度呢")
        await self.advance(19, False)
        self.live.interrupt.assert_called_once()
        self.live.submit_overlap.assert_called_once()
        self.assertIn("第二个任务的进度呢", self.live.submit_overlap.call_args.args[0].text)
        self.assertEqual(self.engine.barge_count, 1)

    async def test_just_stop_stays_in_the_conversation(self):
        await self.advance(12, True, "停一下")
        await self.advance(25, False)
        self.live.interrupt.assert_called_once()
        self.live.submit_overlap.assert_not_called()
        self.assertEqual(self.engine.state, "listening")
        self.assertIs(self.engine.live, self.live)

    async def test_mid_sentence_pause_does_not_cut_or_use_old_text(self):
        await self.advance(32, True, "第一个")
        await self.advance(18, False)
        self.live.interrupt.assert_not_called()
        self.assertTrue(self.io.audio)
        await self.advance(30, True, "第一个不用查，第二个任务怎么样")
        self.live.submit_overlap.assert_not_called()
        await self.advance(16, False)
        self.live.interrupt.assert_called_once()
        self.live.submit_overlap.assert_called_once()
        self.assertIn("第二个", self.live.submit_overlap.call_args.args[0].text)

    async def test_ack_does_not_flush_or_send_anything(self):
        await self.advance(21, True, "嗯，你继续")
        await self.advance(20, False)
        self.assertTrue(self.io.audio)
        self.live.interrupt.assert_not_called()
        self.live.submit_overlap.assert_not_called()
        self.assertIsNone(self.engine.overlap)
        self.assertEqual(self.engine.state, "speaking")

    async def test_pause_and_ordinary_question_are_a_single_user_turn(self):
        await self.advance(16, True, "先别说了")
        self.live.interrupt.assert_called_once()
        self.live.submit_overlap.assert_not_called()
        await self.advance(41, True, "先别说了我想问一下五加六等于几")
        await self.advance(34, False)
        self.live.submit_overlap.assert_called_once()
        turn = self.live.submit_overlap.call_args.args[0]
        self.assertIn("五加六", turn.text)
        self.assertFalse(hasattr(turn, "pcm"))

    async def test_queue_after_playback(self):
        await self.advance(35, True, "等你说完再查第一个任务")
        await self.advance(34, False)
        self.assertIsNotNone(self.engine.after_reply)
        self.live.submit_overlap.assert_not_called()
        self.assertTrue(self.io.audio)
        self.live.local_speaking = False
        await self.engine.tick()
        self.live.interrupt.assert_not_called()
        self.live.submit_overlap.assert_called_once()
        self.assertIn("查第一个任务", self.live.submit_overlap.call_args.args[0].text)
        self.assertIsNone(self.engine.after_reply)

    async def test_reply_finishes_first(self):
        await self.advance(25, True, "查第一个")
        self.live.local_speaking = False
        await self.advance(25, True, "查第一个任务进度")
        self.live.submit_overlap.assert_not_called()
        await self.advance(14, False)
        self.live.interrupt.assert_not_called()
        self.live.submit_overlap.assert_called_once()
        self.assertEqual(self.engine.barge_count, 0)

    async def test_end_discards_deferred_and_partial_audio(self):
        await self.advance(24, True, "等你说完再新建任务")
        await self.advance(18, False)
        self.assertTrue(self.engine.after_reply)
        await self.engine.reset()
        self.assertIsNone(self.engine.overlap)
        self.assertIsNone(self.engine.after_reply)
        self.live.submit_overlap.assert_not_called()

    async def test_nonfinal_confirmation_never_reaches_router(self):
        await self.advance(30, True, "确认创建")
        self.live.submit_overlap.assert_not_called()
        self.live.interrupt.assert_not_called()
        await self.advance(21, True, "嗯，继续讲")
        await self.advance(18, False)
        self.live.submit_overlap.assert_not_called()
        self.live.interrupt.assert_not_called()


if __name__ == "__main__":
    unittest.main()
