"""Subscription text Q&A for local speech. Each wake has a private, temporary thread."""

import asyncio
import re
import time

from narration import narration
from session import BridgeError, Codex, ephemeral


class TextClient(Codex):
    extra_methods = frozenset({"turn/start"})


INSTRUCTIONS = (
    "你是中文语音问答助手。用口语简短直接回答，最多两句、八十个汉字。"
    "记住本次对话的上文。仅输出可朗读的自然语言，不输出网址、命令或代码。"
    "不使用外部工具，不操作设备、文件或其他任务，不要宣称已经执行任何操作。"
)


class TextChat:
    def __init__(self, client):
        self.client = client
        self.recall = ""
        self.tid = None
        self.result = None
        self.turn = None
        self.last = ""

    def event(self, name, msg):
        if not self.result or self.result.done():
            return
        if name == "lost":
            self.result.set_exception(BridgeError("文字问答连接已中断。"))
            return
        if msg.get("threadId") != self.tid:
            return
        turn = msg.get("turn") or {}
        tid = msg.get("turnId") or turn.get("id")
        if self.turn and tid and self.turn != tid:
            return
        if name == "item/completed":
            item = msg.get("item") or {}
            if item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                self.last = item.get("text") or self.last
        if name == "turn/completed":
            if turn.get("status") != "completed":
                self.result.set_exception(BridgeError("订阅文字问答没有完成，请重试。"))
            else:
                value = self.last.strip()
                if re.fullmatch(r"[-+]?\d{1,7}(?:[.,]\d{1,4})?[%。！!]?", value):
                    self.result.set_result(value)
                else:
                    self.result.set_result(narration(value, 150, short=True))

    async def ask(self, text):
        current = text[:800]
        if not self.tid:
            self.tid = await ephemeral(self.client, INSTRUCTIONS)
            current = self.recall + current
            self.recall = ""
        elif time.monotonic() - self.client.last_check > 20:
            await self.client.check()
        self.client.handler = self.event
        self.turn = None
        self.last = ""
        self.result = asyncio.get_running_loop().create_future()
        try:
            answer = await self.client.request(
                "turn/start", {"threadId": self.tid, "input": [{"type": "text", "text": current}]}
            )
            self.turn = answer["turn"]["id"]
            output = await asyncio.wait_for(self.result, 40)
            return output or "没有可朗读的回答，请换个说法。"
        finally:
            self.close()

    def close(self):
        if self.result and not self.result.done():
            self.result.cancel()
        self.client.handler = None
