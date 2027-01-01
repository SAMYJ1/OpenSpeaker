"""Synthetic XZ bodies. No manufacturer files or external programs are required."""

import lzma
import struct
import unittest

from plain_xz import BLOCK, inspect_plain


def fragment(kind=None, *, dictionary=BLOCK, check=lzma.CHECK_CRC32, length=BLOCK):
    filters = [] if kind is None else [{"id": kind}]
    filters.append({"id": lzma.FILTER_LZMA2, "dict_size": dictionary})
    return lzma.compress(b"z" * length, format=lzma.FORMAT_XZ, check=check, filters=filters)


def sample(body, *, block=BLOCK, option=None):
    raw = bytearray(96)
    raw[:4] = b"hsqs"
    struct.pack_into("<I", raw, 12, block)
    struct.pack_into("<2H", raw, 20, 4, block.bit_length() - 1)
    struct.pack_into("<2H", raw, 28, 4, 0)
    if option is not None:
        struct.pack_into("<H", raw, 24, 1 << 10)
        raw.extend(struct.pack("<HII", 0x8008, option, 0))
    raw.extend(body)
    struct.pack_into("<Q", raw, 40, len(raw))
    return bytes(raw)


class PlainXZ(unittest.TestCase):
    def test_regular_and_fragment_dictionaries(self):
        info = inspect_plain(
            sample(fragment() + fragment(dictionary=8192, length=8192), option=BLOCK)
        )
        self.assertEqual(info["lzma2_only_streams"], 2)
        self.assertEqual(info["block_bytes"], BLOCK)
        self.assertFalse(info["bcj_filters_required"])

    def test_filters_are_rejected_even_after_a_plain_stream(self):
        for f in (lzma.FILTER_ARM, lzma.FILTER_ARMTHUMB, lzma.FILTER_X86):
            with self.subTest(filter=f), self.assertRaises(ValueError):
                inspect_plain(sample(fragment() + fragment(f)))

    def test_truncation_wrong_block_dictionary_and_check(self):
        ok = fragment()
        for case in (
            sample(ok[:-3]),
            sample(ok, block=2 * BLOCK),
            sample(ok, option=2 * BLOCK),
            sample(fragment(dictionary=2 * BLOCK)),
            sample(fragment(check=lzma.CHECK_CRC64)),
            sample(fragment(length=BLOCK + 1)),
            sample(b"no XZ here"),
            sample(ok)[:55],
        ):
            with self.assertRaises(ValueError):
                inspect_plain(case)

    def test_ignores_data_after_filesystem_end(self):
        self.assertEqual(
            inspect_plain(sample(fragment()) + fragment(lzma.FILTER_ARM))["lzma2_only_streams"], 1
        )
