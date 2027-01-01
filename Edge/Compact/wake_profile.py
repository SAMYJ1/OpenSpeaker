"""Turn one to four local aliases into a replaceable decoder profile on a Mac."""

import argparse
import os
import struct
from itertools import pairwise
from pathlib import Path

import numpy as np
from compile_net import checked, session
from wakeword import DEFAULT_NAME, END, NATIVE, WAKE, keywords

MAGIC = b"OSKWS1\0\0"


def sequences(folder, names):
    table = {
        s: int(i)
        for s, i in (
            line.split() for line in checked(folder, "tokens.txt").read_text().splitlines()
        )
    }
    rows = []
    for row in keywords(folder, names).splitlines():
        if not row:
            continue
        *phones, label = row.split()
        seq = tuple(table[s] for s in phones)
        kind = NATIVE if label == "@NATIVE" else END if label == "@END" else WAKE
        if not 2 <= len(seq) <= 32 or not all(3 <= t < 263 for t in seq):
            raise ValueError("Each name must use 2 to 32 known speech tokens")
        rows.append((kind, seq))
    reserved = [s for kind, s in rows if kind != WAKE]
    for kind, s in rows:
        if kind != WAKE:
            continue
        if any(
            r[: len(s)] == s or any(s[j : j + len(r)] == r for j in range(len(s))) for r in reserved
        ):
            raise ValueError("Wake name overlaps a reserved phrase")
    return rows


def pairs_for(rows):
    first = {s[0] for _, s in rows}
    alphabet = {t for _, s in rows for t in s}
    # Two units of decoder history. Include starts following a partial
    # match, plus every neighbouring pair within the active phrases.
    contexts = {(-1, 0)} | {(prev, t) for prev in {0, *alphabet} for t in first}
    for _, s in rows:
        contexts.update(pairwise(s))
    return sorted(contexts)


def profile(folder, names):
    words = sequences(folder, names)
    pairs = pairs_for(words)
    model = session(checked(folder, "decoder.onnx"))
    embedding = model.run(None, {"y": np.asarray(pairs, dtype=np.int64)})[0]
    if embedding.shape != (len(pairs), 320) or not np.isfinite(embedding).all():
        raise ValueError("Unexpected decoder metadata")
    data = bytearray(struct.pack("<8sHH", MAGIC, len(words), len(pairs)))
    for flag, tokens in words:
        data.extend(struct.pack("<BB" + "H" * len(tokens), flag, len(tokens), *tokens))
    for (a, b), v in zip(pairs, embedding, strict=True):
        data.extend(struct.pack("<hh", a, b))
        data.extend(np.asarray(v, dtype="<f4").tobytes())
    return bytes(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--wake", default=DEFAULT_NAME)
    parser.add_argument("--out", required=True, type=Path)
    opt = parser.parse_args()
    os.umask(0o077)
    buf = profile(opt.model, opt.wake)
    with opt.out.open("xb") as f:
        f.write(buf)
    print("Voice profile:", len(buf), "bytes")
