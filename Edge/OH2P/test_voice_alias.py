"""Purely offline runtime vocabulary checks. Set OPEN_SPEAKER_BUILD to use local model assets."""

import os
import struct
import unittest
from pathlib import Path


class Vocabulary(unittest.TestCase):
    def setUp(self):
        folder = Path(os.environ.get("OPEN_SPEAKER_BUILD", "build")) / "assets/kws"
        if not (folder / "tokens.txt").is_file():
            self.skipTest("requires the pinned local vocabulary")
        from Edge.OH2P.voice_alias import token_list

        self.convert = lambda value: token_list(folder, value)

    def test_default_has_no_override(self):
        self.assertEqual(self.convert("小白小白、你好小白"), b"")

    def test_bounded_pronunciations(self):
        data = self.convert("星河星河、你好月亮、海豚海豚、小蓝小蓝")
        self.assertEqual(len(data), 261)
        self.assertEqual(data[0], 4)
        for i in range(4):
            n, *ids = struct.unpack_from("<B32H", data, 1 + i * 65)
            self.assertTrue(2 <= n <= 32 and all(3 <= k <= 262 for k in ids[:n]))
            self.assertEqual(ids[n:], [0] * (32 - n))

    def test_reserved_and_malformed(self):
        for name in [
            "小爱",
            "小爱同学",
            "结束对话",
            "小爱同学你好",
            "结束对话小白",
            "甲乙、丙丁、甲方、戊己、丙方",
            "",
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.convert(name)
