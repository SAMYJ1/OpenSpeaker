"""Local, opt-in stdio adapters for task agents using Agent Client Protocol v1."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from session import BridgeError, environment

AGY = (
    Path.home() / ".local/bin/agy",
    Path("/opt/homebrew/bin/agy"),
    Path("/usr/local/bin/agy"),
)
AGY_ARGS = (
    "acp",
    "--sandbox",
    "--disable-telemetry",
    "--include-default-customizations=false",
    "--log-file",
    "/dev/null",
)
TEXT_ONLY = (
    "请只使用文字回答，不调用工具，不操作电脑、不联网、不读取文件、不执行命令。"
    "如果不能直接回答，请说明限制。使用简短中文回答。\n"
)


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    executable: str = ""
    args: tuple[str, ...] = ()

    @classmethod
    def load(cls, settings):
        kind = settings.get("kind", "codex")
        if kind == "codex":
            return CODEX_AGENT
        if kind == "agy":
            path = next((a for a in AGY if a.is_file() and os.access(a, os.X_OK)), None)
            if not path:
                raise BridgeError("未找到 Antigravity CLI，请先安装并登录 agy。")
            return cls("agy", "Antigravity", str(path), AGY_ARGS)
        if kind != "acp":
            raise BridgeError("不支持此任务服务，未自动切换。")
        path = settings.get("path", "")
        label = settings.get("name", "").strip()
        if not isinstance(path, str) or not path.startswith("/") or "\0" in path:
            raise BridgeError("请从本机选择可信的 ACP 可执行文件。")
        if not re.fullmatch(r"[\w .-]{1,32}", label) or label.casefold() in {
            "codex",
            "dot",
            "antigravity",
        }:
            raise BridgeError("请为自定义 ACP 设置独立的显示名称。")
        try:
            args = json.loads(settings.get("arguments", "[]") or "[]")
        except (ValueError, TypeError) as exc:
            raise BridgeError("参数应为 JSON 字符串数组。") from exc
        if (
            not isinstance(args, list)
            or len(args) > 16
            or not all(
                isinstance(a, str)
                and len(a) <= 256
                and not re.search(
                    r"(?i)[\x00-\x1f]|(?:api[-_]?key|password|token|secret|skip-permissions|yolo|bypass-approvals)|sk-[A-Za-z0-9]+",
                    a,
                )
                for a in args
            )
        ):
            raise BridgeError("仅支持普通启动参数，不能包含凭据或跳过授权的参数。")
        return cls("acp", label, path, tuple(args))

    def command(self):
        path = Path(self.executable)
        if self.key not in ("agy", "acp") or not path.is_absolute() or not path.is_file():
            raise BridgeError("未找到配置的 ACP 程序。")
        if path.stat().st_mode & stat.S_IWOTH or not os.access(path, os.X_OK):
            raise BridgeError("此 ACP 程序的权限不适合运行。")
        return (str(path), *self.args)


CODEX_AGENT = AgentSpec("codex", "Codex")


class AcpClient:
    """One private work directory, one subprocess and one ACP session per job."""

    def __init__(self, spec):
        self.spec = spec
        self.proc = None
        self.folder = None
        self.number = 0
        self.session = ""
        self.version = ""
        self.mode = ""
        self.closed = False
        self.blocked = 0

    async def send(self, payload):
        if not self.proc or self.proc.returncode is not None:
            raise BridgeError("Agent 已断开。")
        data = json.dumps({"jsonrpc": "2.0", **payload}, ensure_ascii=False, separators=(",", ":"))
        self.proc.stdin.write(data.encode() + b"\n")
        await self.proc.stdin.drain()

    async def call(self, method, params, *, timeout=16, progress=None, dispatched=None):
        self.number += 1
        seq = self.number
        async with asyncio.timeout(timeout):
            await self.send({"id": seq, "method": method, "params": params})
            if dispatched:
                dispatched()
            while True:
                raw = await self.proc.stdout.readline()
                if not raw:
                    raise BridgeError("Agent 已关闭连接，未自动重发。")
                obj = json.loads(raw)
                if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
                    raise BridgeError("Agent 返回了无法核实的 ACP 消息。")
                incoming = obj.get("method")
                if incoming:
                    if "id" in obj:
                        self.blocked += 1
                        if incoming == "session/request_permission":
                            result = {"result": {"outcome": {"outcome": "cancelled"}}}
                        else:
                            result = {
                                "error": {"code": -32601, "message": "No host tools or file access"}
                            }
                        await self.send({"id": obj["id"], **result})
                    elif incoming == "session/update" and progress:
                        msg = obj.get("params") or {}
                        if msg.get("sessionId") != self.session:
                            continue
                        update = msg.get("update") or {}
                        if update.get("sessionUpdate") != "agent_message_chunk":
                            continue
                        content = update.get("content") or {}
                        if content.get("type") == "text" and isinstance(content.get("text"), str):
                            progress(content["text"])
                    continue
                if obj.get("id") != seq:
                    continue
                if obj.get("error"):
                    if obj["error"].get("code") == -32000:
                        raise BridgeError("请先在该 Agent 中完成登录，未提供 API Key。")
                    raise BridgeError("Agent 拒绝了请求，请在原客户端核实权限。")
                if not isinstance(obj.get("result"), dict):
                    raise BridgeError("Agent 没有返回有效回执。")
                return obj["result"]

    async def open(self):
        cmd = self.spec.command()
        self.folder = tempfile.TemporaryDirectory(prefix="openspeaker-acp-")
        cwd = str(Path(self.folder.name).resolve())
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            env=environment(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=2**20,
        )
        info = await self.call(
            "initialize",
            {
                "protocolVersion": 1,
                "clientInfo": {"name": "openspeaker", "version": "0.4.1"},
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
            },
        )
        if info.get("protocolVersion") != 1:
            raise BridgeError("此程序未协商 ACP 1。")
        ident = info.get("agentInfo") or {}
        if not isinstance(ident, dict):
            raise BridgeError("Agent 身份信息无效。")
        if re.fullmatch(r"[\d.]{1,24}", str(ident.get("version", ""))):
            self.version = str(ident["version"])
        if self.spec.key == "agy" and ident.get("name") != "Antigravity ACP Server":
            raise BridgeError("无法确认 Antigravity 服务身份。")
        state = await self.call("session/new", {"cwd": cwd, "mcpServers": []}, timeout=28)
        self.session = state.get("sessionId", "")
        if not isinstance(self.session, str) or not 1 <= len(self.session) <= 512:
            raise BridgeError("未获得有效的 ACP 会话。")
        options = state.get("modes") or {}
        modes = {entry.get("id") for entry in options.get("availableModes") or []}
        if "plan" in modes:
            await self.call("session/set_mode", {"sessionId": self.session, "modeId": "plan"})
            self.mode = "plan"
        elif self.spec.key == "agy":
            raise BridgeError("未能启用 Antigravity 的计划模式。")
        else:
            self.mode = "default"
        return self

    async def prompt(self, text, progress, dispatched=None):
        result = await self.call(
            "session/prompt",
            {"sessionId": self.session, "prompt": [{"type": "text", "text": TEXT_ONLY + text}]},
            timeout=240,
            progress=progress,
            dispatched=dispatched,
        )
        if result.get("stopReason") != "end_turn":
            raise BridgeError("Agent 没有正常结束这一轮，请检查原客户端。")

    async def close(self):
        if self.closed:
            return
        self.closed = True
        p = self.proc
        if p:
            p.stdin.close()
            for sig in ("wait", "terminate", "kill"):
                if p.returncode is not None:
                    break
                if sig != "wait":
                    with contextlib.suppress(ProcessLookupError):
                        getattr(p, sig)()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(p.wait(), 1.5)
        if self.folder:
            self.folder.cleanup()


async def probe_agent(spec):
    acp = AcpClient(spec)
    try:
        await acp.open()
        return f"{spec.name} {acp.version} · ACP 1 已连接 · " + (
            "计划模式" if acp.mode == "plan" else "客户端默认模式"
        )
    finally:
        await acp.close()
