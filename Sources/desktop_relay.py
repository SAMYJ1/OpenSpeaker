"""Submit only explicitly addressed text to one existing ChatGPT desktop conversation."""

import asyncio
import re
import time
import unicodedata
import uuid

from narration import voice_safe
from session import BridgeError
from tasks import text_item

_DESKTOP = re.compile(
    r"^(?:(?:请你?|麻烦你?|帮我|把这个|把这件事|让|转?交给|转给|叫|找)[，,\s]*){0,4}"
    r"(?:桌面助手|桌面版\s*ChatGPT|电脑助手)[，,。.!！、：:\s]*(.*)$",
    re.IGNORECASE,
)
_DIRECT = re.compile(
    r"^(?:请你?|帮我|麻烦你?|你|给我){0,3}(?:使用|用|通过|调用|请调用)\s*"
    r"(?:computer\s*use|电脑操作|(?:[\w .-]{1,30})?(?:插件|技能))"
    r"[，,。!！、：:\s]*(?:帮我|来|去|打开|查|看|确认|执行|列出|读取|获取|搜索|操作|在|检查|找|算|读|访问|核对)",
    re.IGNORECASE,
)


def desktop_request(text):
    """Match the user's address, never a keyword embedded in a task or discussion."""
    value = unicodedata.normalize("NFKC", text).strip()
    if not value or len(value) > 1400 or "\0" in value:
        return None
    match = _DESKTOP.fullmatch(value)
    if match:
        request = match[1].strip()
        if not request or re.match(
            r"^(?:是什么意思|是什么|怎么用|有什么|有哪些功能|能做什么)", request
        ):
            return None
        return request
    return value if _DIRECT.match(value) else None


def find_result(turns, marker):
    """External active turns can appear interrupted to a second App Server."""
    for turn in turns:
        if turn.get("status") != "completed":
            continue
        matched = False
        result = None
        for item in turn.get("items") or []:
            if item.get("type") == "userMessage":
                matched = item.get("clientId") == marker
                result = None
            if (
                matched
                and item.get("type") == "agentMessage"
                and item.get("phase") == "final_answer"
                and isinstance(item.get("text"), str)
                and item["text"].strip()
            ):
                result = voice_safe(item["text"])
        if result:
            return result
    return None


class DesktopRelay:
    """An account-scoped outbox. ChatGPT owns execution and all permission prompts."""

    def __init__(self, tasks, target, scope, emit, *, interval=1.2, timeout=180):
        self.tasks = tasks
        self.target = str(uuid.UUID(target))
        self.scope = scope
        self.emit = emit
        self.interval = interval
        self.timeout = timeout
        self.jobs = set()
        self.closed = False
        self.latest = None
        self.last = ""

    def report(self, key, message):
        if not self.closed and key == self.latest:
            self.last = message
            self.emit("desktopStatus", message)

    def start(self, request):
        if self.closed or not self.scope or not request or len(request) > 1400:
            raise BridgeError("桌面会话未就绪，未发送。")
        key = str(uuid.uuid4())
        self.latest = key
        self.report(key, "正在核对桌面会话…")
        job = asyncio.create_task(self._send(request, key))
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)
        return job

    async def _verified(self):
        async with self.tasks.lock:
            await self.tasks.ensure()
            client = self.tasks.client
            await client.check()
            if not self.scope or client.account_scope != self.scope:
                raise BridgeError("账号不一致。")
            info = await client.rpc(
                "thread/list",
                limit=1,
                includedThreadIds=[self.target],
                currentAccountOnly=True,
                archived=False,
            )
            data = info.get("data") or []
            row = data[0] if len(data) == 1 else {}
            if (
                row.get("id") != self.target
                or row.get("ephemeral") is not False
                or row.get("modelProvider") != "openai"
                or row.get("parentThreadId")
                or row.get("originator") != "Codex Desktop"
            ):
                raise BridgeError("会话不可用。")
            return client

    async def _send(self, request, key):
        attempted = False
        try:
            client = await self._verified()
            if self.closed:
                return ""
            attempted = True
            ack = await client.rpc(
                "thread/queue/add",
                threadId=self.target,
                clientUserMessageId=key,
                input=text_item(request),
            )
            receipt = ack.get("queuedSubmission") or {}
            if not receipt.get("id") or receipt.get("clientUserMessageId") != key:
                raise BridgeError("投递回执不完整。")
            self.report(key, "已送入桌面助手队列，等待客户端回复。")
            self.tasks.dirty.set()
            end = time.monotonic() + self.timeout
            while time.monotonic() < end:
                await asyncio.sleep(self.interval)
                if (
                    self.closed
                    or client is not self.tasks.client
                    or client.account_scope != self.scope
                ):
                    break
                data = await client.rpc("thread/turns/list", threadId=self.target, limit=6)
                answer = find_result(data.get("data") or [], key)
                if answer:
                    self.report(key, answer)
                    self.tasks.dirty.set()
                    return answer
            message = "已排队，暂未收到最终答复。请在 ChatGPT 查看执行或审批状态。"
        except Exception:  # noqa: BLE001 - a failed response cannot establish whether it ran
            message = (
                "桌面请求的结果暂时无法确认，未重发。请查看原会话。"
                if attempted
                else "没有核对到指定桌面会话，未发送。请确认 ChatGPT 已打开并登录。"
            )
        self.report(key, message)
        return message

    async def close(self):
        self.closed = True
        pending = tuple(self.jobs)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
