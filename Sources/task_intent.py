"""Small, local Chinese command grammar. A model's answer never invokes an operation."""

import re
import unicodedata
from dataclasses import dataclass

from pypinyin import lazy_pinyin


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
    if z in (
        "清除任务编号",
        "忘记任务编号",
        "忘记上次任务",
        "清空任务编号",
        "忘记上次的编号",
    ):
        return Intent("forget")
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
        "(?:各个|哪些任务|几个任务|所有任务|都在|分别|全部任务|所有的任务|这些任务|它们).*(?:进展|进度|做什么|怎么样|干什么|到哪)",
        z,
    ) and re.search("任务|进展|进度|执行|在跑|[Cc]odex", z):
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
    if re.match(
        r"^(?:不要|别|不想|不用|取消|禁止|如何|怎么|能否|是不是|什么叫|什么是|为什么)",
        s,
    ):
        return None
    lead = r"^(?:(?:请|另外|再|开始|单独|单独再|另外再|在|用|让|交给|让你|帮我|需要你|给我|一个|[Cc]odex|[Cc]ode ?[Xx]|[Cc]ode|代码助手)[\s，,、]*)*"
    # Mandarin transcription can substitute homophones for the opening verb.
    # Repair only the leading verb of a draft with a task classifier or
    # explicit punctuation. Speech transcripts often omit the comma.
    # No phonetic matching for confirmations, targets, negations or the body.
    if (
        s[:2] != "新建"
        and re.match(
            r"^[\u3400-\u9fff]{2}(?:(?:一|1)(?:个|条|项)任务|(?:个|条|项)?任务(?:[,:。\s]|$))",
            s,
        )
        and lazy_pinyin(s[:2]) == ["xin", "jian"]
    ):
        s = "新建" + s[2:]
    new = re.match(
        lead
        + r"(?:新建|建立|新开|新增|创建|发起|开|新创建|启动|安排|开设|新加)(?:一下)?(?:一|1)?(?:个|条|项|份)?(?:新的?|独立的?)?(?:\s*[Cc]odex\s*)?(?:开发|测试|代码)?任务(?:给[Cc]odex)?(?:[,:，。 ]*(?:内容是|要求是|内容为|叫做|名为|请它|让它|让他|是|如下))?[,:，。\s]*",
        s,
    )
    if new:
        body = s[new.end() :].lstrip(" ,，、:：。")
        if re.fullmatch(
            r"的?(?:进度|进展|状态|结果)(?:怎么样了?|如何了?|到哪了?|呢|是什么)?", body
        ):
            return Intent("status")
        if re.fullmatch(r"(?:是什么|什么)(?:意思|含义|功能)?", body):
            return None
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
            r"(?:不要|不用|怎么|如何|不需要|不能|不想|不准|别|撤回|举例|为什么|能否)",
            prefix,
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
    # A remembered task must not swallow an unrelated "刚才那个数字" or a maths result.
    if (
        not re.search("任务|会话|进度|进展|在跑|执行|[Cc]odex", z)
        and re.search("刚才那个|还要多久|结果|跑完|卡住|做到哪|做完", z)
        and not re.fullmatch(
            r"(?:那|说说|查下|看看|第"
            + NUM
            + r"个|刚才那个|它|这个|上一个|现在|的)*(?:还要多久|结果|跑完|卡住|做到哪|做完|刚才那个)(?:怎么样|如何|呢|没有|了吗|了|到哪一步|出来了|出来了吗|是什么|吗)?",
            z,
        )
    ):
        return None
    if re.search(
        "(?:运行|执行|在跑|进行|任务|进展|进度|结果|做完|做到哪|刚才那个|还要多久|跑完|卡住|做得怎么样|[Cc]odex)",
        s,
    ):
        if re.search(
            "最近.*任务|历史任务|上次.*任务|刚才.*建的任务|已完成.*任务|结束了.*任务|任务历史",
            z,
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


def task_followup(text, has_reference):
    """Disambiguate a short Chinese follow-up. This function can only produce read intents."""
    if not has_reference:
        return None
    s = norm(text)
    z = re.sub(r"[\s,，、。！!?？：:]+", "", s)
    if not z or len(z) > 42:
        return None
    if re.search(
        r"创建|新建|追加|确认|取消|删除|改成|修改|发给|不要|别看|不查|别查|不需要|跳过",
        z,
    ):
        return None
    z = re.sub(
        r"(?:进站|近战|进账|进帐|紧张|竞展|近展|进占)(?=怎么|咋样|如何|怎样|到了|呢|$)",
        "进展",
        z,
    )
    n = number(z)
    # Bare references ("那第二个呢") are unambiguous only with a recently read list.
    if n and (
        re.search(r"进[展度]|任务|会话", z)
        or re.fullmatch(
            r"(?:那|再|刚才|上次|说说|看看|查下|问|说|这|现在)*(?:第"
            + NUM
            + r"(?:个|条|项|号)?|"
            + NUM
            + r"号)(?:的|现在|之前|目前|情况|进展)*(?:怎么样|如何|怎样|情况|到哪|做完|跑完|结果|状态|呢|完成了|在干嘛|在做什么)(?:了|吗|呢|呀|啊)?",
            z,
        )
    ):
        return Intent("status", number=n)
    if re.fullmatch(
        r"(?:那|这个|它|刚才|目前|现在|上次|说说|讲讲|再说下|看看|查下|查一下|看一下|那个|这几个|刚才那个)*(?:进度|进展|做到哪|到哪|情况|完成了|状态|做得|做的)(?:怎么|怎|样|如何|了|怎样|呢|啊|呀|吗|到哪|多少|的|一|步)*",
        z,
    ):
        return Intent("status")
    return None


READS = frozenset({"status", "list", "summary", "recent", "clarify"})


def listed_reference(text, ordered, rows, action):
    """Resolve local references during a discussion of tasks, for reads only."""
    if not ordered or (action and action.op not in ("status", "list")):
        return action

    def canonical(value):
        return "".join(ch for ch in unicodedata.normalize("NFKC", value).casefold() if ch.isalnum())

    spoken = canonical(text)
    by_id = {row.id: row for row in rows}
    choices = set()
    for index, (tid, _) in enumerate(ordered, 1):
        if tid not in by_id:
            continue
        title = by_id[tid].title
        if not title or title == "未命名任务":
            continue
        # Also recognize the shortened title actually heard over the speaker.
        for cut in (len(title), 17, 14):
            reference = canonical(title[:cut])
            if len(reference) >= 4 and reference in spoken:
                choices.add(index)
                break
    for match in NUMBER.finditer(spoken):
        core = match.group()
        if not core.endswith(("个", "条", "项", "号")):
            continue
        tail = spoken[match.end() :]
        if (
            not action
            and tail
            and core.endswith("个")
            and not tail.startswith(("的", "呢", "任务"))
        ):
            continue
        choices.add(number(core))
    if action and action.number:
        choices.add(action.number)
    if len(choices) > 1:
        return Intent("clarify")
    if choices:
        return Intent("status", number=choices.pop())
    return action
