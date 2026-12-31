"""Read-only cross-process liveness. Never treat notLoaded as proof of completion."""

import json
import os
import re
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path.home() / ".codex" / "sessions"
UUID = r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}"
ROLLOUT = re.compile(r"rollout-[^/]*-(" + UUID + r")\.jsonl$")
SECRET = re.compile(
    r"(?i)https?://\S+|\b[\w.+-]+@[\w.-]+|(?:/Users/|/private/|/var/|~/)\S+|\b[0-9a-f]{12,}\b|[A-Za-z0-9_./+-]{26,}|(?:\+?\d[ -]?){9,}|\bsk-\S+|(?:password|api.?key|token|密钥|口令|密码|验证码)\s*[=：:是]?\s*\S+"
)


def safe(text, n=80):
    s = SECRET.sub("隐去", str(text or ""))
    s = " ".join(s.replace("`", "").replace("#", "").split())
    s = re.sub(r"[\x00-\x1f\u202a-\u202e\u2066-\u2069]", "", s)
    return s[: n - 1] + "…" if len(s) > n else s


def writers():
    """Only process-owned rollout files. Do not enumerate unrelated file contents."""
    try:
        p = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), "-c", "codex", "-Ffan"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            text=True,
            errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if p.returncode not in (0, 1):
        return None
    access = ""
    active = {}
    for line in p.stdout.splitlines():
        flag, value = line[:1], line[1:]
        if flag == "f":
            access = ""
        elif flag == "a":
            access = value
        elif flag == "n" and access in ("w", "u") and value.startswith(str(ROOT) + "/"):
            m = ROLLOUT.search(value)
            if m:
                active[m.group(1)] = value
    return active


@dataclass
class Observation:
    state: str = "unknown"
    turn: str = ""
    note: str = ""
    updated: float = 0
    started: float = 0
    plan: str = ""


def _last_lines(file, limit=48 * 1024 * 1024):
    """Bound memory even if an older item contains a large image."""
    end = file.seek(0, 2)
    lower = max(0, end - limit)
    carry = b""
    first = True
    while end > lower:
        count = min(end - lower, 128 * 1024)
        end -= count
        file.seek(end)
        rows = (file.read(count) + carry).split(b"\n")
        carry = rows[0] if len(rows[0]) <= 256 * 1024 else b""
        if first and len(rows) > 1 and rows[-1] and not rows[-1].endswith(b"}"):
            rows.pop()
        first = False
        for b in reversed(rows[1:]):
            if b:
                yield b
    if not lower and carry:
        yield carry


def observed(path, tid, writer):
    """Read only task boundaries and user-visible progress, never reasoning or tool payloads."""
    out = Observation()
    if not path or not re.fullmatch(UUID, tid):
        return out
    f = Path(path)
    m = ROLLOUT.fullmatch(f.name)
    if not m or m.group(1) != tid or not f.is_absolute():
        return out
    try:
        if not f.resolve().is_relative_to(ROOT.resolve()) or f.is_symlink():
            return out
        fd = os.open(f, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as h:
            st = os.fstat(h.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
                return out
            out.updated = st.st_mtime
            visible = {}
            for line in _last_lines(h):
                prefix = line[:235]
                if not re.search(rb'"type"\s*:\s*"event_msg"', prefix):
                    continue
                if not re.search(
                    rb'"(?:task_started|task_complete|turn_aborted|turn_started|turn_completed|agent_message|item_completed|plan_update)"',
                    prefix,
                ):
                    continue
                if (
                    b"item_completed" in prefix
                    and b"AgentMessage" not in line[:530]
                    and b'"Plan"' not in line[:530]
                ):
                    continue
                try:
                    e = json.loads(line).get("payload") or {}
                except (ValueError, TypeError, UnicodeError):
                    continue
                kind = e.get("type")
                turn = e.get("turn_id") or ""
                if kind in (
                    "task_started",
                    "task_complete",
                    "turn_aborted",
                    "turn_started",
                    "turn_completed",
                ):
                    out.turn = turn
                    out.started = e.get("started_at") or 0
                    out.note = visible.get(turn) or safe(e.get("last_agent_message"), 96)
                    if kind in ("task_started", "turn_started"):
                        if writer and turn:
                            out.state = "active"
                    else:
                        out.state = "interrupted" if kind == "turn_aborted" else "completed"
                    return out
                if kind == "item_completed":
                    item = e.get("item") or {}
                    if (
                        item.get("type") == "AgentMessage"
                        and item.get("phase") in ("commentary", "final_answer", None)
                        and turn not in visible
                    ):
                        text = "".join(
                            p.get("text", "")
                            for p in item.get("content") or []
                            if isinstance(p, dict)
                        )
                        if text:
                            visible[turn] = safe(text, 96)
                if kind == "agent_message" and turn not in visible:
                    visible[turn] = safe(e.get("message"), 96)
    except (OSError, ValueError, TypeError, AttributeError):
        return Observation()
    return out


def relative(stamp):
    if not stamp:
        return ""
    ago = max(0, int(time.time() - stamp))
    if ago < 60:
        return "刚刚"
    if ago < 3600:
        return str(ago // 60) + " 分钟前"
    if ago < 86400:
        return str(ago // 3600) + " 小时前"
    return str(ago // 86400) + " 天前"
