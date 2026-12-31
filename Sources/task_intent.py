"""Small, local Chinese command grammar. A model's answer never invokes an operation."""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Intent:
    op: str
    text: str = ""
    number: int = 0


def norm(text):
    s = unicodedata.normalize("NFKC", text)
    s = re.sub(r"<\|[^>]{0,40}\|>", "", s).strip()
    s = re.sub(
        r"(?i)^(?:(?:小[白柏]小[白柏]|你好小[白柏]|ok|好的|好吧|嗯|那个|麻烦你|麻烦|能不能|可以|请你|请|帮我|给我|我想|我想要|你再|你先|你能|你|一下|现在)[，,、。\s]*)+",
        "",
        s,
    )
    return s.strip(" \n。？！?!.，,、:：")


NUM = r"[一二两三四五六七八九十零〇\d]+"
NUMBER = re.compile(
    r"(?:第\s*("
    + NUM
    + r")\s*(?:个|项|条|号)?|(?:任务|编号)\s*("
    + NUM
    + r")\s*号?|("
    + NUM
    + r")\s*号(?:任务)?)"
)


def number(text):
    m = NUMBER.search(text)
    if not m:
        return 0
    n = next(v for v in m.groups() if v)
    if n.isdecimal():
        return int(n) if 0 < int(n) < 1000 else -1
    n = n.replace("两", "二").replace("〇", "零")
    chars = "零一二三四五六七八九"
    if n in chars and len(n) == 1:
        return chars.index(n) or -1
    if re.fullmatch("[一二三四五六七八九]?十[一二三四五六七八九]?", n):
        a, b = n.split("十")
        return 10 * (chars.index(a) if a else 1) + (chars.index(b) if b else 0)
    return -1


def intent(text, pending=False):
    s = norm(text)
    z = re.sub(r"[\s,，、。！!?？：:]+", "", s)
    if not z:
        return None
    if re.fullmatch(
        r"(?:请|查|看|说|查下|说说|看下)?(?:第"
        + NUM
        + r"(?:个|项|条|号)?|"
        + NUM
        + r"号)(?:呢|怎么样|任务|如何)?",
        z,
    ):
        return Intent("status", number=number(z))
    if re.search(
        "(?:各个|哪些任务|几个任务|所有任务|都在|分别|全部任务|所有的任务|这些任务|它们|分别).*(?:进展|进度|做什么|怎么样|干什么|到哪)",
        z,
    ):
        return Intent("summary")
    if z in (
        "取消",
        "算了",
        "不用了",
        "取消提交",
        "取消追加",
        "取消新建",
        "不要了",
        "不确认",
        "不提交",
        "取消操作",
    ):
        return Intent("cancel") if pending else None
    if re.fullmatch("(?:确认|确定)(?:新建|创建|提交|追加|补充|发送|执行|排队)?", z):
        if re.search("新建|创建", z):
            return Intent("confirm_new")
        if re.search("追加|补充|排队", z):
            return Intent("confirm_append")
        return Intent("confirm") if pending else None
    if pending and z in ("是", "好的", "对", "好"):
        return Intent("confirm")
    if re.match(r"^(?:不要|别|不想|不用|取消|禁止|如何|怎么|能否|是不是|什么叫|什么是|为什么)", s):
        return None
    lead = r"^(?:(?:请|另外|再|开始|单独|单独再|另外再|在|用|让|交给|让你|帮我|需要你|给我|一个|[Cc]odex|[Cc]ode ?[Xx]|[Cc]ode|代码助手)[\s，,、]*)*"
    new = re.match(
        lead
        + r"(?:新建|建立|新开|新增|创建|发起|开|新创建|启动|安排|开设|新加)(?:一下)?(?:一|1)?(?:个|条|项|份)?(?:新的?|独立的?)?(?:\s*[Cc]odex\s*)?(?:开发|测试|代码)?任务(?:给[Cc]odex)?(?:[,:，。 ]*(?:内容是|要求是|内容为|叫做|名为|请它|让它|让他|是|如下))?[,:，。\s]*",
        s,
    )
    if new:
        body = s[new.end() :].lstrip(" ,，、:：。")
        if body in ("怎么做", "怎么弄", "有什么用", "要多少钱", "可以吗"):
            return None
        return Intent("new", body)
    if (
        re.match(
            r"^(?:查看|看看|查询|说说|介绍|讲讲|检查|了解|找找|列出|显示|汇报|播报|报告|查一下|看一下)",
            s,
        )
        and re.search("怎么|如何", s)
        and "任务" not in s
    ):
        return None
    append = re.search(
        r"(?:再加|追加|补充|增加|加上|加一条|加一个|增添|追[加佳]|加个|加条|补一条|再补|添加)(?:一下)?(?:一|1)?(?:个|项|条|点|份|句)?(?:新的?)?(?:任务要求|要求|需求|说明|条件|指令|消息|意见|内容)?(?:是|为|让他|让它|如下)?[ ,，:：。]*",
        s,
    )
    if append:
        prefix = s[: append.start()]
        if re.search(
            r"(?:不要|不用|怎么|如何|不需要|不能|不想|不准|别|撤回|举例|为什么|能否)", prefix
        ):
            return None
        addressed = bool(
            re.search(
                "任务|刚才|上个|上一个|第.|那个|这一?个|它|进行中|正在|当前|给他|这条|[Cc]odex|[0-9]号",
                prefix,
            )
        )
        if (
            addressed
            or re.fullmatch(r"(?:再|给|向|继续)?", prefix)
            and re.match("(?:再)?(?:追加|补充|再补一条|再加一条要求|再加一个要求)", s)
        ):
            body = s[append.end() :].lstrip(" ,、，。:：")
            if body and re.match(r"^(?:给|到|至|向)(?:第.+?个)?任务", body):
                return Intent("append", "", -1)
            return Intent("append", body, number(prefix))
    if re.search(
        "(?:运行|执行|在跑|进行|任务|进展|进度|结果|做完|做到哪|刚才那个|还要多久|跑完|卡住|做得怎么样|[Cc]odex)",
        s,
    ):
        if re.search(
            "最近.*任务|历史任务|上次.*任务|刚才.*建的任务|已完成.*任务|结束了.*任务|任务历史", z
        ) and not re.search("怎么样|进展|进度|如何|做完|排队", z):
            return Intent("recent")
        if re.search(
            "任务列表|任务清单|在跑什么|在忙什么|在做什么任务|哪些任务|哪个任务在|几个任务|什么任务在|什么任务|哪些在执行|有什么.*任务|列.*任务|有多少.*任务|正在.*任务|在跑的任务|执行中的任务|运行中的任务|所有任务|任务有哪些|还有什么任务|什么.*在跑|哪些.*在跑|有哪些在运行",
            z,
        ) and not number(z):
            return Intent("list")
        if re.search(
            "第.|进展|进度|怎么样|如何了|状态|到哪|如何|详情|还在跑|完成|做完|跑完|多久|卡住|结果|结束了|剩下|排队|刚才那个",
            z,
        ) or number(z):
            return Intent("status", number=number(z))
        if re.search(r"^(?:查|看|检查|报|汇报|播报|[Cc]odex|任务|当前任务|查询).*任务", z) or z in (
            "任务",
            "在跑吗",
            "正在运行",
            "正在执行",
        ):
            return Intent("list")
    if re.search("^(?:查|看|列).*(?:有哪些|有几个).*(?:运行|执行)", z):
        return Intent("list")
    return None
