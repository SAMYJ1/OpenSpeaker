"""One wake and two local phrases, no actual microphone."""

import asyncio
import unittest

from Edge.OH2P.voice_reply import TrialReply


class OnBench:
    def __init__(self, frames):
        self.frames = iter(frames)
        self.count = 0

    async def read(self):
        await asyncio.sleep(0)
        return next(self.frames)

    def write(self, data):
        if len(data) != 1920:
            raise ValueError
        self.count += 1

    def pending(self):
        return 0


class SimDetector:
    def reset(self):
        pass

    def in_call(self, data):
        return data[0]


class TrialTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_preempts_current_playback(self):
        # An explicit local keyword flag can only end a session.
        io = OnBench([b"\x01" * 640] * 12 + [bytes(640)] * 29 + [b"\x08" * 640])
        signals = []
        x = TrialReply(SimDetector(), [bytes(96000)], lambda event: signals.append(event))
        await x(io)
        self.assertEqual(signals, ["reply", "native"])
        self.assertTrue(0 < io.count < 50)

    async def test_never_reply_to_silence(self):
        io = OnBench([bytes(640)] * 160 + [b"\x04" * 640])
        signals = []
        x = TrialReply(SimDetector(), [bytes(96000)], lambda event: signals.append(event))
        await x(io)
        self.assertEqual(signals, ["end"])
        self.assertEqual(io.count, 0)


class LingeringActivity:
    def reset(self):
        pass

    def in_call(self, pcm):
        return pcm[0]


class Estimate:
    def process(self, raw):
        self.near = self.original = raw[1]
        self.echo = raw[2] / 100
        self.precise = False
        return raw

    def render(self, *_):
        pass

    def reset(self):
        pass


class ReturnPath(unittest.IsolatedAsyncioTestCase):
    async def test_activity_over_a_decaying_copy_cannot_queue_another_prompt(self):
        human = bytes([1, 58, 0]) + bytes(637)
        quiet = bytes(640)
        reflected = bytes([1, 30, 78]) + bytes(637)
        tail = bytes([1, 1, 0]) + bytes(637)
        end = bytes([4]) + bytes(639)
        turn = [human] * 15 + [quiet] * 15
        returning = [reflected] * 30 + [tail] * 14 + [quiet] * 35
        for repeat in (False, True):
            calls = []
            feed = turn + returning + (turn + [quiet] * 25 if repeat else []) + [end]
            io = OnBench(feed)
            await TrialReply(LingeringActivity(), [bytes(19200)], calls.append, Estimate)(io)
            self.assertEqual(calls, ["reply"] * (1 + int(repeat)) + ["end"])

    async def test_native_always_wins_even_on_strong_echo(self):
        human = bytes([1, 31, 0]) + bytes(637)
        frames = [human] * 15 + [bytes(640)] * 16 + [bytes([9, 10, 80]) + bytes(637)]
        calls = []
        await TrialReply(LingeringActivity(), [bytes(19200)], calls.append, Estimate)(
            OnBench(frames)
        )
        self.assertEqual(calls, ["reply", "native"])

    async def test_noise_just_above_fixed_threshold_is_not_a_new_turn(self):
        # Background energy seen before first speech can outlast VAD after a reply.
        background = bytes([0, 5, 0]) + bytes(637)
        voiced = bytes([1, 35, 0]) + bytes(637)
        tail = bytes([1, 6, 0]) + bytes(637)
        end = bytes([4, 0, 0]) + bytes(637)
        events = []
        feed = (
            [background] * 15
            + [voiced] * 16
            + [background] * 17
            + [tail] * 40
            + [background] * 26
            + [end]
        )
        await TrialReply(LingeringActivity(), [bytes(19200)], events.append, Estimate)(
            OnBench(feed)
        )
        self.assertEqual(events, ["reply", "end"])

    async def test_correlated_vowel_is_not_a_sentence_boundary(self):
        voiced = bytes([1, 65, 0]) + bytes(637)
        vowel = bytes([1, 70, 65]) + bytes(637)
        end = bytes([4, 0, 0]) + bytes(637)
        feed = (
            [voiced] * 16
            + [bytes(640)] * 40
            + [voiced] * 15
            + [vowel] * 22
            + [voiced] * 25
            + [bytes(640)] * 35
            + [end]
        )
        events = []
        io = OnBench(feed)
        await TrialReply(LingeringActivity(), [bytes(19200)], events.append, Estimate)(io)
        self.assertEqual(events, ["reply", "reply", "end"])

    async def test_quiet_canceller_may_not_mask_a_native_wake(self):
        class Quiet(Estimate):
            def process(self, raw):
                super().process(raw)
                return bytes(len(raw))

        io = OnBench([bytes([9, 85, 94]) + bytes(637)])
        results = []
        await TrialReply(
            LingeringActivity(),
            [bytes(1920)],
            results.append,
            Quiet,
            priority_detector=LingeringActivity(),
        )(io)
        self.assertEqual(results, ["native"])
        self.assertEqual(io.count, 0)
