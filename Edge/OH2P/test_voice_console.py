import unittest

from Edge.OH2P.voice_console import Operator
from Edge.OH2P.voice_host import STATUS, Indicator


class OperatorTests(unittest.TestCase):
    def test_manual_request_expires(self):
        ops = Operator()
        s = Indicator.decode(
            8, STATUS.pack(0, 1, 1, 0, 800, 1800, 620, 32000, 180, 0, 0, 0, 20, 0, 7, 2)
        )
        ops.update(s)
        for stale in [
            "arm 7 3 1",
            "arm 8 3 2",
            "arm 8 2 3",
            "arm 8 0 0",
            "arm 8 3 1 extra",
            "start",
        ]:
            self.assertIsNone(ops.choose(stale))
        self.assertEqual(ops.choose("arm 8 3 1"), (3, 1))
        self.assertIsNone(ops.choose("arm 8 3 1"))

    def test_always_show_mute_and_acoustic_reference(self):
        ops = Operator()
        s = Indicator.decode(
            4, STATUS.pack(0, 0, 0, 0, 300, 0, 80, 30700, 180, 0, 0, 0, 20, 0, 5, 0)
        )
        ops.update(s)
        m = Indicator.decode(5, STATUS.pack(0, 5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 5, 20, 5, 0))
        out = ops.update(m)
        self.assertEqual(out["why"], 5)
        self.assertEqual(out["peaks"], [300, 0, 80, 30700])
        self.assertIsNone(ops.choose("arm 5 2 0"))


class LocalNames(unittest.TestCase):
    def test_invalid_name_and_old_command_do_not_consume_approval(self):
        from Edge.OH2P.voice_console import request

        op = Operator()
        op.update(Indicator.decode(4, STATUS.pack(0, 1, 1, 1, 0, 0, 0, 0, 1, 0, 0, 0, 20, 0, 7, 0)))

        def encode(name):
            if name == "bad":
                raise ValueError
            return b"token"

        self.assertIsNone(request(op, "arm 4 2 1|bad", encode))
        self.assertIsNone(request(op, "arm 3 2 1|foo", encode))
        self.assertEqual(request(op, "arm 4 2 1|foo", encode), (2, 1, b"token"))
