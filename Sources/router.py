"""Local recognition shared with the stock-name guard, plus the MeloTTS branch."""

import asyncio
import ctypes as C
import re
import threading
import time
from collections import deque

from call_state import end_requested, hangup
from desktop_relay import desktop_request, followup, inventory
from express import direct_answer, normalize_repository, unclear_repository
from handoff import canonical
from narration import voice_safe
from session import BridgeError
from task_intent import READS, intent, listed_reference, task_followup
from text_chat import TextChat
from wakeword import STOCK_WAKE


class Recognizer:
    def __init__(self, lib, folder):
        self.lib = lib
        self.lock = threading.Lock()
        lib.mb_recognizer_new.argtypes = [C.c_char_p]
        lib.mb_recognizer_new.restype = C.c_void_p
        lib.mb_recognizer_free.argtypes = [C.c_void_p]
        lib.mb_recognizer_free.restype = None
        lib.mb_recognize.argtypes = [
            C.c_void_p,
            C.c_char_p,
            C.c_int,
            C.c_void_p,
            C.c_int,
        ]
        lib.mb_recognize.restype = C.c_int
        self.handle = lib.mb_recognizer_new(str(folder).encode())
        if not self.handle:
            raise BridgeError("本地中文模型加载失败。")

    def decode(self, data):
        result = C.create_string_buffer(8192)
        with self.lock:
            if not self.handle or not self.lib.mb_recognize(
                self.handle, data, len(data) // 2, result, len(result)
            ):
                raise BridgeError("未听清指令，请重试。")
        text = re.sub(r"<\|[^>]*\|>", "", result.value.decode("utf8", "replace"))
        return text.strip()

    def close(self):
        with self.lock:
            if self.handle:
                self.lib.mb_recognizer_free(self.handle)
                self.handle = None


class SpeechBuffer:
    def __init__(self):
        self.frames = deque()
        self.levels = deque(maxlen=200)
        self.revision = 0
        self.queue = self
        self.last = 0

    def push(self, b):
        if len(self.frames) >= 1200:
            raise BridgeError("这句指令太长，请分句说。")
        self.frames.append(b)
        self.levels.append(sum(map(abs, memoryview(b).cast("h"))) // 320)
        self.last = time.monotonic()

    def empty(self):
        return not self.frames

    def clear(self):
        self.frames.clear()
        self.levels.clear()
        self.revision += 1

    def quiet_tail(self):
        if len(self.levels) < 22:
            return 0
        levels = sorted(self.levels)
        high = levels[int(len(levels) * 0.9)]
        low = levels[int(len(levels) * 0.1)]
        if high < 60 or high < low * 3:
            return 0
        threshold = max(15, 0.12 * high, min(2.5 * low, 0.25 * high))
        count = 0
        for level in reversed(self.levels):
            if level > threshold:
                break
            count += 1
        return count


class RoutedVoice:
    """Classifies one post-wake utterance locally. Never trusts model output as a command."""

    def __init__(
        self,
        client,
        signal,
        audio,
        tasks,
        recognizer,
        speaker,
        *,
        controls=True,
        handoff=None,
    ):
        self.client = client
        self.signal = signal
        self.audio = audio
        self.tasks = tasks
        self.recognizer = recognizer
        self.speaker = speaker
        self.chat = TextChat(client)
        self.controls = controls
        self.handoff = handoff
        self.task_audio = False
        self.active = False
        self.done = False
        self.mic = SpeechBuffer()
        self.dispatch = None
        self.local_speaking = False
        self.interrupted = False
        self.defer_cue = True
        self.handled = 0
        self.aliases = ()
        self.clear_dialogue = None
        self.desktop = None
        self.quick = False
        self.preview = None
        self.preview_key = None
        self.waiting_for = None

    @property
    def busy(self):
        return bool(self.dispatch and not self.dispatch.done())

    @property
    def voice_confirmation(self):
        if self.waiting_for is not None:
            return True
        p = self.tasks.pending
        return bool(self.tasks.draft or (p and p.scope == "voice" and p.voice_ok))

    async def connect(self):
        self.active = True
        self.signal("ready", "")

    def interrupt(self):
        # The readback can be stopped, but never cancel a request being submitted.
        if self.local_speaking and self.busy:
            self.dispatch.cancel()
        self.local_speaking = False
        self.mic.clear()
        self.interrupted = True

    def submit_overlap(self, turn):
        # The previous readback can have a cancelled asyncio task to unwind.
        # Never let its cleanup clear the state of the new answer.
        previous = self.dispatch

        async def run():
            if previous and not previous.done():
                await asyncio.gather(previous, return_exceptions=True)
            if not self.done:
                self.interrupted = True  # never take a confirmation heard over playback
                await self._answer(b"", turn.text)

        self.dispatch = asyncio.create_task(run())

    def _cancel_preview(self):
        if self.preview:
            self.preview.cancel()
            self.preview = None

    def try_quick(self):
        # Start a speculative, local-only decode near a quiet tail. Keep the
        # full audio until a complete read-only question has been recognized.
        if not self.quick or self.busy or self.done or self.tasks.pending or self.tasks.draft:
            return False
        quiet = self.mic.quiet_tail()
        key = (self.mic.revision, len(self.mic.frames) - quiet)
        if quiet < 10 or self.preview_key != key:
            self._cancel_preview()
        if quiet < 10:
            self.preview_key = None
            return False
        if self.preview_key != key:
            self.preview_key = key
            self.preview = asyncio.create_task(
                asyncio.to_thread(self.recognizer.decode, b"".join(self.mic.frames))
            )
            self.preview.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        if quiet < 14 or not self.preview or not self.preview.done():
            return False
        task, self.preview = self.preview, None
        if task.cancelled() or task.exception() is not None:
            return False
        text = normalize_repository(task.result())
        recent = self.desktop and self.desktop.recent
        if not (
            direct_answer(text)
            or (self.desktop and inventory(text))
            or (recent and followup(text))
            or hangup(text, self.aliases)
        ):
            return False
        self.mic.clear()
        self.dispatch = asyncio.create_task(self._answer(b"", text))
        return True

    def flush_sentence(self):
        if self.done or self.busy:
            return
        if self.mic.empty():
            if self.waiting_for and self.waiting_for.done():
                job, self.waiting_for = self.waiting_for, None
                if not job.cancelled():
                    self.dispatch = asyncio.create_task(self._speak_desktop(job))
            return
        if time.monotonic() - self.mic.last < (0.05 if self.quick else 0.20):
            return
        self._cancel_preview()
        data = b"".join(self.mic.frames)
        self.mic.clear()
        self.dispatch = asyncio.create_task(self._answer(data))

    def read_query(self, text):
        action = intent(text, False)
        if action:
            if action.op not in READS:
                return None
            return action
        return task_followup(text, bool(self.tasks.ordered or self.tasks.last_focus))

    async def _speak(self, msg, task=True):
        msg = voice_safe(msg)
        self.task_audio = task
        source = "任务" if task else "问答"
        self.signal("speaker", source + " · MeloTTS")
        # Receipts on screen always come from the task service, never a model paraphrase.
        self.signal("assistant", msg)
        self.local_speaking = True
        try:
            reply = await self.speaker(msg)
            started = time.monotonic()
            for pos in range(0, len(reply), 9600):
                if self.done:
                    return
                self.audio(reply[pos : pos + 9600])
                await asyncio.sleep(
                    max(0, started + (pos + 9600) / 96000 - time.monotonic() - 0.18)
                )
        finally:
            self.local_speaking = False

    async def _speak_desktop(self, job):
        try:
            result = await asyncio.shield(job)
            if result and not self.done:
                self.signal("desktopReply", True)
                await self._speak(result)
        except (BridgeError, OSError, TimeoutError):
            self.signal("taskError", "桌面回复暂时无法播报，请查看原会话。")

    async def _answer(self, pcm, text=None):
        try:
            if text is None:
                text = await asyncio.to_thread(self.recognizer.decode, pcm)
            if self.done:
                return
            if canonical(text).startswith(STOCK_WAKE):
                self.signal("stockWake", True)
                return
            if end_requested(text, self.aliases, self.clear_dialogue):
                self.signal("nativeEnd", True)
                return
            if self.handoff and self.handoff(text):
                return
            self.tasks.expire()
            if self.quick and not (self.tasks.pending or self.tasks.draft):
                text = normalize_repository(text)
                if self.desktop and unclear_repository(text):
                    self.signal("user", text)
                    await self._speak("没听清仓库平台。查 GitHub 可以把 G 和 H 分开说。")
                    return
                answer = direct_answer(text)
                if answer:
                    self.signal("user", text)
                    self.handled += 1
                    await self._speak(answer, task=False)
                    return
            if self.desktop and not (self.tasks.pending or self.tasks.draft):
                request = desktop_request(
                    text, recent=getattr(self.desktop, "recent", False), aliases=self.aliases
                )
                if request:
                    self.signal("user", text[:380])
                    self.signal("desktopCommand", True)
                    job = self.desktop.start(request)
                    done, _ = await asyncio.wait({job}, timeout=0.065 if self.quick else 8)
                    if not done and not self.done:
                        if self.quick:
                            self.waiting_for = job
                            await self._speak("正在核对。")
                            return
                        await self._speak("还在核对，稍后可以问结果。")
                    self.waiting_for = None
                    await self._speak_desktop(job)
                    return
            action = intent(text, self.tasks.pending is not None) if self.controls else None
            if self.controls and not action and not self.tasks.draft and not self.tasks.pending:
                action = self.read_query(text)
            if (
                self.controls
                and self.task_audio
                and not self.tasks.draft
                and not self.tasks.pending
            ):
                action = listed_reference(text, self.tasks.ordered, self.tasks.snapshot, action)
            if not text or not any(char.isalnum() for char in text):
                self.signal("resumed", "")
                return
            was_barge = self.interrupted
            self.interrupted = False
            if was_barge and self.tasks.pending and action and action.op.startswith("confirm"):
                self.signal("user", text)
                await self._speak("为避免误操作，请等提示结束再确认。")
                return
            self.handled += 1
            if self.controls and (action or self.tasks.pending or self.tasks.draft):
                self.signal("user", text[:380])
                if self.done:
                    return
                try:
                    if action and not self.tasks.draft and action.op in READS:
                        reply = await self.tasks.handle(action)
                    else:
                        reply = await self.tasks.spoken(text)
                except (BridgeError, TimeoutError, OSError, ValueError):
                    reply = "未收到可靠回执，请查看 Codex。不会自动重试。"
                if not self.done:
                    await self._speak(reply)
                return
            if self.controls and re.search("任务|追加要求|确认新建|确认追加|[Cc]odex", text):
                self.signal("user", text[:380])
                await self._speak("没听清任务口令，请说列出任务、查询进度、新建任务，或追加要求。")
                return
            self.signal("user", text[:380])
            self.signal("speaker", "问答 · MeloTTS")
            answer = await self.chat.ask(text)
            if not self.done:
                await self._speak(answer, task=False)
        except asyncio.CancelledError:
            raise
        except BridgeError as err:
            self.signal("failed", str(err))
        except Exception as err:  # noqa: BLE001 - the UI must not receive raw provider errors
            self.signal("failed", "语音处理失败 · " + type(err).__name__)

    def suspend(self):
        self.done = True
        self._cancel_preview()
        self.waiting_for = None
        self.active = False
        self.mic.clear()
        self.tasks.forget_voice()

    async def close(self):
        self.suspend()
        if self.dispatch and not self.dispatch.done():
            self.dispatch.cancel()
            await asyncio.gather(self.dispatch, return_exceptions=True)
        if self.client:
            self.chat.close()
        self.tasks.forget_voice()
