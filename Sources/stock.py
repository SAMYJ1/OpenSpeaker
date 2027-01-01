"""A local second opinion on the factory name during a custom call.

Runs only after a custom wake. The worker yields a boolean, never a transcript
or an action. A slow recognition cannot build a queue or enter the next call.
"""

import asyncio
from collections import deque

from handoff import canonical
from session import BridgeError
from wakeword import STOCK_WAKE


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
        self.quiet = 0
        self.voice = 0
        self.next_check = 30

    def _matches(self, data):
        try:
            return canonical(self.recognizer.decode(data)).startswith(STOCK_WAKE)
        except BridgeError:
            return False

    def push(self, pcm, voiced):
        self.frames.append(pcm)
        if voiced:
            self.quiet = 0
            self.voice += 1
        else:
            self.quiet += 1
            if self.quiet >= 15:
                # Keep a small prefix for the first consonant of new speech.
                while len(self.frames) > 12:
                    self.frames.popleft()
                self.voice = 0
                self.next_check = 30
        # Short invocations can finish between two scheduled decodes. Allow
        # the final syllable to land before discarding the short VAD tail.
        tail = self.quiet == 8 and self.voice >= 10
        if (not tail and self.voice < self.next_check) or self.worker:
            return
        self.next_check = self.voice + 14
        self.worker = asyncio.create_task(asyncio.to_thread(self._matches, b"".join(self.frames)))

    def hit(self):
        if not self.worker or not self.worker.done():
            return False
        task, self.worker = self.worker, None
        return not task.cancelled() and task.result()
