"""Fit a small linear head on frozen contextual sentence vectors, entirely offline."""

import argparse
import ctypes as C
import json
from pathlib import Path

import numpy as np
from semantic import Encoder

BASE = Path(__file__).parent


def load(path):
    items = {}
    for raw in path.read_text(encoding="utf8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("["):
            label = line[1:-1]
        else:
            if line in items:
                raise ValueError("Duplicate training item")
            items[line] = label
    return items


def train(assets):
    data = load(BASE / "turns.txt")
    labels = sorted(set(data.values()))
    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    folder = assets / "intent"
    model = Encoder(lib, folder)
    try:
        embeddings = np.stack([model.vector(x) for x in data]).astype("float64")
    finally:
        model.close()
    y = np.eye(len(labels))[[labels.index(v) for v in data.values()]]
    # Centering the features leaves the intercept unregularized. Solve ridge
    # regression in the smaller, sample-sized space. Keep only the projection.
    center = np.mean(embeddings, axis=0)
    x = embeddings - center
    coefficients = x.T @ np.linalg.solve(x @ x.T + 0.45 * np.eye(len(data)), y - y.mean(axis=0))
    b = y.mean(axis=0) - center @ coefficients
    result = {
        "labels": labels,
        "weights": (coefficients * 13).round(6).tolist(),
        "bias": (b * 13).round(6).tolist(),
    }
    (folder / "turn-head.json").write_text(json.dumps(result, separators=(",", ":")))
    print("Fitted", len(labels), "classes from", len(data), "training utterances")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("assets", type=Path)
    train(parser.parse_args().assets.resolve())
