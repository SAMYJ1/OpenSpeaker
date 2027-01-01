"""Local-only name conversion and keyword inference."""

import ctypes as C
import re
from functools import lru_cache
from pathlib import Path

from pypinyin import Style, lazy_pinyin

WAKE = 2
END = 4
NATIVE = 8
VOICE = 1
DEFAULT_NAME = "小白小白、你好小白"
DEFAULT_STOP = "结束对话"
STOCK_WAKE = "小爱同学"


def clean_name(name):
    name = " ".join(name.strip().split())
    if not re.fullmatch("[a-zA-Z ]{3,24}|[\u3400-\u9fff]{2,10}", name):
        raise ValueError("请输入 2–10 个汉字，或英文单词。")
    return name


@lru_cache(maxsize=16)
def phones(assets, name):
    name = clean_name(name)
    folder = Path(assets)
    if name.isascii():
        words = name.upper().split()
        lex = {}
        with (folder / "en.phone").open(encoding="utf8") as stream:
            for line in stream:
                item = line.strip().split()
                if len(item) > 1 and item[0] in words:
                    lex.setdefault(item[0], item[1:])
                if len(lex) == len(set(words)):
                    break
        unknown = [x for x in words if x not in lex]
        if unknown:
            raise ValueError("英文词典中没有 " + unknown[0] + "，请换一个称呼。")
        seq = [phone for word in words for phone in lex[word]]
    else:
        seq = []
        for p in lazy_pinyin(name, style=Style.TONE, strict=False, neutral_tone_with_five=False):
            onset = re.match(r"zh|ch|sh|[bpmfdtnlgkhjqxrzcsyw]", p)
            if onset and len(onset[0]) < len(p):
                seq.extend([onset[0], p[len(onset[0]) :]])
            else:
                seq.append(p)
    valid = {
        line.split()[0] for line in (folder / "tokens.txt").read_text().splitlines() if line.strip()
    }
    if not seq or any(tok not in valid for tok in seq):
        raise ValueError("这个读音暂不支持，请试试其他名字。")
    return " ".join(seq)


def aliases(value):
    terms = [clean_name(x) for x in re.split(r"[,，、/;；]", value) if x.strip()]
    if not 1 <= len(terms) <= 4:
        raise ValueError("请填写 1 到 4 个称呼，用顿号或逗号隔开。")
    return terms


def keywords(folder, word):
    native = phones(folder, STOCK_WAKE)
    end = phones(folder, DEFAULT_STOP)
    reserved = {native, end, phones(folder, "小爱")}
    seen = set()
    entries = []
    for alias in aliases(word):
        sequence = phones(folder, alias)
        if sequence in reserved or any(
            (" " + control + " ").startswith(" " + sequence + " ")
            or (" " + control + " ") in (" " + sequence + " ")
            for control in (native, end)
        ):
            raise ValueError("此称呼与小爱或退出口令冲突，请换一个。")
        if sequence in seen:
            continue
        seen.add(sequence)
        entries.append(f"{sequence} @WAKE{len(entries)}")
    return "\n".join([*entries, f"{end} @END", f"{native} @NATIVE", ""])


class Detector:
    def __init__(self, lib, folder, name, boost=1.65, threshold=0.26):
        self.lib = lib
        self.obj = None
        lib.mb_detector_new.argtypes = [C.c_char_p, C.c_char_p, C.c_float, C.c_float]
        lib.mb_detector_new.restype = C.c_void_p
        for fn in (lib.mb_reset, lib.mb_detector_free):
            fn.argtypes = [C.c_void_p]
            fn.restype = None
        lib.mb_detect.argtypes = [C.c_void_p, C.c_char_p, C.c_int, C.c_int]
        lib.mb_detect.restype = C.c_int
        terms = keywords(folder, name)
        self.obj = lib.mb_detector_new(str(folder).encode(), terms.encode(), boost, threshold)
        if not self.obj:
            raise RuntimeError("未能加载本地语音模型。")

    def push(self, pcm, kws=True):
        r = self.lib.mb_detect(self.obj, pcm, len(pcm) // 2, int(kws))
        if r < 0:
            raise RuntimeError("关键词检测中断。")
        return r

    def in_call(self, pcm):
        # Also detect exit and the stock assistant at a second time offset.
        return self.push(pcm, kws=2)

    def activity(self, pcm):
        # While the original speaker holds the floor, do not build up a
        # partial custom name or send any audio to a voice service.
        return self.push(pcm, kws=False)

    def reset(self):
        self.lib.mb_reset(self.obj)

    def close(self):
        if self.obj:
            self.lib.mb_detector_free(self.obj)
            self.obj = None
