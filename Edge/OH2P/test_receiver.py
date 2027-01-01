"""Whole-record validation, no network calls or recordings."""

import json
import unittest

from receive_trial import Timeline, address


def line(n, ms, kind, **values):
    row = {"seq": n, "ms": ms, "event": kind}
    if kind == "sample":
        row["values"] = {
            "mic_muted": 0,
            "mute_file": 0,
            "wake_file": 1,
            "led": 0,
            "media": -1,
            "left": -1,
            "right": -1,
            "tts": -1,
            "alarm": -1,
            "window_ms": 60,
            "busy_hint": False,
            "inhibit": False,
            "changed": False,
        }
        row["values"].update(values)
    return json.dumps(row).encode()


class TestReceiver(unittest.TestCase):
    def setUp(self):
        self.t = Timeline()
        self.t.read(line(0, 0, "begin"))

    def test_never_permissions(self):
        self.t.read(line(1, 100, "wake_write"))
        for i in range(2, 11):
            self.t.read(line(i, 500 * i, "sample"))
        self.t.read(line(11, 5900, "end"))
        s = self.t.summary()
        self.assertEqual(s["wake_writes"], 1)
        self.assertFalse(s["idle_proven"] or s["capture_allowed"] or s["raw_mute_proven"])
        self.assertEqual(len(s["observed_quiet"]), 1)

    def test_repeated_wake_and_ambiguous_status(self):
        self.t.read(line(1, 100, "wake_write"))
        for i in range(2, 13):
            if i == 6:
                self.t.read(line(i, 500 * i, "wake_write"))
            else:
                self.t.read(line(i, 500 * i, "sample", led=-1 if i == 8 else 0))
        self.t.read(line(13, 7100, "end"))
        s = self.t.summary()
        self.assertEqual(s["wake_writes"], 2)
        self.assertFalse(s["observed_quiet"] or s["capture_allowed"])

    def test_missing_stale_or_incomplete_frames(self):
        for raw in [
            line(1, 1, "end"),
            line(2, 3, "mute_set"),
            line(1, -1, "mute_set"),
            line(1, 100000, "sample"),
            line(1, 1, "untrusted"),
            line(1, 1, "sample", left=256),
            line(1, 3, "sample", mic_muted=True),
            line(1, 1, "sample", led="on"),
            line(1, 1, "sample", metadata="omitted"),
            line(1, 1, "sample", busy_hint=1),
            b'{"seq":1,"seq":1,"ms":2,"event":"mute_set"}',
            b" " * 402,
        ]:
            with self.assertRaises(ValueError):
                self.t.read(raw)
        with self.assertRaises(ValueError):
            self.t.summary()
        self.assertEqual(len(self.t.rows), 1)

    def test_gap_prevents_quiet_inference(self):
        self.t.read(line(1, 12, "sample", led=1))
        self.t.read(line(2, 800, "sample"))
        self.t.read(line(3, 4900, "sample"))
        self.t.read(line(4, 4901, "end"))
        self.assertFalse(self.t.summary()["observed_quiet"])
        self.assertEqual(self.t.summary()["gaps"], 1)

    def test_short_mute_is_not_proof_of_raw_silence(self):
        self.t.read(line(1, 100, "sample"))
        self.t.read(line(2, 120, "mute_set"))
        self.t.read(line(3, 282, "mute_cleared"))
        self.t.read(line(4, 600, "sample"))
        self.t.read(line(5, 601, "end"))
        s = self.t.summary()
        self.assertTrue(s["mute_edge"])
        self.assertFalse(s["mute_observed"] or s["raw_mute_proven"] or s["capture_allowed"])

        self.assertEqual(s["mute_marker_intervals_ms"], [[120, 282]])
        self.assertFalse(s["mute_marker_unclosed"])

    def test_open_mute_edge_outweighs_stale_queries(self):
        self.t.read(line(1, 50, "wake_write"))
        self.t.read(line(2, 120, "mute_set"))
        self.t.read(line(3, 200, "sample", mic_muted=1, mute_file=1, led=7, inhibit=True))
        for i in range(4, 17):
            self.t.read(line(i, (i - 3) * 500, "sample"))
        self.t.read(line(17, 7500, "end"))
        s = self.t.summary()
        self.assertFalse(s["observed_quiet"] or s["unmute_observed"])
        self.assertTrue(s["mute_marker_unclosed"])

    def test_bind_addresses(self):
        for host in [
            "0.0.0.0",
            "10.3.4.5:1234",
            "example.com",
            "192.0.2.1",
            "255.255.255.255",
            "::1",
        ]:
            with self.assertRaises(ValueError):
                address(host)
        self.assertEqual(address("127.0.0.1"), "127.0.0.1")
