"""Local control boundaries. Tests never open hardware."""

import unittest

from Edge.OH2P.usb_compare import Stop, Trial


class Compare(unittest.TestCase):
    def test_unsolicited_reply_must_fail_before_it_plays(self):
        r = Trial("echo", lambda *a: None)
        r.signal("reply")
        r.frames = 100
        with self.assertRaises(Stop) as ended:
            r.signal("reply")
        self.assertEqual(ended.exception.reason, "repeat")
        self.assertEqual(r.responses, 1)

    def test_a_real_followup_requires_a_full_quiet_window(self):
        r = Trial("echo", lambda *a: None)
        r.signal("reply")
        r.written = 1
        r.frames = 27
        r.last_output = 26
        r.check(0)
        self.assertFalse(r.follow)
        r.frames = 635
        r.check(0)
        self.assertTrue(r.follow)
        r.signal("reply")
        self.assertEqual(r.responses, 2)

    def test_digital_silence_is_a_stop_not_a_switch(self):
        r = Trial("mute", lambda *a: None)
        for flag, reason in [(2, "zero"), (1, "usb_mute"), (3, "fault")]:
            with self.assertRaises(Stop) as end:
                r.check(flag)
            self.assertEqual(end.exception.reason, reason)

    def test_second_prompt_must_actually_play_before_success(self):
        r = Trial("echo", lambda *a: None)
        r.signal("reply")
        r.frames = 300
        r.last_output = r.frames
        r.written = 189
        r.frames += 602
        r.check(0)
        self.assertTrue(r.follow)
        r.signal("reply")
        # The writer always polls the gate before enqueuing the first block.
        r.check(0)
        for _ in range(129):
            r.check(0)
            r.written += 1
            r.last_output = r.frames
            r.frames += 1
        r.frames += 69
        with self.assertRaises(Stop) as stop:
            r.check(0)
        self.assertEqual(stop.exception.reason, "pass")
        self.assertEqual(r.written, 318)
