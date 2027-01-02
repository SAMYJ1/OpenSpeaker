"""Local recognition shared with the stock-name guard, plus the MeloTTS branch."""

import asyncio
import ctypes as C
import re
import threading
import time
from collections import deque

from call_state import end_requested
from desktop_relay import desktop_request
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
        self.queue = self
        self.last = 0

    def push(self, b):
        if len(self.frames) >= 1200:
            raise BridgeError("这句指令太长，请分句说。")
        self.frames.append(b)
        self.last = time.monotonic()

    def empty(self):
        return not self.frames

    def clear(self):
        self.frames.clear()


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

    @property
    def busy(self):
        return bool(self.dispatch and not self.dispatch.done())

    @property
    def voice_confirmation(self):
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

    def flush_sentence(self):
        if self.done or self.busy or self.mic.empty():
            return
        if time.monotonic() - self.mic.last < 0.20:
            return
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
            if self.desktop and not (self.tasks.pending or self.tasks.draft):
                request = desktop_request(
                    text, recent=getattr(self.desktop, "recent", False), aliases=self.aliases
                )
                if request:
                    self.signal("user", text[:380])
                    self.signal("desktopCommand", True)
                    job = self.desktop.start(request)
                    done, _ = await asyncio.wait({job}, timeout=8)
                    if not done and not self.done:
                        await self._speak("还在核对，稍后可以问结果。")
                    result = await asyncio.shield(job)
                    if not self.done and result:
                        self.signal("desktopReply", True)
                        await self._speak(result)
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
