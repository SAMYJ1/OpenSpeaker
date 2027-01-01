"""Convert local names to a fixed-size token list. No model weights on the wire."""

import hashlib
import struct

from wakeword import DEFAULT_NAME, keywords

TOKEN_SHA = "2d3f32311f9b692b964da3c90e830258d3e78e013cb0c992dbfb15cd5a1a71b0"


def token_list(folder, names):
    path = folder / "tokens.txt"
    if hashlib.sha256(path.read_bytes()).hexdigest() != TOKEN_SHA:
        raise ValueError("发音词典版本不匹配")
    text = keywords(folder, names)
    if text == keywords(folder, DEFAULT_NAME):
        return b""
    table = {token: int(n) for token, n in (line.split() for line in path.read_text().splitlines())}
    rows = []
    for line in text.splitlines():
        *phones, kind = line.split()
        if not kind.startswith("@WAKE"):
            continue
        ids = [table[key] for key in phones]
        if not 2 <= len(ids) <= 32 or not all(3 <= n < 263 for n in ids):
            raise ValueError("每个称呼需要 2 至 32 个发音单元")
        rows.append((bytes([len(ids)]) + struct.pack("<" + "H" * len(ids), *ids)).ljust(65, b"\0"))
    if not 1 <= len(rows) <= 4:
        raise ValueError("请填入一到四个有效称呼")
    return (bytes([len(rows)]) + b"".join(rows)).ljust(261, b"\0")
