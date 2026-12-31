"""A contact request opens an approved destination after our microphone is closed."""

import unicodedata

from session import BridgeError
from task_intent import intent


def canonical(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


class Handoff:
    def __init__(self, phrase, callback):
        self.phrase = canonical(phrase)
        self.callback = callback
        if not 3 <= len(self.phrase) <= 24 or intent(self.phrase, True):
            raise BridgeError("请用独立的 3–24 字短句作为 Dot 联系口令，避开任务指令。")

    @classmethod
    def from_settings(cls, settings, callback):
        if settings.get("enabled") is not True:
            return None
        return cls(settings.get("phrase", ""), callback)

    def __call__(self, text):
        # No substring activation, arbitrary URLs, calls, or command execution.
        return bool(canonical(text) == self.phrase and self.callback("dot"))
