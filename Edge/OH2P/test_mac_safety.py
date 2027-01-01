"""Verify RC6 status semantics at the operator and audio boundaries."""

import asyncio
import unittest

from Edge.OH2P.voice_console import Operator
from Edge.OH2P.voice_host import STATUS, Indicator, Listen, Pilot


def packet(mode=0, why=0, last=0, detail=0, frame=0, up=0, down=0):
    return STATUS.pack(
        mode, why, int(why == 1), 2, 0, 0, 0, 0, frame, up, down, 0, last, detail, 7, 4
    )


class MuteReadout(unittest.TestCase):
    def test_native_marker_is_not_a_physical_mute_measurement(self):
        op = Operator()

        def sample(epoch, *args):
            return op.update(Indicator.decode(epoch, packet(*args)))

        sample(10, 3, 4, 0, 0, 300, 270, 153)
        stop = sample(11, 0, 7, 7, 21, 301, 271, 154)
        unknown = sample(11, 0, 8, 7, 21, 301, 271, 154)
        for x in (stop, unknown):
            self.assertEqual(x["mute"], "unconfirmed")
            self.assertEqual(x["control"], "native_signal")
            self.assertFalse(x["ready"])

    def test_mute_dominates_native_until_explicit_release(self):
        op = Operator()

        def sample(*args):
            return op.update(Indicator.decode(2, packet(*args)))

        x = sample(0, 5, 7, 21)
        self.assertEqual((x["mute"], x["control"]), ("reported", "native_signal"))
        self.assertEqual(sample(0, 8, 7, 21)["mute"], "reported")
        self.assertFalse(sample(0, 1, 7, 21)["ready"])
        self.assertIsNone(op.choose("arm 2 1 0"))
        y = sample(0, 6, 6, 20)
        self.assertEqual(y["mute"], "released")
        self.assertFalse(y["ready"])
        self.assertTrue(sample(0, 1, 6, 20)["ready"])

    def test_marker_only_shuts_down_without_guessing_polarity(self):
        op = Operator()
        x = op.update(Indicator.decode(5, packet(0, 7, 7, 20)))
        self.assertEqual(x["mute"], "edge")
        self.assertEqual(x["control"], "native_signal")
        self.assertFalse(op.update(Indicator.decode(5, packet(0, 1, 7, 20)))["ready"])


class HostSafety(unittest.IsolatedAsyncioTestCase):
    async def test_late_audio_cannot_resume_after_any_mute_indicator(self):
        class Send:
            def send(self, *_):
                pass

        async def reply(_):
            await asyncio.sleep(5)

        for mute in (packet(0, 5, 7, 21), packet(0, 8, 5), packet(0, 7, 7, 20)):
            pilot = Pilot(lambda *a: None, reply)
            pilot.wire = Send()
            pilot.receive(b"S", 1, packet(0, 1))
            self.assertTrue(pilot.arm(Listen, 2))
            pilot.receive(b"S", 1, packet(3, 4))
            pilot.receive(b"U", 1, b"")
            old = pilot.voice
            pilot.receive(b"P", 1, bytes(640))
            pilot.receive(b"S", 2, mute)
            self.assertFalse(old.live)
            pilot.receive(b"S", 2, packet(0, 1))
            self.assertFalse(pilot.arm(Listen, 2))
            pilot.receive(b"S", 2, packet(0, 6, 6, 20))
            self.assertFalse(pilot.arm(Listen, 2))
            pilot.receive(b"S", 2, packet(0, 1, 6, 20))
            self.assertIsNone(pilot.voice)
            self.assertTrue(pilot.arm(Listen, 2))

    async def test_stop_in_same_epoch_cannot_leave_an_old_voice_running(self):
        class Send:
            def send(self, *_):
                pass

        async def reply(_):
            await asyncio.sleep(5)

        h = Pilot(lambda *a: None, reply)
        h.wire = Send()
        h.receive(b"S", 1, packet(0, 1))
        self.assertTrue(h.arm(Listen, 2))
        h.receive(b"S", 1, packet(3, 4))
        h.receive(b"U", 1, b"")
        h.receive(b"S", 1, packet(0, 5, 5, 20))
        self.assertIsNone(h.voice)


class MuteProof(unittest.TestCase):
    def test_five_second_quiet_check_before_manual_rearm(self):
        from Edge.OH2P.voice_safety import Evidence

        g = Evidence()

        def advance(t, epoch, reason, last, detail=0):
            g.update(Indicator.decode(epoch, packet(0, reason, last, detail, 100, 49, 17)), now=t)

        advance(0, 7, 1, 0)
        advance(0.3, 8, 7, 7, 21)
        advance(0.6, 8, 8, 7, 21)
        self.assertFalse(g.verified)
        advance(0.9, 8, 5, 5, 20)
        for i in range(1, 18):
            advance(0.9 + i * 0.30, 8, 5, 5, 20)
        self.assertTrue(g.verified)
        self.assertTrue(g.locked)
        advance(6.2, 8, 6, 6, 20)
        self.assertFalse(g.locked)
        self.assertTrue(g.released)
        self.assertTrue(g.verified)
        advance(10.6, 8, 1, 6, 20)
        self.assertTrue(g.verified)

    def test_missed_window_or_growing_counter_never_confirms_hold(self):
        from Edge.OH2P.voice_safety import Evidence

        g = Evidence()

        def add(t, up):
            g.update(Indicator.decode(9, packet(0, 5, 5, 20, 250, up, 17)), now=t)

        add(0, 112)
        add(6, 112)
        self.assertFalse(g.verified)
        for n in range(24):
            add(6.3 + 0.3 * n, 113)
        self.assertFalse(g.verified)
        self.assertTrue(g.violation)

    def test_idle_counter_monitor_is_separate_from_audio_activation(self):
        op = Operator()
        s = op.update(Indicator.decode(3, packet(0, 5, 5, 20)))
        self.assertFalse(s["verified"])
        self.assertEqual(s["held"], 0)
        self.assertTrue(s["locked"])
        self.assertFalse(s["ready"])
        self.assertFalse(s["violation"])

    def test_old_release_code_cannot_clear_a_new_mute(self):
        op = Operator()

        def update(epoch, why, last, detail=0):
            return op.update(Indicator.decode(epoch, packet(0, why, last, detail)))

        update(3, 6, 6)
        self.assertTrue(update(4, 5, 6, 20)["locked"])
        self.assertFalse(update(4, 1, 6, 20)["ready"])
        self.assertTrue(update(4, 6, 6, 20)["released"])
        self.assertTrue(update(4, 1, 6, 20)["ready"])

    def test_different_fields_with_same_number_are_not_the_same_event(self):
        op = Operator()
        measured = op.update(Indicator.decode(2, packet(0, 20, 20, 0)))
        self.assertFalse(measured["locked"])
        self.assertEqual(measured["mute"], "unconfirmed")
        no_evidence = op.update(Indicator.decode(3, packet(0, 16, 16)))
        self.assertFalse(no_evidence["verified"])
        self.assertEqual(no_evidence["mute"], "unconfirmed")
