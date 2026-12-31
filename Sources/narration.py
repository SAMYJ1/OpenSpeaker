"""Turn user-visible progress into short speech. Never narrate UI or tool records."""

import re

SECRET = re.compile(
    r"(?i)https?://\S+|\b[\w.+-]+@[\w.-]+|(?:/Users/|/private/|/var/|~/)\S+|\b[0-9a-f]{12,}\b|[A-Za-z0-9_./+-]{26,}|(?:\+?\d[ -]?){9,}|\bsk-\S+|(?:password|api.?key|token|密钥|口令|密码|验证码)\s*[=：:是]?\s*\S+"
)


def safe(text, n=80):
    s = SECRET.sub("隐去", str(text or ""))
    s = " ".join(s.replace("`", "").replace("#", "").split())
    s = re.sub(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", "", s)
    return s[: n - 1] + "…" if len(s) > n else s


_UI = re.compile(
    r"(?i)(?:^|\s)(?:::|：：)\s*[a-z][\w.-]*|\bbrowser[\s_-]*complete\b|(?:tool_call|tool_result|function_call|response_item|item_completed|mcp__|tool_use|^\s*assistant (?:to|analysis)|<\|[^|]+\|>)"
)
_CODE = re.compile(
    r'(?i)^\s*(?:\$\s|%\s|>>>|[{}\[\]]|[+\-]{3}|@@|[a-zA-Z.\d_-]+@[^ ]+|(?:git|npm|yarn|pip|brew|python[3]?|swift|cargo|cd|curl|echo|bash|chmod|sed|awk|rm|cp|ls|rg|node|npx|xcodebuild|pytest|sudo|export|import|from|class|func|def|fn|const|let|var|return|package|Traceback|File)\s)|(?:\w+\([^)]*\)\s*[;{]|\b\w+\s*[=:]\s*[\[{"\x27]|\b(?:stdout|exit code|stderr|returncode)\b|(?:\w+\.){2,}\w+\()'
)
_FILE = re.compile(
    r"(?i)(?:\b[a-z]:[\\/]|(?<![\w])(?:~|\.{1,2})?/|\b[A-Za-z_.-][\w.-]*/)[\w.~/+\\-]+|\b\S+?\.(?:py|md|jsx?|tsx?|toml|sh|rs|swift|cpp|html|css|json|yml|yaml|log|plist|sql|txt)(?::\d+)?\b"
)
_OPEN = re.compile(r"^\s*(?:`{3,}|~{3,})")
_DROP = re.compile(
    r"(?i)(?:\b[a-z0-9]+(?:_[a-z0-9]+){2,}\b|[a-z0-9.-]+://\S+|[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}|[\ue000-\uf8ff])"
)


def narration(value, limit=100, *, short=False):
    text = str(value or "")[:18000]
    text = re.sub(
        r"(?is)<(?:oai-mem-citation|script|style|pre|code|tool_call|tool_result)\b[^>]*>.*?(?:</(?:oai-mem-citation|script|style|pre|code|tool_call|tool_result)>|\Z)",
        "",
        text,
    )
    result = []
    fenced = False
    for line in text.splitlines():
        if _OPEN.match(line):
            fenced = not fenced
            continue
        if fenced or _UI.search(line):
            continue
        line = line.strip()
        if not line or line.startswith(("|", "![", "<", "", "[tool", "【工具")):
            continue
        if line.startswith("#") and not short:
            continue
        line = re.sub(r"^[>*+#\s•-]+|^\d+[.)、]\s*", "", line)
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)
        line = re.sub(r"`[^`]*?(?:`|$)", "", line)
        line = re.sub(r"<[^>]+>|\*\*|~~|__|\[\[.*?\]\]|.*?", "", line)
        line = re.sub(r"(?i)(?:https?|file|sandbox)://\S+", "", line)
        line = _FILE.sub("", line)
        line = _DROP.sub("", line)
        if _CODE.search(line) or any(c in line for c in "{}[]<>\\=|"):
            continue
        line = re.sub(r"\s+", " ", line).strip(" .，,、。:：")
        if not re.search(r"[\u3400-\u9fff]|[a-zA-Z]{3}", line):
            continue
        if not short and (re.fullmatch(r"[A-Za-z][A-Za-z_.:-]*", line) or line.endswith("如下")):
            continue
        line = re.sub(r"\s+([。！？，、,.])", r"\1", line)
        result.append(line)
        if sum(map(len, result)) >= limit:
            break
    return safe("。".join(result), limit)


def brief(note, limit):
    s = narration(note, 128)
    parts = re.split(r"(?<=[。！？])", s)
    if parts and 7 <= len(parts[0]) <= limit:
        return parts[0].strip("。")
    return safe(s, limit).strip("。")


def voice_safe(text):
    """Last guard at playback, also for strings that did not originate in the task catalog."""
    s = str(text or "")
    if _UI.search(s) or any(x in s for x in ("`", "{", "}", "<", ">", "", "\n", "[[")):
        s = narration(s, 168)
    return safe(s, 168) or "当前没有适合播报的更新，详情可在电脑上查看。"
