"""App-owned task service. Ending a voice session or closing the mic leaves tasks running."""

import asyncio
import contextlib
import ctypes as C
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from agents import AgentSpec, probe_agent
from bridge import Engine, send
from call_state import RecentDialogue
from echo import Duplex
from handoff import Handoff
from live_tasks import NativeVoice
from local_voice import Melo
from router import Recognizer, RoutedVoice
from semantic import TurnModel
from session import BridgeError, Codex
from task_intent import Intent
from tasks import Tasks
from terminal import XiaoAIUSB
from text_chat import TextClient
from wakeword import DEFAULT_NAME, Detector

ASSETS = Path(__file__).resolve().parent.parent / "assets"


class Hub:
    def __init__(self, workspace, emit=send):
        self.send = emit
        self.tasks = Tasks(workspace, emit, reference_dir=Path(workspace).parent / "TaskIndex")
        self.voice = None
        self.dialogue = RecentDialogue()
        self.desktop = None
        self.home_service = None
        self.stop = asyncio.Event()
        self.engine = None
        self.shutting_down = False
        self.action = None
        self.monitor = None
        self.next_refresh = 0
        self.destination = None

    def request_handoff(self, name):
        if not self.engine or self.stop.is_set() or self.engine.ended or self.engine.stock_busy:
            return False
        if self.engine.can_send and not self.engine.can_send():
            return False
        self.destination = name
        self.engine.release_audio()
        self.stop.set()
        return True

    async def observe(self):
        while True:
            try:
                await asyncio.wait_for(self.tasks.dirty.wait(), timeout=1)
            except TimeoutError:
                pass
            if self.dialogue.expire():
                self.send("dialogueCleared", True)
            if self.desktop and self.desktop.latest and not self.desktop.recent:
                self.desktop.clear()
                self.send("desktopStatus", "")
            fired = self.tasks.dirty.is_set()
            self.tasks.dirty.clear()
            self.tasks.expire()
            if self.tasks.ready and not self.tasks.lock.locked():
                now = time.monotonic()
                if fired or now >= self.next_refresh:
                    if fired:
                        await asyncio.sleep(0.25)
                    try:
                        async with self.tasks.lock:
                            await self.tasks.refresh()
                    except (OSError, TimeoutError, BridgeError, ValueError):
                        self.send("taskError", "任务状态暂未刷新。上次记录可能过时。")
                    self.next_refresh = time.monotonic() + 12

    async def home(self, config):
        from home_voice import Household

        try:
            self.home_service = Household(self, ASSETS, config)
            await self.home_service.serve()
        except (OSError, ValueError, BridgeError, RuntimeError) as error:
            self.send(
                "homeError",
                str(error) if isinstance(error, BridgeError) else "请检查家庭音箱与唤醒词设置。",
            )
        except Exception as error:  # noqa: BLE001 - never leak a provider error to the GUI
            self.send("homeError", "家庭音箱服务未就绪 · " + type(error).__name__)
        finally:
            self.home_service = None
            self.send("stopped", True)
            if self.destination and not self.shutting_down:
                self.send("handoff", self.destination)
            self.destination = None

    async def microphone(self, config):
        client = rec = det = io = speaker = turns = None
        temp = tempfile.TemporaryDirectory(prefix="openspeaker-voice-")
        try:
            self.send("state", "preparing")
            io = XiaoAIUSB(
                ASSETS / "lib/libaudio.dylib",
                min(0.65, max(0.02, float(config.get("volume", 0.3)))),
            )
            if not io.device():
                raise BridgeError("请通过 USB 连接一台小爱音箱 Pro。")
            lib = C.CDLL(str(ASSETS / "lib/libSpeakerHub.dylib"))
            det = Detector(lib, ASSETS / "kws", config.get("name", DEFAULT_NAME))
            routing = config.get("tasks", True)
            if routing:
                self.tasks.agent = AgentSpec.load(config.get("agent", {}))
            handoff = Handoff.from_settings(config.get("dot", {}), self.request_handoff)
            self.destination = None
            voice = config.get("voice", "codex")
            if voice not in ("codex", "melo"):
                raise BridgeError("请先选择语音引擎。")
            local = voice == "melo"
            rec = await asyncio.to_thread(Recognizer, lib, ASSETS / "asr")
            if local and config.get("duplex", True):
                turns = await asyncio.to_thread(TurnModel, lib, ASSETS / "intent")
            if local:
                speaker = Melo(lib, ASSETS / "tts")
                await asyncio.to_thread(speaker.open)
            if self.stop.is_set():
                return
            self.send("state", "checking")
            client = (TextClient if local else Codex)(Path(temp.name))
            opening = asyncio.create_task(client.open())
            stopping = asyncio.create_task(self.stop.wait())
            await asyncio.wait([opening, stopping], return_when=asyncio.FIRST_COMPLETED)
            if self.stop.is_set():
                opening.cancel()
                await asyncio.gather(opening, return_exceptions=True)
                return
            stopping.cancel()
            await opening
            self.send("account", client.plan)
            self.tasks.details = bool(config.get("details", False))
            if (
                routing
                and self.tasks.ready
                and self.tasks.client.account_scope != client.account_scope
            ):
                raise BridgeError("语音账号已更换，请重启应用后重试。")

            if routing and not self.tasks.ready:
                self.tasks.restore(client.account_scope)

            def factory(c, signal, audio):
                if not local:
                    return NativeVoice(
                        c, signal, audio, self.tasks, controls=routing, handoff=handoff
                    )
                return RoutedVoice(
                    c, signal, audio, self.tasks, rec, speaker, controls=routing, handoff=handoff
                )

            e = Engine(
                io,
                det,
                client,
                self.send,
                config.get("mode", "chat"),
                int(config.get("seconds", 45)),
                bool(config.get("cue", True)),
                duplex=Duplex() if not local or config.get("duplex", True) else None,
                overlap_recognizer=rec,
                turn_model=turns,
                stock_recognizer=rec,
                live_class=factory,
            )
            self.engine = e
            if self.stop.is_set():
                return
            io.open()
            self.send("device", True)
            self.send("state", "warming")
            deadline = time.monotonic() + 1.8
            while not io.can_send():
                io.check_input(poll=True)
                if self.stop.is_set():
                    return
                if time.monotonic() > deadline:
                    raise BridgeError("USB 音箱未开始收音，请检查禁麦灯和连接。")
                await asyncio.sleep(0.01)
            e.start()
            start = prev = check = level = mute_check = time.monotonic()
            limit = max(15, min(3600, int(config.get("limit", 900))))
            peak = 0
            live_time = 0
            while not self.stop.is_set():
                now = time.monotonic()
                if now - mute_check >= 0.05:
                    io.check_input(poll=True)
                    mute_check = now
                if now - check > 0.55:
                    if not io.alive():
                        raise BridgeError("USB 音箱连接已断开或收音暂停。")
                    check = now
                if now - start >= limit:
                    break
                for _ in range(6):
                    b = io.read()
                    if b is None:
                        break
                    prev = now
                    peak = max(peak, max(map(abs, memoryview(b).cast("h")), default=0))
                    e.frame(b)
                if now - prev > (1.5 if prev == start else 0.5):
                    raise BridgeError("USB 音箱没有返回声音，已停止监听。请检查连接和禁麦灯。")
                await e.tick()
                if now - level >= 0.15:
                    if e.live and not local:
                        live_time += now - level
                    if live_time >= 300:
                        raise BridgeError("本次累计实时问答已达 5 分钟，已停止监听。")
                    self.send("level", round(peak / 32768, 3))
                    level = now
                    peak = 0
                await asyncio.sleep(0.01)
        except BridgeError as err:
            self.send("error", str(err))
        except (ValueError, KeyError) as err:
            self.send(
                "error",
                str(err)[:100]
                if any("\u4e00" <= s <= "\u9fff" for s in str(err))
                else "语音设置无效。",
            )
        except Exception as err:  # noqa: BLE001
            self.send("error", "语音未连接 · " + type(err).__name__)
        finally:
            if self.engine:
                if self.engine.stock_busy or (io and not io.can_send()):
                    self.destination = None
                self.engine.release_audio()
            if io:
                io.close()
            self.tasks.forget_voice()
            if self.engine:
                try:
                    await self.engine.reset()
                finally:
                    self.engine = None
            if client:
                await client.close()
            if det:
                det.close()
            if rec:
                await asyncio.to_thread(rec.close)
            if speaker:
                await asyncio.to_thread(speaker.close)
            if turns:
                await asyncio.to_thread(turns.close)
            temp.cleanup()
            self.send("stopped", True)
            if self.destination and not self.shutting_down:
                self.send("handoff", self.destination)
            self.destination = None

    async def screen(self, msg):
        self.send("updating", True)
        try:
            cmd = msg.get("cmd")
            if cmd == "probe":
                spec = AgentSpec.load(msg.get("agent", {}))
                if spec.key == "codex":
                    async with self.tasks.lock:
                        await self.tasks.ensure()
                        await self.tasks.client.check()
                    label = "Codex · ChatGPT 登录和订阅已核验"
                else:
                    label = await probe_agent(spec)
                self.send("agentStatus", label)
                return
            if cmd == "new":
                self.tasks.agent = AgentSpec.load(msg.get("agent", {}))
            if cmd == "result":
                tid = msg.get("id", "")
                task = self.tasks.external.get(tid)
                if not task or task.turn != msg.get("turn") or task.state != "completed":
                    raise BridgeError("当前没有这项任务的完整回复。")
                self.send("externalResult", self.tasks.answers.get(tid, "没有可用的回复。"))
                return
            if cmd == "forget":
                async with self.tasks.lock:
                    await self.tasks.ensure()
                    self.tasks.forget()
                    self.tasks.publish()
                    self.send("taskInfo", "已清除上次的语音编号和指代。Codex 任务保留。")
                return
            if cmd == "refresh":
                async with self.tasks.lock:
                    await self.tasks.refresh()
                self.next_refresh = time.monotonic() + 12
                return
            if cmd not in {"new", "status", "append", "cancel", "confirm"}:
                return
            explicit = None
            if cmd in {"append", "status"}:
                explicit = (msg.get("id") or "", msg.get("turn") or "")
                if not any(
                    t.id == explicit[0] and t.turn == explicit[1] for t in self.tasks.snapshot
                ):
                    raise BridgeError("列表已更新，请重新选择任务。")
            if cmd == "cancel" and (
                not self.tasks.pending or self.tasks.pending.key != msg.get("key")
            ):
                return
            action = Intent(
                cmd,
                msg.get("key", "") if cmd == "confirm" else str(msg.get("text", ""))[:610],
            )
            # Bind the receipt before the asynchronous check. Do not send
            # arbitrary UI activity (especially typed requests) to a voice peer.
            engine = self.engine
            current = self.tasks.pending
            key = msg.get("key") if cmd in ("cancel", "confirm") else None
            peer = None
            if (
                key
                and current
                and current.key == key
                and current.scope == "voice"
                and engine
                and engine.native
                and not engine.ended
            ):
                peer = engine.live
            result = await self.tasks.handle(action, "screen", explicit, expected_key=key)
            self.send("taskInfo", result)
            if (
                peer
                and self.engine is engine
                and engine.live is peer
                and peer.active
                and not engine.ended
                and not self.stop.is_set()
                and not self.shutting_down
            ):
                await peer.channel_tasks.screen_result(key, result)
        except (OSError, TimeoutError, BridgeError, ValueError) as exc:
            self.send(
                "taskError",
                str(exc)
                if isinstance(exc, BridgeError)
                else "请求没有可靠回执，请刷新后核实；不会自动重发。",
            )
        except Exception as exc:  # noqa: BLE001
            self.send("taskError", "任务处理异常 · " + type(exc).__name__)
        finally:
            self.send("updating", False)

    def clear_dialogue(self):
        self.dialogue.clear()
        if self.desktop:
            self.desktop.clear()
            self.send("desktopStatus", "")
        self.send("dialogueCleared", True)

    def accept(self, msg):
        cmd = msg.get("cmd")
        if cmd == "home" and (not self.voice or self.voice.done()):
            self.stop = asyncio.Event()
            self.voice = asyncio.create_task(self.home(msg))
        elif cmd == "start" and (not self.voice or self.voice.done()):
            self.stop = asyncio.Event()
            self.voice = asyncio.create_task(self.microphone(msg))
        elif cmd == "stop":
            self.stop.set()
            self.destination = None
            if self.engine:
                self.engine.release_audio()
        elif cmd == "replyGain":
            db = msg.get("db")
            if self.home_service and type(db) is int:
                self.home_service.gain_db = min(12, max(0, db))
        elif cmd == "clearDialogue":
            if self.engine:
                self.engine.release_audio()
            self.clear_dialogue()
        elif cmd == "end":
            if self.engine:
                self.engine.release_audio()
        elif cmd == "quit":
            self.shutting_down = True
        elif cmd in (
            "probe",
            "result",
            "refresh",
            "new",
            "append",
            "status",
            "confirm",
            "cancel",
            "forget",
        ):
            if not self.action or self.action.done():
                self.action = asyncio.create_task(self.screen(msg))
            else:
                self.send("taskError", "正在处理上一条操作。")

    async def serve(self):
        loop = asyncio.get_running_loop()
        rd = asyncio.StreamReader(limit=16384)
        tp, _ = await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(rd), sys.stdin.buffer
        )
        self.monitor = asyncio.create_task(self.observe())
        try:
            while not self.shutting_down:
                line = await rd.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(msg, dict):
                    self.accept(msg)
        finally:
            tp.close()
            self.stop.set()
            self.monitor.cancel()
            if self.voice:
                await asyncio.gather(self.voice, return_exceptions=True)
            if self.action:
                await asyncio.gather(self.action, return_exceptions=True)
            if self.desktop:
                await self.desktop.close()
            await self.tasks.close()
            await asyncio.gather(self.monitor, return_exceptions=True)


if __name__ == "__main__":
    os.umask(0o077)
    workspace = Path.home() / "Library/Application Support/OpenSpeaker/Tasks"
    try:
        asyncio.run(Hub(workspace).serve())
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(BrokenPipeError):
            send("error", "服务已停止 · " + type(exc).__name__)
