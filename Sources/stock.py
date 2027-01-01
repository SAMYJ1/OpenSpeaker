"""Post-wake, local second opinion for native takeover and explicit hangup.

No transcript leaves the recognizer. A partial phrase may confirm the factory
name, but never terminates the call as a user-requested hangup.
"""

import asyncio
from collections import deque

from call_state import hangup
from handoff import canonical
from session import BridgeError
from wakeword import END, NATIVE, STOCK_WAKE


class StockWake:
    def __init__(self, recognizer):
        self.recognizer = recognizer
        self.frames = deque(maxlen=88)
        self.worker = None
        self.reset()

    def reset(self):
        if self.worker:
            self.worker.cancel()
        self.worker = None
        self.frames.clear()
        self.quiet = self.voice = self.sequence = 0
        self.next_check = 30
        self.playing = False
        self.end_after = None

    def _matches(self, data, complete, sequence):
        try:
            text = self.recognizer.decode(data)
            value = canonical(text)
            if value.startswith(STOCK_WAKE):
                return NATIVE, sequence
            # Fast path only for explicit actions. Leave ambiguous farewells
            # and double talk to the complete, attributed user transcript.
            if complete and ("挂" in value or "结束" in value) and hangup(text):
                return END, sequence
        except BridgeError:
            pass
        return 0, sequence

    def push(self, pcm, voiced, *, playing=False):
        self.frames.append(pcm)
        if voiced:
            self.quiet = 0
            self.voice += 1
            self.sequence += 1
            self.end_after = None
            self.playing |= playing
        else:
            self.quiet += 1
            if self.quiet >= 15:
                # Keep a small prefix for the first consonant of new speech.
                while len(self.frames) > 12:
                    self.frames.popleft()
                self.voice = 0
                self.next_check = 30
                self.playing = False
        tail = self.quiet == 8 and self.voice >= 10
        if (not tail and self.voice < self.next_check) or self.worker:
            return
        self.next_check = self.voice + 14
        complete = tail and len(self.frames) < self.frames.maxlen and not self.playing
        self.worker = asyncio.create_task(
            asyncio.to_thread(self._matches, b"".join(self.frames), complete, self.sequence)
        )

    def take(self):
        if self.worker and self.worker.done():
            task, self.worker = self.worker, None
            if not task.cancelled():
                flags, sequence = task.result()
                if flags == NATIVE:
                    return NATIVE
                if flags == END and self.sequence == sequence:
                    self.end_after = sequence
        if self.quiet >= 15 and self.end_after == self.sequence:
            self.end_after = None
            return END
        return 0

    def hit(self):
        return self.take() == NATIVE
