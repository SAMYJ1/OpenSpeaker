"""Conservative format check for known, locally verified SquashFS lab files.

Accept the single-block XZ streams emitted for this target. A less familiar
encoding fails the check even if another decoder might be able to use it.
This is not a signature verifier or a device compatibility test.
"""

import lzma
import struct
from collections import Counter

BLOCK = 128 * 1024
MAGIC = b"\xfd7zXZ\x00"


def require(ok):
    if not ok:
        raise ValueError("Expected 128 KiB SquashFS with plain LZMA2 and CRC32")


def plain_stream(blob, offset):
    """Read exactly one bounded stream and reject filters before LZMA2."""
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=4 * 1024 * 1024)
    piece = blob[offset : offset + 2 * BLOCK]
    try:
        data = decoder.decompress(piece, max_length=BLOCK + 1)
    except lzma.LZMAError as error:
        raise ValueError("Invalid XZ data") from error
    require(decoder.eof and decoder.check == lzma.CHECK_CRC32 and 0 < len(data) <= BLOCK)
    consumed = len(piece) - len(decoder.unused_data)
    # liblzma has checked the stream header, block, index and footer. The
    # footer points back to an index containing exactly one block here.
    index = 4 * (struct.unpack_from("<I", piece, consumed - 8)[0] + 1)
    at = consumed - 12 - index
    require(at > 12 and piece[at : at + 2] == b"\x00\x01")
    # Skip the optional compressed and uncompressed size fields.
    # The low six bits must describe exactly one filter and no reserved flags.
    flags = piece[13]
    require(flags & 0x3F == 0)
    pos = 14
    limit = 12 + (piece[12] + 1) * 4 - 4
    require(14 < limit < at)
    for bit in (0x40, 0x80):
        if flags & bit:
            while pos < limit and piece[pos] & 0x80:
                pos += 1
            pos += 1
    require(pos + 3 <= limit and piece[pos : pos + 2] == b"\x21\x01")
    prop = piece[pos + 2]
    require(prop <= 10)
    dictionary = (2 | (prop & 1)) << (prop // 2 + 11)
    return consumed, len(data), dictionary


def inspect_plain(blob):
    require(96 <= len(blob) <= 40 * 1024 * 1024 and blob[:4] == b"hsqs")
    require(struct.unpack_from("<I", blob, 12)[0] == BLOCK)
    require(struct.unpack_from("<2H", blob, 20) == (4, 17))
    require(struct.unpack_from("<2H", blob, 28) == (4, 0))
    used = struct.unpack_from("<Q", blob, 40)[0]
    require(96 < used <= len(blob))
    if struct.unpack_from("<H", blob, 24)[0] & (1 << 10):
        # Allow the known uncompressed XZ options record only.
        require(used >= 110)
        size, dictionary = struct.unpack_from("<HI", blob, 96)
        require(size in (0x8008, 0x800C) and dictionary == BLOCK)
    position = 96
    counts = Counter()
    expanded = 0
    while (position := blob.find(MAGIC, position, used)) != -1:
        consumed, length, dictionary = plain_stream(blob, position)
        counts[dictionary] += 1
        expanded += length
        position += consumed
        require(position <= used and expanded <= 256 * 1024 * 1024)
    require(counts[BLOCK] > 0 and set(counts) <= {BLOCK, 8192})
    return {
        "block_bytes": BLOCK,
        "lzma2_only_streams": sum(counts.values()),
        "data_dictionary_bytes": BLOCK,
        "bcj_filters_required": False,
    }
