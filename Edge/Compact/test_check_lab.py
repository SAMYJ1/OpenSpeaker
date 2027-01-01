"""No firmware, network, device or external tools required."""

import random
import tempfile
import unittest
from pathlib import Path

from check_lab import (
    BUDGET,
    PRESET,
    SERVICE,
    START,
    compare,
    read_verified,
    sha,
    tail_report,
)


class TestComparison(unittest.TestCase):
    def setUp(self):
        def regular(b, mode="755"):
            return "R", 1, mode, 0, 0, len(b), sha(b), 0

        self.stock = {"/": ("D", 1, "755", 0, 0), "original": regular(b"unaltered")}
        self.service = b"declaration"
        self.files = {
            **self.stock,
            SERVICE: regular(self.service),
            START: ("S", 1, "777", 0, 0, "../init.d/openspeaker-check"),
            "opt": ("D", 1, "755", 0, 0),
            PRESET: ("D", 1, "755", 0, 0),
            PRESET + "/bin": ("D", 1, "755", 0, 0),
            PRESET + "/bin/audio-trial": regular(b"trial"),
            PRESET + "/pair": ("D", 1, "700", 0, 0),
            PRESET + "/trial": ("D", 1, "700", 0, 0),
            PRESET + "/pair/space-reserve": regular(random.Random(723410).randbytes(BUDGET), "600"),
        }

    def test_allowlist(self):
        report = compare(self.stock, self.files, 1, self.service)
        self.assertEqual((report["type"], report["changed"], report["added"]), ("status", 0, 9))
        for name, value in (
            ("original", self.files[SERVICE]),
            (PRESET + "/trial/permit.json", self.files[SERVICE]),
            (PRESET + "/bin", ("D", 1, "777", 0, 0)),
            (PRESET + "/pair/space-reserve", ("R", 1, "600", 0, 0, 9, sha(b"arbitrary"), 0)),
            (START, ("S", 1, "777", 0, 0, "../different")),
            (SERVICE, self.stock["original"]),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                compare(self.stock, {**self.files, name: value}, 1, self.service)

    def test_intersection_is_not_free_space(self):
        image = b"root\xff\xffabc\xff"
        for size, count in ((3, 0), (6, 0), (7, 1), (9, 3), (10, 3)):
            result = tail_report(image, 4, size)
            self.assertEqual(result["non_ff_in_candidate_range_after_stock"], count)
            self.assertEqual(result["non_ff_after_stock"], 3)
            self.assertEqual(result["capacity_margin_bytes"], len(image) - size)
        with self.assertRaises(ValueError):
            tail_report(image, 4, 11)

    def test_regular_files_and_expected_digest(self):
        with tempfile.TemporaryDirectory() as f:
            source = Path(f) / "example"
            content = bytes(4096)
            source.write_bytes(content)
            alias = Path(f) / "alias"
            alias.symlink_to(source)
            self.assertEqual(read_verified(source, sha(content)), content)
            for path, expected in (
                (source, "0" * 64),
                (alias, sha(content)),
                (Path(f), sha(content)),
            ):
                with self.assertRaises(ValueError):
                    read_verified(path, expected)
            with self.assertRaises(ValueError):
                read_verified(source, sha(content), original=True)


if __name__ == "__main__":
    unittest.main()
