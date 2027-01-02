"""Narrow offline answers for the local speech mode. Never execute a spoken expression."""

import re
import unicodedata
from datetime import datetime

from pypinyin import lazy_pinyin

_DIGITS = "零一二三四五六七八九"
_VALUE = r"(?:[0-9]{1,4}|[零〇一二两三四五六七八九十百千]{1,9})"
_CALC = re.compile(
    rf"({_VALUE})(加上?|减去?|乘以?|除以|[+×*/÷－−-])({_VALUE})"
    r"(?:等于|是|有)?(?:几|多少|什么)?(?:请?(?:只|直接)?(?:说|回答|告诉我)(?:数字|结果|答案))?"
)
_REPO = re.compile(
    r"(?i)(?<![a-z])g\s*(?:h|hub|it\s*t?ub)(?![a-z])(?=[ 上的里中面]{0,5}(?:仓库|代码库))"
)


def normalize_repository(text):
    return _REPO.sub("GitHub", text)


def unclear_repository(text):
    """Ask which provider was meant, without inventing a service or opening a task."""
    s = unicodedata.normalize("NFKC", text).casefold()
    s = re.sub(r"[\s，,、。！!?？]", "", s)
    return bool(
        "github" not in s
        and re.fullmatch(
            r"(?:请你?|帮我|麻烦你?){0,3}(?:核对|查看|查询|列出|查一下|看看)(?:一下)?"
            r"我(?:的|名下的?|在)[a-z一-鿿]{0,10}(?:仓库|代码库)(?:清单|列表)",
            s,
        )
    )


def cardinal(n):
    if n < 0:
        return "负" + cardinal(-n)
    if n < 10:
        return _DIGITS[n]
    out = ""
    for base, suffix in ((10000, "万"), (1000, "千"), (100, "百"), (10, "十"), (1, "")):
        q, n = divmod(n, base)
        if q:
            if base != 10 or q != 1 or out:
                out += cardinal(q)
            out += suffix
            if 0 < n < base // 10:
                out += "零"
    return out


def _small(token):
    if token.isdecimal():
        return int(token)
    token = token.replace("两", "二").replace("〇", "零")
    if token == "零":
        return 0
    n = 0
    digit = 0
    for ch in token:
        if ch in _DIGITS:
            digit = _DIGITS.index(ch)
        else:
            n += (digit or 1) * {"十": 10, "百": 100, "千": 1000}[ch]
            digit = 0
    n += digit
    return n if n <= 9999 and cardinal(n) == token else None


def direct_answer(text, at=None):
    """Only complete, unambiguous time or one-operation integer queries."""
    if not text or len(text) > 72:
        return None
    s = re.sub(r"[\s，,。？！!?]+", "", unicodedata.normalize("NFKC", text))
    s = re.sub(r"^(?:请问|请你?|帮我|你|麻烦|告诉我|算一下|算一算|算算){0,4}", "", s)
    # Correct the modifier only in a numeric answer format request, never
    # the operands, operator or words of an open-ended question.
    modifier = re.search(r"请([一-鿿])回答(?:数字|结果|答案)$", s)
    if modifier and lazy_pinyin(modifier[1]) == ["zhi"]:
        s = s[: modifier.start(1)] + "只" + s[modifier.end(1) :]
    at = at or datetime.now()
    if s in (
        "几点",
        "几点了",
        "现在几点",
        "现在几点了",
        "现在是什么时间",
        "现在时间",
        "现在的时间",
        "报时",
    ):
        return f"{cardinal(at.hour)}点" + (
            f"{'零' if at.minute < 10 else ''}{cardinal(at.minute)}分。" if at.minute else "整。"
        )
    if s in ("今天星期几", "今天是星期几", "今天周几", "今天是周几", "星期几", "今天礼拜几"):
        return "星期" + "一二三四五六日"[at.weekday()] + "。"
    if s in ("今天几号", "今天是几号", "今天几月几号", "今天是几月几号", "今天的日期"):
        return f"{cardinal(at.month)}月{cardinal(at.day)}日。"
    m = _CALC.fullmatch(s)
    if not m:
        return None
    a, b = _small(m[1]), _small(m[3])
    if a is None or b is None:
        return None
    op = m[2]
    if op in ("+", "加", "加上"):
        answer = a + b
    elif op in ("-", "−", "减", "减去"):
        answer = a - b
    elif op in ("×", "*", "乘", "乘以"):
        answer = a * b
    elif b and a % b == 0:
        answer = a // b
    else:
        return None
    return cardinal(answer) + "。"
