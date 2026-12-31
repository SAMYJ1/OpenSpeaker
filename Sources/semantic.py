"""Small on-device Chinese sentence encoder and a learned turn-taking head."""

import ctypes as C
import json
import threading
import unicodedata
import zlib
from dataclasses import dataclass

import numpy as np
from session import BridgeError


@dataclass(frozen=True)
class Prediction:
    label: str
    confidence: float
    gap: float


FEATURES = 5120


def lexical_features(text):
    """Signed feature hashing. No stored vocabulary of commands or phrase lookups."""
    s = (
        "^"
        + "".join(c for c in unicodedata.normalize("NFKC", text[:128]).lower() if c.isalnum())
        + "$"
    )
    values = np.zeros(4096, np.float32)
    for n in (1, 2):
        for i in range(len(s) - n + 1):
            k = zlib.crc32(s[i : i + n].encode())
            values[k % len(values)] += 1 if k < 0x80000000 else -1
    return values / max(np.linalg.norm(values), 1e-7)


class Encoder:
    def __init__(self, lib, assets):
        self.lib = lib
        self.lock = threading.Lock()
        self.vocab = {v: i for i, v in enumerate((assets / "vocab.txt").read_text().splitlines())}
        lib.mb_encoder_new.argtypes = [C.c_char_p]
        lib.mb_encoder_new.restype = C.c_void_p
        lib.mb_encoder_free.argtypes = [C.c_void_p]
        lib.mb_encoder_free.restype = None
        lib.mb_encode.argtypes = [C.c_void_p, C.c_void_p, C.c_int, C.c_void_p, C.c_int]
        lib.mb_encode.restype = C.c_int
        self.handle = lib.mb_encoder_new(str(assets / "model_int8.onnx").encode())
        if not self.handle:
            raise BridgeError("本地语义模型未能加载。")

    def close(self):
        with self.lock:
            if self.handle:
                self.lib.mb_encoder_free(self.handle)
                self.handle = None

    def pieces(self, word):
        offset = 0
        while offset < len(word):
            for end in range(len(word), offset, -1):
                part = ("##" if offset else "") + word[offset:end]
                if part in self.vocab:
                    yield self.vocab[part]
                    offset = end
                    break
            else:
                yield self.vocab["[UNK]"]
                return

    def tokens(self, text):
        # BERT splits CJK characters. Use the model's WordPiece vocabulary
        # for Latin words and numbers. Spoken inputs usually lack punctuation.
        buf = ""
        ids = [self.vocab["[CLS]"]]
        for char in unicodedata.normalize("NFKC", text[:256]).lower() + " ":
            if char.isascii() and char.isalnum():
                buf += char
                continue
            if buf:
                ids.extend(self.pieces(buf))
                buf = ""
            if not char.isspace() and unicodedata.category(char)[0] not in "PZC":
                ids.append(self.vocab.get(char, self.vocab["[UNK]"]))
        if len(ids) == 1:
            ids.append(self.vocab["[UNK]"])
        return np.asarray(ids[:127] + [self.vocab["[SEP]"]], dtype=np.int64)

    def vector(self, text):
        ids = self.tokens(text)
        data = np.empty((2, 512), np.float32)
        with self.lock:
            if not self.handle or not self.lib.mb_encode(
                self.handle, ids.ctypes.data, ids.size, data.ctypes.data, data.size
            ):
                raise BridgeError("语义判断未能完成。")
        if not np.isfinite(data).all():
            raise BridgeError("语义判断结果无效。")
        data /= np.maximum(np.linalg.norm(data, axis=1, keepdims=True), 1e-7)
        data[0] *= 0.4
        return np.concatenate((data.flatten(), lexical_features(text)))


class TurnModel:
    def __init__(self, lib, assets):
        data = json.loads((assets / "turn-head.json").read_text())
        self.labels = tuple(data["labels"])
        self.bias = np.asarray(data["bias"], np.float32)
        self.w = np.asarray(data["weights"], np.float32)
        if (
            self.w.shape != (FEATURES, len(self.labels))
            or self.bias.shape != (len(self.labels),)
            or set(self.labels) != {"keep", "pause", "change", "later", "question", "fragment"}
        ):
            raise BridgeError("语义模型版本不匹配。")
        self.encoder = Encoder(lib, assets)

    def predict(self, text):
        scores = self.encoder.vector(text) @ self.w + self.bias
        probs = np.exp(scores - scores.max())
        probs /= probs.sum()
        first, second = np.argsort(-probs)[:2]
        return Prediction(
            self.labels[first], float(probs[first]), float(probs[first] - probs[second])
        )

    def close(self):
        self.encoder.close()
