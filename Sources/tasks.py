"""Codex task manager. All mutations are bound to an expiring, single-use proposal."""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from activity import Observation, observed, relative, writers
from agents import CODEX_AGENT, AcpClient, AgentSpec
from narration import brief, narration, safe
from references import References
from session import BridgeError, Codex
from task_intent import Intent, intent

TASK_RULES = (
    "你是 OpenSpeaker 创建的独立 Codex 任务。按用户要求实际完成分析、计划或写作。"
    "使用简体中文，先给一句简短进度说明，完成后给出明确结果。"
    "当前为受限只读任务。禁止外部工具、命令、联网、读取私人数据、操作设备或修改文件。"
    "做不到的操作要明确说明，禁止编造执行结果。"
)
SOURCE_KINDS = ["cli", "vscode", "exec", "appServer", "unknown"]
STATES = {
    "active": "正在执行",
    "waitingOnApproval": "等待批准",
    "waitingOnUserInput": "等待补充信息",
    "completed": "已完成",
    "failed": "失败",
    "idle": "空闲",
    "interrupted": "已中断",
    "unknown": "状态待核实",
    "systemError": "服务异常",
}
RUNNING = {"active", "waitingOnApproval", "waitingOnUserInput"}


def text_item(body):
    return [{"type": "text", "text": body}]


def title_of(t):
    candidate = t.get("name") or str(t.get("preview", "")).split("\n", 1)[0]
    candidate = re.sub(r"^OpenSpeaker\s*[·•-]\s*", "", candidate, flags=re.IGNORECASE)
    if not candidate or candidate.startswith(("AGENTS", "<", "##", "[system")):
        candidate = Path(t.get("cwd") or "").name or "未命名任务"
    return narration(candidate, 36, short=True) or "未命名任务"


def state_of(t):
    info = t.get("status") or {}
    for x in ("waitingOnApproval", "waitingOnUserInput"):
        if x in (info.get("activeFlags") or []):
            return x
    return info.get("type", "unknown")


class TaskClient(Codex):
    extra_methods = frozenset(
        {
            "thread/list",
            "thread/loaded/list",
            "thread/read",
            "thread/turns/list",
            "thread/name/set",
            "thread/queue/list",
            "thread/queue/add",
            "turn/start",
            "turn/steer",
        }
    )

    async def rpc(self, method, **kw):
        return await self.request(method, kw, limit=20)


@dataclass
class Task:
    id: str
    title: str
    state: str
    turn: str
    note: str = ""
    updated: float = 0
    managed: bool = False
    project: str = ""
    position: int = 0
    provider: str = "Codex"
    transport: str = "codex"

    @property
    def running(self):
        return self.state in RUNNING

    @property
    def route(self):
        if self.state != "active" or not self.turn:
            return ""
        if self.transport == "acp":
            return "acp_queue"
        return "steer" if self.managed else "queue"

    def card(self):
        return {
            "id": self.id,
            "title": self.title,
            "status": STATES.get(self.state, "状态待核实"),
            "running": self.running,
            "managed": self.managed,
            "route": self.route,
            "turn": self.turn,
            "note": self.note,
            "updated": relative(self.updated),
            "project": self.project,
            "number": self.position,
            "provider": self.provider,
            "transport": self.transport,
        }


@dataclass
class Pending:
    key: str
    op: str
    text: str
    target: Task | None
    deadline: float
    scope: str
    voice_ok: bool
    agent: AgentSpec = CODEX_AGENT

    def display(self):
        return {
            "key": self.key,
            "operation": self.op,
            "provider": self.agent.name,
            "external": self.agent.key != "codex",
            "text": self.text,
            "title": self.target.title if self.target else "新建独立任务",
            "voiceOK": self.voice_ok,
            "expires": max(0, int(self.deadline - time.monotonic())),
        }


class Tasks:
    def __init__(self, cwd, emit, client=None, reference_dir=None):
        self.root = Path(cwd)
        self.client = client or TaskClient(self.root)
        self.emit = emit
        self.ready = False
        self.owned: dict[str, Task] = {}
        self.agent = CODEX_AGENT
        self.external = {}
        self.answers = {}
        self.runners = {}
        self.acp_clients = {}
        self.connectors = {}
        self.after = {}
        self.acp_factory = AcpClient
        self.pending: Pending | None = None
        self.snapshot: list[Task] = []
        self.ordered: list[tuple[str, str]] = []
        self.last_focus: tuple[str, str] | None = None
        self.refs = None
        self.reference_dir = reference_dir
        self.lock = asyncio.Lock()
        self.degraded = False
        self.seen = {}
        self.dirty = asyncio.Event()
        self.details = False
        self.draft = None

    async def ensure(self):
        if (
            self.ready
            and getattr(self.client, "proc", None)
            and self.client.proc.returncode is not None
        ):
            self.ready = False
            self.owned.clear()
            await self.client.close()
            self.client = TaskClient(self.root)
        if self.ready:
            return
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.client.handler = self.event
        try:
            await self.client.open()
        except (BridgeError, TimeoutError, OSError, ValueError):
            await self.client.close()
            self.client = TaskClient(self.root)
            raise
        self.ready = True
        self.restore(getattr(self.client, "account_scope", None))
        self.emit("account", self.client.plan)

    def restore(self, scope):
        if self.reference_dir:
            self.refs = References(self.reference_dir, scope) if scope else None
            self.ordered, self.last_focus = self.refs.load() if self.refs else ([], None)

    def event(self, m, p):
        tid = p.get("threadId")
        if m in ("lost", "account/updated") and (
            m == "lost" or p.get("authMode") not in ("chatgpt", None)
        ):
            self.refs = None
            self.forget()
            self.snapshot = []
            self.seen.clear()
            self.publish()
            for r in self.owned.values():
                if r.running:
                    r.state = "unknown"
            self.dirty.set()
            return
        r = self.owned.get(tid)
        if not r:
            return
        if m == "turn/plan/updated":
            plans = p.get("plan") or []
            if plans:
                finished = sum(step.get("status") == "completed" for step in plans)
                cur = next(
                    (i.get("step", "") for i in plans if i.get("status") == "inProgress"),
                    "",
                )
                r.note = safe(f"计划已完成 {finished} 项，共 {len(plans)} 项。" + cur, 96)
        elif m == "item/completed":
            item = p.get("item", {})
            if item.get("type") != "agentMessage":
                return
            r.note = narration(item.get("text"), 112) or r.note
        elif m == "turn/completed":
            turn = p.get("turn", {})
            if r.turn and r.turn != turn.get("id"):
                return
            r.state = turn.get("status", "unknown")
        elif m == "turn/started":
            r.turn = p["turn"]["id"]
            r.state = "active"
        elif m == "thread/status/changed":
            state = state_of(p)
            if state == "idle" and r.state in ("completed", "failed", "interrupted"):
                return
            if state in STATES:
                r.state = state
        else:
            return
        r.updated = time.time()
        self.dirty.set()

    async def catalog(self, ids=None):
        opt = {
            "limit": 40 if ids is None else min(100, len(ids)),
            "currentAccountOnly": True,
            "modelProviders": ["openai"],
            "sourceKinds": SOURCE_KINDS,
            "sortKey": "updated_at",
            "useStateDbOnly": True,
            "archived": False,
        }
        if ids is not None:
            if not ids:
                return []
            opt["includedThreadIds"] = ids
        data = await self.client.rpc("thread/list", **opt)
        return [
            t
            for t in data["data"]
            if not t.get("ephemeral")
            and not t.get("parentThreadId")
            and t.get("modelProvider") == "openai"
        ]

    async def _local(self, t):
        tid = t["id"]
        state = state_of(t)
        turn = (
            await self.client.rpc(
                "thread/turns/list",
                threadId=tid,
                limit=1,
                sortDirection="desc",
                itemsView="summary",
            )
        )["data"]
        x = turn[0] if turn else {}
        if state not in RUNNING:
            state = x.get("status") or state
        if state == "inProgress":
            state = "active"
        msg = next(
            (
                v.get("text")
                for v in reversed(x.get("items", []))
                if v.get("type") == "agentMessage"
            ),
            None,
        )
        r = self.owned[tid]
        if msg:
            r.note = narration(msg, 112) or r.note
        r.state = state
        if x.get("id"):
            r.turn = x["id"]
        return r

    async def _external(self, t, open_files):
        tid = t["id"]
        path = t.get("path") or (open_files or {}).get(tid)
        opened = bool(open_files and path and open_files.get(tid) == path)
        if not path or not str(path).startswith("/"):
            obs = Observation()
        else:
            try:
                info = Path(path).stat()
                key = (info.st_size, info.st_mtime_ns, opened)
                if tid in self.seen and self.seen[tid][0] == key:
                    obs = self.seen[tid][1]
                else:
                    obs = await asyncio.to_thread(observed, path, tid, opened)
                    self.seen[tid] = (key, obs)
            except OSError:
                obs = Observation()
        current = state_of(t)
        state = obs.state if current == "notLoaded" else current
        if current == "notLoaded" and not obs.turn:
            state = "unknown"
        if state not in STATES:
            state = "unknown"
        return Task(
            tid,
            title_of(t),
            state,
            obs.turn,
            obs.note,
            obs.updated or t.get("updatedAt", 0),
            False,
            safe(Path(t.get("cwd") or "").name, 28),
        )

    async def fetch(self, tid, open_files=None):
        if tid.startswith("acp_"):
            return self.external.get(tid)
        if tid in self.owned:
            t = (await self.client.rpc("thread/read", threadId=tid, includeTurns=False))["thread"]
            if t.get("id") != tid:
                return None
            return await self._local(t)
        found = await self.catalog([tid])
        t = next((item for item in found if item["id"] == tid), None)
        if t is None:
            return None
        if open_files is None:
            open_files = await asyncio.to_thread(writers)
        return await self._external(t, open_files)

    async def refresh(self):
        await self.ensure()
        opened, meta = await asyncio.gather(asyncio.to_thread(writers), self.catalog())
        self.degraded = opened is None
        byid = {v["id"]: v for v in meta}
        extra = [k for k in (opened or {}) if k not in byid and k not in self.owned]
        for i in range(0, len(extra), 100):
            for t in await self.catalog(extra[i : i + 100]):
                byid[t["id"]] = t
        pool = {}
        n = 0
        for tid, t in byid.items():
            if tid in self.owned:
                continue
            if tid not in (opened or {}):
                if n >= 7:
                    continue
                n += 1
            pool[tid] = await self._external(t, opened)
        for tid in list(self.owned):
            try:
                r = await self.fetch(tid, opened) if self.owned[tid].running else self.owned[tid]
            except (BridgeError, TimeoutError):
                r = self.owned[tid]
                r.state = "unknown"
            if r:
                pool[tid] = r
        pool.update(self.external)
        key = lambda r: (not r.running, not r.managed, -r.updated)
        rows = sorted(pool.values(), key=key)
        self.snapshot = rows[: max(12, sum(i.running for i in rows))]
        self.publish()
        return self.snapshot

    def publish(self):
        pin = {t: i + 1 for i, (t, _) in enumerate(self.ordered)}
        for t in self.snapshot:
            t.position = pin.get(t.id, 0)
        self.emit(
            "tasks",
            {"cards": [t.card() for t in self.snapshot], "partial": self.degraded},
        )

    def cancel(self):
        self.pending = None
        self.emit("proposal", None)

    def expire(self):
        if self.pending and time.monotonic() >= self.pending.deadline:
            self.cancel()

    def forget_voice(self):
        self.draft = None
        if self.pending and self.pending.scope == "voice":
            self.cancel()

    async def spoken(self, text):
        self.expire()
        a = intent(text, self.pending is not None or self.draft is not None)
        if self.draft is not None:
            op, target, until = self.draft
            self.draft = None
            if a and a.op == "cancel":
                return "好的，已取消。"
            if until < time.monotonic():
                return "补充内容的时间已过，请重新说完整要求。"
            if a and (
                a.op.startswith("confirm") or a.op in ("list", "recent", "summary", "status")
            ):
                return await self.handle(a)
            body = (a.text if a and a.op == op else text).strip(" ，,。")
            return await self.handle(Intent(op, body), explicit=target)
        if a:
            return await self.handle(a)
        if self.pending:
            return "还有一项待确认操作。请明确确认或说取消。"
        return None

    def forget(self):
        self.cancel()
        self.ordered = []
        self.last_focus = None
        self.draft = None
        self.persist()

    def persist(self):
        if self.refs:
            try:
                self.refs.save(self.ordered, self.last_focus)
            except (OSError, ValueError):
                self.emit("taskError", "任务编号仅在本次运行有效，未能保存到 Mac。")

    async def describe(self, recent=False, summary=False):
        rows = await self.refresh()
        active = [t for t in rows if t.running]
        tasks = rows[:8] if recent else active
        self.ordered = [(t.id, t.turn) for t in tasks]
        self.last_focus = None
        self.persist()
        self.publish()
        prefix = "本机部分状态无法核实。" if self.degraded else ""
        if not tasks:
            return prefix + ("没有找到最近的任务。" if recent else "目前没检测到正在执行的任务。")
        parts = []
        for k, r in enumerate(tasks[: 3 if summary else 4]):
            parts.append(
                f"第{k + 1}个，{safe(r.title, 18)}"
                + ("，" + STATES[r.state] if recent or r.state != "active" else "")
            )
            if summary:
                excerpt = (
                    brief(r.note, 25) if self.details and r.note else relative(r.updated) + "有活动"
                )
                parts[-1] += "，" + (excerpt or "暂时没有进展记录")
        return prefix + (
            ("最近的任务有" if recent else f"本机有{len(active)}个进行中的任务。")
            + "。".join(parts)
            + "。"
            + ("其他任务见窗口。" if len(tasks) > (3 if summary else 4) else "")
        )

    def _focus(self, t):
        self.last_focus = (t.id, t.turn)
        self.persist()

    async def previous_progress(self):
        # Follow the existing numbers. A summary must not renumber when a task ends.
        result = []
        for i, (tid, _) in enumerate(self.ordered[:3], 1):
            old = await self.fetch(tid)
            if old is None:
                result.append(f"第{i}个已不可见")
                continue
            note = brief(old.note, 21) if self.details else ""
            result.append(
                f"第{i}个，{STATES.get(old.state, '状态待核实')}" + ("，" + note if note else "")
            )
        return "。".join(result) + "。"

    async def target(self, number, explicit=None, reading=False):
        if explicit:
            ref = explicit
        elif number:
            if number < 1 or number > len(self.ordered):
                return None, "请先说，列出正在运行的任务，再说第几个。"
            ref = self.ordered[number - 1]
        elif self.last_focus:
            ref = self.last_focus
        elif self.ordered:
            if len(self.ordered) != 1:
                return None, "有多个任务，请说具体编号，例如第一个任务的进度。"
            ref = self.ordered[0]
        else:
            rows = [r for r in await self.refresh() if r.running]
            if len(rows) != 1:
                return None, "请说，列出正在运行的任务，再指定编号。"
            ref = rows[0].id, rows[0].turn
        r = await self.fetch(ref[0])
        if not r:
            return None, "原任务已不可见。请刷新列表。"
        if ref[1] and r.turn != ref[1] and not reading:
            return None, "这个任务已经换了一轮，请重新查它的进度后再操作。"
        if reading and r.turn:
            self.ordered = [(tid, r.turn if tid == r.id else old) for tid, old in self.ordered]
        self._focus(r)
        r.position = next(
            (idx for idx, (task_id, _) in enumerate(self.ordered, 1) if task_id == r.id),
            0,
        )
        return r, ""

    async def progress(self, r):
        age = relative(r.updated)
        stage = STATES.get(r.state, "无法核实")
        extra = ""
        if r.note and self.details:
            extra = "最近更新，" + brief(r.note, 50)
        elif r.running:
            extra = "最近有更新，详情请看窗口。"
            if r.updated and time.time() - r.updated > 120:
                extra = f"最近一次记录在{age}，还没有新进展。"
        elif r.note:
            extra = "结果摘要可在窗口查看。"
        self.emit("focus", r.card())
        return f"{safe(r.title, 15)}，{stage}。" + extra

    def propose(self, op, text, target=None, scope="voice"):
        text = " ".join(text.strip().split())
        if len(text) < 2 or len(text) > 600:
            return "请用一句话说清任务要求，长度为二到六百个字。"
        if re.search(
            r"(?i)sk-[a-z0-9-]{12,}|-----BEGIN|(?:api.?key|password|口令|密钥|密码)\s*[=:：]",
            text,
        ):
            return "请勿在语音任务中包含凭证。"
        if target and not target.route:
            return "这个任务当前不能追加。它可能已结束或正在等你确认。"
        # Snapshot the turn. The live Task object will change with incoming events.
        if target:
            target = Task(**vars(target))
        agent = (
            self.agent
            if op == "new"
            else self.connectors.get(target.id, CODEX_AGENT)
            if target
            else CODEX_AGENT
        )
        allow = scope == "voice" and op in ("new", "steer") and agent.key == "codex"
        self.pending = Pending(
            str(uuid.uuid4()), op, text, target, time.monotonic() + 55, scope, allow, agent
        )
        self.emit("proposal", self.pending.display())
        if agent.key != "codex":
            return f"准备给{agent.name}提交任务。请在 Mac 核对后确认。"
        action = "创建" if op == "new" else "追加"
        dest = "独立只读任务" if op == "new" else safe(target.title, 12)
        if op == "queue":
            return "这项由另一个 Codex 窗口执行。请在 Mac 确认排队，当前轮不会立即改变。"
        return (
            f"准备{action}，{dest}，{narration(text, 38, short=True) or '请在窗口查看具体内容'}。"
            + (f"请说确认{action}，或取消。" if allow else "请在窗口确认。")
        )

    async def confirm(self, key, channel):
        self.expire()
        p = self.pending
        if not p or key != p.key:
            return "没有待确认的请求，或确认已经超时。"
        if channel == "voice" and not p.voice_ok:
            return "请在 Mac 上核对目标并确认。"
        if channel not in ("voice", "screen"):
            return "请在 Mac 上确认。"
        self.cancel()
        await self.ensure()
        await self.client.check()
        if time.monotonic() >= p.deadline:
            return "确认已过期，没有发送。"
        req = p.key
        if p.op == "new" and p.agent.key != "codex":
            if p.agent != self.agent:
                return "任务服务已变更，未发送。请重新核对。"
            return await self.start_external(p)
        if p.op == "new":
            cfg = {
                "ephemeral": False,
                "cwd": str(self.root),
                "approvalPolicy": "never",
                "sandbox": "read-only",
                "modelProvider": "openai",
                "serviceTier": None,
                "developerInstructions": TASK_RULES,
            }
            created = await self.client.rpc("thread/start", **cfg)
            sand = created.get("sandbox") or {}
            if (
                created.get("modelProvider") != "openai"
                or sand.get("type") != "readOnly"
                or sand.get("networkAccess") is not False
            ):
                raise BridgeError("未能验证任务的只读设置，未提交指令。")
            tid = created["thread"]["id"]
            title = narration(p.text, 34, short=True) or "独立任务"
            task = Task(
                tid,
                title,
                "unknown",
                "",
                updated=time.time(),
                managed=True,
                project="OpenSpeaker",
            )
            self.owned[tid] = task
            result = await self.client.rpc(
                "turn/start",
                threadId=tid,
                clientUserMessageId=req,
                input=text_item(p.text),
            )
            turn = result["turn"]
            task.turn = turn["id"]
            if turn.get("status") == "inProgress" and task.state not in (
                "completed",
                "failed",
                "interrupted",
            ):
                task.state = "active"
            elif turn.get("status") in ("failed", "interrupted"):
                task.state = turn["status"]
            with contextlib.suppress(BridgeError, TimeoutError):
                await self.client.rpc(
                    "thread/name/set", threadId=tid, name="OpenSpeaker · " + title
                )
            self._focus(task)
            self.dirty.set()
            self.snapshot = [task] + [item for item in self.snapshot if item.id != tid]
            self.publish()
            if task.state in ("failed", "interrupted"):
                return "已建线程，但任务没有正常开始。"
            return "已创建，任务正在执行。" if task.running else "已创建，结果见任务面板。"
        if not p.target or not p.target.turn:
            return "缺少目标轮次，没有发送。"
        now = await self.fetch(p.target.id)
        if not now or now.turn != p.target.turn or now.route != p.op:
            return "原任务已结束或换了轮次，未发送，也没有新建任务。"
        if p.op == "acp_queue":
            if self.connectors.get(now.id) != p.agent or now.id not in self.after:
                return "会话已变更，未发送。"
            q = self.after[now.id]
            if q.full():
                return "这个任务有一条补充正在排队。请等它处理完。"
            q.put_nowait(p.text)
            self._focus(now)
            return f"已排入 {now.provider} 当前会话，等待上一轮结束。"
        if p.op == "steer":
            ack = await self.client.rpc(
                "turn/steer",
                threadId=now.id,
                expectedTurnId=now.turn,
                clientUserMessageId=req,
                input=text_item(p.text),
            )
            if ack.get("turnId") != p.target.turn:
                return "无法核实回执，请检查原任务，不会自动重发。"
            self._focus(now)
            self.dirty.set()
            return "已追加到正在执行的这一轮。"
        if p.op == "queue":
            r = await self.client.rpc(
                "thread/queue/add",
                threadId=now.id,
                clientUserMessageId=req,
                input=text_item(p.text),
            )
            q = r.get("queuedSubmission") or {}
            if q.get("clientUserMessageId") != req or not q.get("id"):
                return "无法核实入队结果。请检查原任务，不会自动重发。"
            self._focus(now)
            self.dirty.set()
            return "已排进原任务队列，等待它处理。没有打断当前轮。"
        raise BridgeError("没有发送任何请求。")

    async def start_external(self, p):
        connector = self.acp_factory(p.agent)
        try:
            await connector.open()
            if time.monotonic() >= p.deadline:
                return "连接耗时过长，确认已过期，未提交。"
            tid = "acp_" + uuid.uuid4().hex
            job = Task(
                tid,
                narration(p.text, 34, short=True) or "独立任务",
                "active",
                uuid.uuid4().hex,
                updated=time.time(),
                managed=True,
                provider=p.agent.name,
                transport="acp",
                project="ACP",
            )
            self.external[tid] = job
            self.connectors[tid] = p.agent
            self.after[tid] = asyncio.Queue(maxsize=1)
            self.snapshot = [job] + self.snapshot
            self._focus(job)
            self.publish()
            runner = asyncio.create_task(self._external_runner(job, connector, p.text))
            self.runners[tid] = runner
            self.acp_clients[tid] = connector
            connector = None
            return f"已建立 {p.agent.name} 会话，等待任务结果。"
        finally:
            if connector:
                await connector.close()

    async def _external_runner(self, job, connector, text):
        tid = job.id
        try:
            while True:
                parts = ""
                final = ""

                def chunk(value):
                    nonlocal parts, final
                    final = (final + value)[:12000]
                    parts = (parts + value)[-3000:]
                    job.note = narration(parts, 112) or job.note
                    job.updated = time.time()
                    self.dirty.set()

                await connector.prompt(text, chunk)
                if self.after[tid].empty():
                    self.answers[tid] = final.strip() or "没有返回可见文字。"
                    job.state = "completed"
                    job.note = job.note or "已结束，没有可播报的文字。"
                    break
                text = self.after[tid].get_nowait()
                job.note = "上一轮已结束，正在处理补充要求。"
                job.turn = uuid.uuid4().hex
                job.updated = time.time()
                self.dirty.set()
        except asyncio.CancelledError:
            job.state = "interrupted"
            raise
        except Exception:  # noqa: BLE001 - keep provider failures isolated
            job.state = "failed"
            job.note = "未收到正常的完成回执，未重发或转交其他服务。"
        finally:
            job.updated = time.time()
            self.after.pop(tid, None)
            self.dirty.set()
            self.publish()
            await connector.close()
            self.acp_clients.pop(tid, None)
            self.runners.pop(tid, None)

    async def close(self):
        self.forget_voice()
        runners = list(self.runners.values())
        for runner in runners:
            runner.cancel()
        if runners:
            await asyncio.gather(*runners, return_exceptions=True)
        if self.acp_clients:
            await asyncio.gather(
                *(a.close() for a in self.acp_clients.values()), return_exceptions=True
            )
        self.answers.clear()
        self.acp_clients.clear()
        self.runners.clear()
        await self.client.close()

    async def handle(self, action: Intent, channel="voice", explicit=None, *, expected_key=None):
        async with self.lock:
            self.expire()
            if action.op == "clarify":
                return "听到了不止一个任务。请只说你想查的那个编号。"
            if action.op == "cancel":
                if expected_key is not None and (
                    not self.pending or self.pending.key != expected_key
                ):
                    return "待确认目标已变化，未取消新请求。"
                self.cancel()
                return "已取消待确认的操作。"
            if action.op.startswith("confirm"):
                p = self.pending
                if not p:
                    return "没有待确认的请求。"
                if channel == "voice":
                    if expected_key is not None and p.key != expected_key:
                        return "待确认目标已变化，请重新核对。"
                    if not p.voice_ok:
                        return "请在电脑上确认。"
                    label = "创建" if p.op == "new" else "追加"
                    if action.op != ("confirm_new" if p.op == "new" else "confirm_append"):
                        return "请完整说，确认" + label + "。"
                return await self.confirm(p.key if channel == "voice" else action.text, channel)
            if self.pending and self.pending.scope != channel and action.op in ("new", "append"):
                return "请先处理窗口里的待确认操作。"
            await self.ensure()
            if action.op == "forget":
                self.forget()
                self.publish()
                return "已清除上次任务编号。"
            if action.op in ("list", "summary", "recent"):
                if self.pending and self.pending.scope == channel:
                    self.cancel()
                return await self.describe(action.op == "recent", action.op == "summary")
            if action.op == "new":
                if not action.text and channel == "voice":
                    if self.pending:
                        self.cancel()
                    self.draft = ("new", None, time.monotonic() + 35)
                    return "想新建什么任务？请说具体要求。"
                return self.propose("new", action.text, scope=channel)
            if (
                action.op == "status"
                and not action.number
                and not explicit
                and not self.last_focus
                and len(self.ordered) > 1
            ):
                return await self.previous_progress()
            if action.op in ("append", "status"):
                r, error = await self.target(action.number, explicit, reading=action.op == "status")
                if error:
                    return error
                if action.op == "status":
                    return await self.progress(r)
                if not action.text and r.route and channel == "voice":
                    if self.pending:
                        self.cancel()
                    self.draft = ("append", (r.id, r.turn), time.monotonic() + 35)
                    return "要给" + safe(r.title, 14) + "追加什么要求？"
                return self.propose(r.route, action.text, r, channel)
            return "请说，列出任务，查询进度，新建任务，或追加要求。"
