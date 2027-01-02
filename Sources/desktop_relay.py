"""Submit only explicitly addressed text to one existing ChatGPT desktop conversation."""

import asyncio
import re
import time
import unicodedata
import uuid

from handoff import canonical
from narration import voice_safe
from session import BridgeError, Codex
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


# The implicit route requires both a read intent and a resource which cannot
# be looked up from general knowledge. Explicit desktop addresses stay valid.
_READ = re.compile(
    r"^(?:请你?|你|能不能|能否|可以|麻烦你?|帮我|帮忙|给我|替我|现在|再|我想){0,6}"
    r"(?:核对|核实|查询|查阅|查找|查看|查查|查|统计|数数|看一看|看看|看|列出|列举|列|检查|"
    r"确认|汇总|总结|读出|读取|获取|搜索|找一下|显示|盘点|报一下|告诉我)"
)
_QUESTION = re.compile(r"多少|几个|哪些|有哪些|有什么|有几|什么安排|怎么样|如何了|有没有")
_REPO = re.compile(
    r"github.{0,32}(?:仓库|代码库|项目|repo|pullrequest|pr|issue|分支|提交|合并请求)"
)
_PERSONAL = re.compile(
    r"(?:我|我的|我在|本人|今天|明天|昨天|本周|这周|下周|这个月).{0,20}"
    r"(?:日历|日程|会议|待办事项|未读邮件|收件箱|邮件|云端硬盘|googledrive)"
    r"|(?:gmail|googlecalendar|googledrive|outlook).{0,16}(?:邮件|信件|未读|日历|日程|会议|文件)"
)
_NOT_LOOKUP = re.compile(
    r"不要|不用|别帮|别查|怎么(?:查|用|做|在|访问|获取|创建|说|写)|如何(?:查|在|使用|创建|访问)|的意思|是什么意思|是什么东西|什么是|"
    r"写一个|写一份|复述|翻译|示例|这句话|举例|如果|假如|解释一下|"
    r"删除|删掉|清空|修改|重命名|上传|发布|转发|发送|发给|执行|运行|关闭|移除|合并到|"
    r"然后|顺便|并且|另外|再把|新建任务|追加要求"
)
_FOLLOWUP = re.compile(
    r"(?:请|说下|告诉我|看看|查一下|再说一下|读一下)?(?:刚才|刚刚|上次|上一条|上个|刚才那个|那个)?"
    r"(?:的|那条|那个)?(?:桌面助手|桌面任务|查询|核对|查的|任务的|查询的|核对的)?"
    r"(?:结果(?:怎么样|出来了吗|是什么|如何|有了吗|呢|怎样了|怎么样了)?|有结果了?吗|查到了吗|"
    r"查得怎么样了|核对得怎么样了|查完了吗|查得怎么样|查到什么了|弄好了吗|处理完了吗)"
)


def personal_lookup(text):
    value = canonical(text)
    if len(value) > 100 or _NOT_LOOKUP.search(value):
        return False
    if not (_REPO.search(value) or _PERSONAL.search(value)):
        return False
    return bool(
        _READ.match(value)
        or (
            value.startswith(("我", "今天", "明天", "这个月", "这周", "本周", "下周", "github上我"))
            and _QUESTION.search(value)
        )
    )


def followup(text):
    return bool(_FOLLOWUP.fullmatch(canonical(text)))


def inventory(text):
    value = canonical(text)
    return bool(
        personal_lookup(text)
        and "github" in value
        and re.search(r"仓库|项目|代码库|repo", value)
        and re.search(r"我的|我在|我名下|我有|我的账号|我自己", value)
        and not re.search(
            r"最近|更新|提交|分支|合并|协作|组织|公开|私有|名为|搜索|星标|收藏|前几", value
        )
        and (
            re.search(r"列表|清单|多少|几个|哪些|全部|所有|总数|数量", value)
            or value.startswith("列")
        )
    )


def desktop_prompt(text):
    if not personal_lookup(text):
        return text
    note = "只通过已连接的应用做这次只读核对，不修改或发送任何内容。先用一句简短中文给出已核实的结论，未成功时说明原因。"
    if inventory(text):
        note += (
            "先直接调用 GitHub 插件的 list_repositories_by_affiliation，"
            "affiliation 取 owner，page_offset 从 0 开始，page_size 取 100，未满一页无需再次查询。"
            "按我名下可见仓库核对，第一行只说总数、公开数与私有数，不含仓库名称。"
            "详细清单在第二行之后列出，不逐个朗读。"
        )
    return text + "\n" + note


def desktop_request(text, *, recent=False, aliases=()):
    """Match the user's address, never a keyword embedded in a task or discussion."""
    value = unicodedata.normalize("NFKC", text).strip()
    if not value or len(value) > 1400 or "\0" in value:
        return None
    for alias in aliases:
        if value.casefold().startswith(alias):
            value = value[len(alias) :].lstrip(" ,，。.!！、：:")
            break
    if recent and followup(value):
        return value
    match = _DESKTOP.fullmatch(value)
    if match:
        request = match[1].strip()
        if not request or re.match(
            r"^(?:是什么意思|是什么|怎么用|有什么|有哪些功能|能做什么)", request
        ):
            return None
        return request
    return value if _DIRECT.match(value) or personal_lookup(value) else None


def _inventory_summary(item):
    """Only a complete, successful first page from the linked owner's list can speak early."""
    if (
        item.get("type") != "mcpToolCall"
        or item.get("server") != "codex_apps"
        or item.get("tool") != "github.list_repositories_by_affiliation"
        or item.get("status") != "completed"
        or item.get("error")
    ):
        return None
    args = item.get("arguments")
    result = item.get("result")
    if not isinstance(args, dict) or not isinstance(result, dict) or result.get("isError"):
        return None
    if args != {"affiliation": "owner", "page_offset": 0, "page_size": 100}:
        return None
    payload = result.get("structuredContent")
    if not isinstance(payload, dict) or payload.get("nextCursor") or payload.get("has_more"):
        return None
    rows = payload.get("repositories")
    if not isinstance(rows, list) or not 0 < len(rows) < 100:
        return None
    seen = set()
    public = 0
    for row in rows:
        if not isinstance(row, dict) or row.get("visibility") not in ("public", "private"):
            return None
        rid = row.get("id")
        if type(rid) not in (int, str) or not rid or str(rid) in seen:
            return None
        seen.add(str(rid))
        public += row["visibility"] == "public"
    return (
        f"你名下有 {len(rows)} 个 GitHub 仓库，其中 {public} 个公开，{len(rows) - public} 个私有。"
    )


def find_result(turns, marker, *, summary_only=False):
    """External active turns can appear interrupted to a second App Server."""
    for turn in turns:
        complete = turn.get("status") == "completed"
        if not complete and not summary_only:
            continue
        matched = False
        result = None
        for item in turn.get("items") or []:
            if item.get("type") == "userMessage":
                matched = item.get("clientId") == marker
                result = None
            if matched and summary_only:
                counted = _inventory_summary(item)
                if counted:
                    result = counted
            if (
                matched
                and complete
                and not result
                and item.get("type") == "agentMessage"
                and item.get("phase") == "final_answer"
                and isinstance(item.get("text"), str)
                and item["text"].strip()
            ):
                text = item["text"].strip()
                if summary_only:
                    text = text.splitlines()[0]
                result = voice_safe(text)
        if result:
            return result
    return None


class BoundVoiceClient(Codex):
    """Use the existing authenticated process for exactly one named desktop endpoint."""

    extra_methods = frozenset({"thread/list", "thread/queue/add", "thread/turns/list"})

    def __init__(self, cwd, target):
        super().__init__(cwd)
        self.target = str(uuid.UUID(target))

    async def rpc(self, method, **params):
        if method == "thread/list":
            permitted = params.get("currentAccountOnly") is True and params.get(
                "includedThreadIds"
            ) == [self.target]
        else:
            permitted = (
                method in BoundVoiceClient.extra_methods and params.get("threadId") == self.target
            )
        if not permitted:
            raise BridgeError("此连接仅服务于绑定的桌面会话。")
        return await self.request(method, params, limit=15)


class BoundTextClient(BoundVoiceClient):
    """Same desktop restrictions, with the turn used by local text chat."""

    extra_methods = BoundVoiceClient.extra_methods | {"turn/start"}


class DesktopRelay:
    """An account-scoped outbox. ChatGPT owns execution and all permission prompts."""

    def __init__(self, tasks, target, scope, emit, *, interval=0.55, timeout=180):
        self.tasks = tasks
        self.voice_client = None
        self.reader = None
        self.target = str(uuid.UUID(target))
        self.scope = scope
        self.emit = emit
        self.interval = interval
        self.timeout = timeout
        self.jobs = set()
        self.closed = False
        self.latest = None
        self.last = ""
        self.last_time = 0.0
        self.running = None
        self.same_query = ""
        self.summary_only = False
        self.resolved = False

    @property
    def recent(self):
        return bool(self.latest and time.monotonic() - self.last_time < 3600)

    def clear(self):
        if self.reader:
            self.reader.forget()
        self.latest = self.running = None
        self.last = self.same_query = ""
        self.last_time = 0.0

    async def _recall(self):
        if not self.recent:
            return "暂无可回读的桌面任务。"
        key = self.latest
        if self.resolved or (self.running and not self.running.done()):
            return self.last
        # A previous poll may have timed out. Read only this request again.
        try:
            client = await self._verified()
            data = await client.rpc("thread/turns/list", threadId=self.target, limit=12)
            answer = find_result(data.get("data") or [], key, summary_only=self.summary_only)
            if answer and key == self.latest:
                self.resolved = True
                self.report(key, answer)
        except (BridgeError, TimeoutError, OSError):
            return "暂时无法核对上次的结果，请查看桌面助手。"
        return self.last if key == self.latest else "上次的任务已变化，请查看桌面助手。"

    def report(self, key, message):
        if not self.closed and key == self.latest:
            self.last_time = time.monotonic()
            self.last = message
            self.emit("desktopStatus", message)
            if self.reader and self.resolved:
                self.reader.prepare(voice_safe(message))

    def start(self, request):
        if self.closed or not self.scope or not request or len(request) > 1400:
            raise BridgeError("桌面会话未就绪，未发送。")
        if followup(request) and self.recent:
            if self.running and not self.running.done():
                return self.running
            return asyncio.create_task(self._recall())
        query = canonical(request) if personal_lookup(request) else ""
        if query and query == self.same_query and self.running and not self.running.done():
            return self.running
        key = str(uuid.uuid4())
        self.same_query = query
        self.summary_only = inventory(request)
        self.resolved = False
        self.latest = key
        self.report(key, "正在核对桌面会话…")
        job = asyncio.create_task(self._send(request, key))
        self.running = job
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)
        return job

    async def _verified(self):
        client = self.voice_client
        if client is None:
            async with self.tasks.lock:
                ready = getattr(self.tasks, "ready", False)
                await self.tasks.ensure()
                client = self.tasks.client
                if ready:
                    await client.check()
        elif time.monotonic() - client.last_check > 20:
            await client.check()
        else:
            await client.check_account()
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
                input=text_item(desktop_prompt(request)),
            )
            receipt = ack.get("queuedSubmission") or {}
            if not receipt.get("id") or receipt.get("clientUserMessageId") != key:
                raise BridgeError("投递回执不完整。")
            self.report(key, "已送入桌面助手队列，等待客户端回复。")
            self.tasks.dirty.set()
            summary_only = inventory(request)
            started = time.monotonic()
            while time.monotonic() - started < self.timeout:
                delay = (
                    self.interval if time.monotonic() - started < 15 else max(1.5, self.interval)
                )
                await asyncio.sleep(delay)
                if (
                    self.closed
                    or client is not (self.voice_client or self.tasks.client)
                    or client.account_scope != self.scope
                ):
                    break
                data = await client.rpc("thread/turns/list", threadId=self.target, limit=6)
                turns = data.get("data") or []
                answer = find_result(turns, key, summary_only=summary_only)
                # Avoid loading detailed data for the preceding request while
                # this one is queued. Recheck attribution in the full view too.
                if (
                    summary_only
                    and turns
                    and any(
                        item.get("type") == "userMessage" and item.get("clientId") == key
                        for item in turns[0].get("items", [])
                    )
                ):
                    full = await client.rpc(
                        "thread/turns/list",
                        threadId=self.target,
                        limit=1,
                        itemsView="full",
                        deferImages=True,
                    )
                    answer = find_result(full.get("data") or [], key, summary_only=True) or answer
                if answer:
                    if key == self.latest:
                        self.resolved = True
                    self.report(key, answer)
                    self.tasks.dirty.set()
                    return answer
            message = "已排队，暂未收到最终答复。请在 ChatGPT 查看执行或审批状态。"
        except Exception:  # noqa: BLE001 - a failed response cannot establish whether it ran
            message = (
                "暂时没有确认结果，未重发。稍后可问刚才的结果。"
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
