"""Speaker packet cadence and gain. No physical devices or model calls."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from home_lan import FRAME, RoomAudio


def exercise(samples, block, delays=(0,)):
    sent = []
    now = 100.0

    def receive(k, epoch, b=b""):
        if k == b"W":
            sent.append((now, b))

    link = SimpleNamespace(sending=True, last=now, epoch=1, send=receive)
    io = link.voice = RoomAudio(link, 1)
    events = []
    for i, start in enumerate(range(0, len(samples), block)):
        when = now + start / 48000 + delays[i % len(delays)] / 1000
        events.append((max(when, events[-1][0] if events else 0), samples[start : start + block]))
    with patch("home_lan.time.monotonic", lambda: now):
        for tick in range(300):
            now = 100 + tick * 0.005
            link.last = now
            while events and events[0][0] <= now + 1e-6:
                io.write(events.pop(0)[1].tobytes())
            io.pump(now)
        assert io.pending() == 0
    return [t - 100 for t, b in sent], np.frombuffer(b"".join(b for _, b in sent), "<i2")


class PlayTests(unittest.TestCase):
    def test_short_blocks_keep_exact_samples_even_when_the_network_bunches_packets(self):
        samples = np.arange(-24000, 24000, dtype="<i2")
        for block in (240, 480, 960, 1403):
            with self.subTest(block=block):
                times, out = exercise(samples, block, (0, 4, 33, 13, 0, 9, 0, 4, 19, 0))
                np.testing.assert_array_equal(out, samples)
                self.assertLessEqual(max(np.diff(times)), 0.02501)
                self.assertLess(times[0], 0.15)
                # Check actual playout over the revocable buffer, including
                # packets intentionally delivered before their playback time.
                end = times[0]
                for when in times:
                    self.assertLessEqual(when, end + 1e-6)
                    end += 0.020
                    self.assertLessEqual(end - when, 0.100001)
                self.assertAlmostEqual(end - times[0], 1.0)

    def test_one_final_incomplete_frame_is_padded_once(self):
        samples = np.full(9663, -153, dtype="<i2")
        times, out = exercise(samples, 310)
        self.assertEqual(len(times), 11)
        np.testing.assert_array_equal(samples, out[: len(samples)])
        self.assertFalse(out[len(samples) :].any())
        self.assertLess(times[-1], 0.34)

    def test_flush_discards_the_unsent_tail_and_cue_can_start_immediately(self):
        log = []
        p = SimpleNamespace(sending=True, last=1, epoch=1, send=lambda *x: log.append(x))
        io = p.voice = RoomAudio(p, 1)
        with patch("home_lan.time.monotonic", return_value=1):
            io.write(bytes([1] * 60))
            io.pump(1)
            self.assertEqual(log, [])
            io.flush()
            io.write(bytes(FRAME * 6))
            io.pump(1)
            self.assertEqual([x[0] for x in log], [b"F", b"W"])
            self.assertEqual(log[-1][2], bytes(FRAME))
            io.close()
            io.pump(1.8)
            self.assertEqual(len(log), 2)

    def test_playout_survives_stalls_and_keeps_one_free_revocable_frame(self):
        sent = []
        link = SimpleNamespace(sending=True, last=10, epoch=1, send=lambda *x: sent.append(x))
        io = link.voice = RoomAudio(link, 1)
        now = 10
        with patch("home_lan.time.monotonic", lambda: now):
            io.write(bytes(92 * FRAME))
            for j in range(440):
                if any(start < j < start + 14 for start in (50, 121, 197, 242, 297)):
                    continue
                now = 10 + j * 0.005
                link.last = now
                io.pump(now)
                self.assertLessEqual(io.next_frame - now, 0.100001)
            self.assertEqual(len(sent), 92)
            self.assertEqual(io.meters()["late"], 0)
            self.assertEqual(io.meters()["padded"], 0)
            self.assertEqual(io.pending(), 0)

    def test_meters_only_report_packet_timing_and_counts(self):
        io_link = SimpleNamespace(sending=True, last=1, epoch=1, send=lambda *args: None)
        io = io_link.voice = RoomAudio(io_link, 1)
        with patch("home_lan.time.monotonic", return_value=1):
            io.write(b"ab" * FRAME * 3)
            for t in (1, 1.005, 1.02, 1.09):
                io.pump(t)
            io.close()
        self.assertEqual(io.meters()["frames"], 4)
        self.assertEqual(io.meters()["late"], 1)
        self.assertEqual(io.meters()["maxGapMs"], 70)
        self.assertTrue(all(type(x) is int for x in io.meters().values()))

    def test_room_filter_rejects_rumble_and_keeps_speech_continuous(self):
        from home_voice import RoomFilter

        def output(hz, scale):
            f = RoomFilter()
            x = np.rint(scale * np.sin(2 * np.pi * hz * np.arange(16000) / 16000)).astype("<i2")
            chunks = [f.process(block.tobytes()) for block in np.split(x, 50)]
            self.assertTrue(all(len(frame) == 640 for frame in chunks))
            return np.frombuffer(b"".join(chunks), "<i2").astype(float)

        clean = output(925, 50)
        self.assertGreater(clean.std(), 1000)
        self.assertLess(output(52, 50).std(), clean.std() / 6)
        self.assertLess(np.max(np.abs(output(640, 30000))), 32000)
        self.assertFalse(output(0, 0).any())
        self.assertLess(max(abs(np.diff(clean)[319::320])), 1100)

    def test_response_gain_has_headroom_and_does_not_amplify_silence(self):
        from home_voice import reply_gain

        data = np.array([-32768, -16000, -3000, 0, 3000, 16000, 32767], dtype="<i2")
        raw = data.tobytes()
        self.assertEqual(reply_gain(raw, 0), raw)
        self.assertEqual(reply_gain(bytes(640), 12), bytes(640))
        for db in (3, 6, 8, 12):
            out = np.frombuffer(reply_gain(raw, db), "<i2").astype(int)
            self.assertTrue(np.all(np.diff(out) > 0))
            self.assertEqual(out[3], 0)
            self.assertLessEqual(max(abs(out)), 31000)
            self.assertAlmostEqual(out[4], 3000 * 10 ** (db / 20), delta=1)
            self.assertEqual(out[4], -out[2])
