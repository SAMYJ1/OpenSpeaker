"""Separate local task dialogue from a normal subscription voice call."""

import asyncio
import ctypes as C
import re
import threading
import time
from collections import deque

from narration import voice_safe
from session import BridgeError, Live
from task_intent import READS, intent, listed_reference, task_followup
from text_chat import TextChat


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
        speaker=None,
        live_type=Live,
        *,
        controls=True,
    ):
        self.client = client
        self.signal = signal
        self.audio = audio
        self.tasks = tasks
        self.recognizer = recognizer
        self.speaker = speaker
        self.chat = TextChat(client) if speaker is not None else None
        self.controls = controls
        self.task_audio = False
        self.live_type = live_type
        self.active = False
        self.done = False
        self.mic = SpeechBuffer()
        self.remote = None
        self.dispatch = None
        self.local_speaking = False
        self.remote_wait = False
        self.interrupted = False
        self.remote_since = 0
        self.defer_cue = True
        self.handled = 0
        self.allow_query_correction = False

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
        if self.remote:
            self.remote.interrupt()
        self.remote_wait = False
        self.local_speaking = False
        self.mic.clear()
        self.interrupted = True
        self.allow_query_correction = False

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
        if self.done or self.busy or self.mic.empty() or self.remote_wait:
            return
        if time.monotonic() - self.mic.last < 0.20:
            return
        data = b"".join(self.mic.frames)
        self.mic.clear()
        self.dispatch = asyncio.create_task(self._answer(data))

    async def _stop_remote(self):
        obj = self.remote
        self.remote = None
        self.remote_wait = False
        if obj:
            await obj.close()

    def read_query(self, text):
        action = intent(text, False)
        if action:
            if action.op not in READS:
                return None
            return action
        return task_followup(text, bool(self.tasks.ordered or self.tasks.last_focus))

    async def recover_lookup(self, spoken, request):
        try:
            self.signal("task_takeover", "")
            self.signal("user", spoken[:350])
            if self.remote and not self.speaker:
                self.remote.interrupt()
            self.remote_wait = False
            if self.done:
                return
            if request.op not in READS:
                return
            answer = await self.tasks.handle(request)
            if not self.done:
                await self._speak(answer)
        except (BridgeError, TimeoutError, OSError, ValueError):
            self.signal("failed", "未能读取任务，请刷新任务列表。")

    def forwarding(self, k, v):
        if self.done or not self.remote:
            return
        if (
            k in ("heard", "user")
            and self.allow_query_correction
            and not self.tasks.pending
            and not self.tasks.draft
        ):
            query = self.read_query(v)
            if query:
                # A final user transcript can only repair a missed read. Never use a
                # model reply, partial transcript or confirmation to modify a task.
                self.allow_query_correction = False
                if self.busy:
                    self.dispatch.cancel()
                self.dispatch = asyncio.create_task(self.recover_lookup(v, query))
                return
        if k == "failed" or (not self.task_audio and k in ("user", "assistant")):
            self.signal(k, v)

    def return_audio(self, pcm):
        if self.done or not self.remote or self.local_speaking:
            return
        if self.remote_wait and max(map(abs, memoryview(pcm).cast("h")), default=0) > 125:
            self.remote_wait = False
        self.audio(pcm)

    async def _connect_remote(self):
        if not self.remote:
            self.remote = self.live_type(self.client, self.forwarding, self.return_audio)
            self.signal("connecting_voice", "")
            await asyncio.wait_for(self.remote.connect(), 28)
        return self.remote

    def _waiting(self):
        self.remote_wait = True
        self.remote_since = time.monotonic()
        self.signal("forwarded", "")

    async def _speak(self, msg, task=True):
        msg = voice_safe(msg)
        self.allow_query_correction = False
        self.task_audio = task
        source = "任务" if task else "问答"
        self.signal("speaker", source + (" · MeloTTS" if self.speaker else " · GPT-Live"))
        # Receipts on screen always come from the task service, never a model paraphrase.
        self.signal("assistant", msg)
        if not self.speaker:
            remote = await self._connect_remote()
            if not self.done:
                self._waiting()
                await remote.narrate(msg)
            return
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
        overlap = text is not None
        try:
            if text is None:
                text = await asyncio.to_thread(self.recognizer.decode, pcm)
            if self.done:
                return
            self.tasks.expire()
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
                self.allow_query_correction = False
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
            if self.chat:
                self.signal("user", text[:380])
                self.signal("speaker", "问答 · MeloTTS")
                answer = await self.chat.ask(text)
                if not self.done:
                    await self._speak(answer, task=False)
                return
            remote = await self._connect_remote()
            if self.done:
                return
            self.task_audio = False
            remote.reading = False
            self.signal("speaker", "问答 · GPT-Live")
            self.allow_query_correction = self.controls and not overlap
            self._waiting()
            if overlap:
                self.signal("user", text[:380])
                await remote.ask_overlap(text)
                return
            for pos in range(0, len(pcm), 640):
                while self.remote.mic.queue.qsize() > 280 and not self.done:
                    await asyncio.sleep(0.02)
                if self.done:
                    return
                self.remote.mic.push(pcm[pos : pos + 640])
        except asyncio.CancelledError:
            raise
        except BridgeError as err:
            self.signal("failed", str(err))
        except Exception as err:  # noqa: BLE001 - the UI must not receive raw provider errors
            self.signal("failed", "语音处理失败 · " + type(err).__name__)

    async def close(self):
        self.done = True
        self.active = False
        self.mic.clear()
        if self.dispatch and not self.dispatch.done():
            self.dispatch.cancel()
            await asyncio.gather(self.dispatch, return_exceptions=True)
        await self._stop_remote()
        if self.chat and self.client:
            self.chat.close()
        self.tasks.forget_voice()
