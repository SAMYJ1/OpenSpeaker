"""Remember only what the last spoken task numbers referred to, scoped to this account."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


def scope_for(payload):
    account = payload.get("account") or {}
    if account.get("type") != "chatgpt":
        return None
    key = payload.get("userId") or account.get("email")
    if not key:
        return None
    raw = json.dumps(
        ["OpenSpeaker.TaskIndex.v1", key, account.get("workspaceName")],
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def valid(value):
    return (
        isinstance(value, (tuple, list))
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], str)
        and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", value[0])
        and re.fullmatch(r"[a-zA-Z0-9_-]{0,100}", value[1])
    )


class References:
    def __init__(self, folder, scope):
        if not re.fullmatch("[a-f0-9]{64}", scope):
            raise ValueError("invalid task scope")
        self.folder = Path(folder)
        self.path = self.folder / (scope + ".json")

    def load(self):
        try:
            if self.path.is_symlink() or self.path.stat().st_size > 64000:
                return [], None
            obj = json.loads(self.path.read_text(encoding="utf-8"))
            rows = obj.get("order")
            focus = obj.get("focus")
            if obj.get("version") != 1 or not isinstance(rows, list) or len(rows) > 100:
                return [], None
            if not all(valid(r) for r in rows):
                return [], None
            if len({r[0] for r in rows}) != len(rows):
                return [], None
            return [tuple(r) for r in rows], tuple(focus) if valid(focus) else None
        except (OSError, ValueError, AttributeError, TypeError):
            return [], None

    def save(self, rows, focus):
        if not rows and not focus:
            self.path.unlink(missing_ok=True)
            return
        if not all(valid(r) for r in rows) or (focus and not valid(focus)):
            raise ValueError("invalid reference")
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.folder.is_symlink() or self.folder.stat().st_uid != os.getuid():
            raise OSError("not a private folder")
        fd, name = tempfile.mkstemp(dir=self.folder, prefix=".task-")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump({"version": 1, "order": rows[:100], "focus": focus}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)
