"""MAC-side wire checks and cross-event history. No microphones."""

import unittest

from Edge.OH2P.renew_status import EXTRA, PanelHistory, Signals
from Edge.OH2P.voice_host import STATUS, Fault, Indicator


def status(epoch=1, why=5, last=5, detail=0, n=0):
    return Indicator.decode(
        epoch,
        STATUS.pack(0, why, int(why == 1), 0, 0, 0, 0, 0, n, n, n, n, last, detail, 0, 0),
    )


def packet(
    ms,
    on=1,
    off=0,
    native=0,
    stable=False,
    released=False,
    muted=True,
    marker=None,
    led=None,
):
    flags = (4 | 8 | 32 if muted else 0) | (16 if stable else 0) | (64 if released else 0)
    return EXTRA.pack(
        7,
        int(muted),
        int(muted) if marker is None else marker,
        flags,
        7 * int(muted) if led is None else led,
        50,
        1 + ms // 300,
        on,
        off,
        native,
        0,
        5200 if off else 0,
        250 if native else 0,
        ms,
        min(ms, 5000),
        50,
    )


class NewEvidence(unittest.TestCase):
    def test_independent_edges_and_rolling_hold(self):
        ev = PanelHistory()
        for i in range(18):
            ms = i * 300
            ev.ingest(
                status(detail=23),
                packet(ms, native=int(ms > 0), stable=ms >= 5000),
                ms / 1000,
            )
            self.assertTrue(ev.locked)
        self.assertEqual(ev.mute, "reported")
        self.assertEqual(ev.control, "native_signal")
        self.assertTrue(ev.verified)
        self.assertEqual(ev.extra.mutes, 1)
        self.assertEqual(ev.extra.native, 1)
        ev.ingest(
            status(why=0, last=6),
            packet(5500, off=1, native=1, stable=True, released=True, muted=False),
            5.5,
        )
        self.assertTrue(ev.released)
        self.assertFalse(ev.locked)
        self.assertTrue(ev.verified)

    def test_no_assumption_from_a_mute_latch(self):
        e = PanelHistory()
        raw = EXTRA.pack(7, 255, 255, 8, 65535, 65535, *([0] * 9), 65535)
        e.ingest(status(), raw, 0)
        self.assertTrue(e.locked)
        self.assertFalse(e.verified)
        self.assertEqual(e.mute, "unconfirmed")
        with self.assertRaises(Fault):
            e.ingest(status(why=1, last=0), raw, 0)

    def test_corrupt_sensor_frames(self):
        for packet_data in [
            bytes(48),
            packet(300)[:-1],
            packet(300) + b"x",
            packet(300, marker=0),
            packet(300, led=41),
        ]:
            with self.assertRaises(Fault):
                Signals.decode(packet_data)


class Consent(unittest.TestCase):
    def test_rc7_requires_the_full_signal_set(self):
        from Edge.OH2P.renew_host import RenewalPilot

        pilot = RenewalPilot(lambda *args: None)
        with self.assertRaises(Fault):
            pilot.receive(b"S", 1, STATUS.pack(0, 1, 1, 0, *([0] * 12)))
        pilot.receive(b"T", 1, STATUS.pack(0, 5, 0, 0, *([0] * 12)) + packet(0))
        self.assertEqual(pilot.evidence.mute, "reported")
        self.assertTrue(pilot.evidence.locked)
        with self.assertRaises(Fault):
            pilot.receive(b"T", 2, STATUS.pack(0, 1, 1, 0, *([0] * 12)) + packet(300))

    def test_device_reset_restarts_mac_hold(self):
        e = PanelHistory()
        for i in range(18):
            e.ingest(status(), packet(i * 300, stable=i == 17), i * 0.3)
        self.assertTrue(e.verified)
        bad = EXTRA.pack(7, 255, 1, 12, 7, 35, 19, 1, 0, 0, 0, 0, 0, 5400, 0, 20)
        e.ingest(status(), bad, 5.4)
        self.assertTrue(e.locked)
        self.assertFalse(e.verified)
        self.assertEqual(e.held, 0)

    def test_panel_distinguishes_missing_and_independent_signals(self):
        from Edge.OH2P.voice_console import Operator

        op = Operator()
        op.evidence = PanelHistory()
        s = status()
        op.evidence.ingest(s, packet(600, native=1), 0.6)
        report = op.update(s)
        self.assertFalse(report["ready"])
        self.assertTrue(report["locked"])
        self.assertEqual(report["board"]["muteEdges"], 1)
        self.assertEqual(report["board"]["wakeEdges"], 1)
        self.assertTrue(report["board"]["known"])
        self.assertTrue(report["board"]["currentMute"])
        self.assertLess(len(__import__("json").dumps({**report, "seconds": 300})), 1024)

    def test_stale_telemetry_after_completed_hold_cannot_release(self):
        e = PanelHistory()
        for i in range(18):
            e.ingest(status(), packet(i * 300, stable=i == 17), i * 0.3)
        self.assertTrue(e.verified)
        e.ingest(status(), packet(6120, stable=True), 6.12)
        self.assertTrue(e.locked)
        self.assertFalse(e.verified)
        self.assertEqual(e.held, 0)

    def test_each_new_lock_has_its_own_counter_proof(self):
        e = PanelHistory()
        for i in range(18):
            e.ingest(status(), packet(i * 300, stable=i == 17), i * 0.3)
        self.assertTrue(e.verified)
        e.ingest(status(n=2), packet(5400, stable=True, on=2), 5.4)
        self.assertTrue(e.violation)
        self.assertFalse(e.verified)
