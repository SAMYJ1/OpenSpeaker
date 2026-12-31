"""On-device, incremental turn-taking. Playback decisions never authorize actions."""

import asyncio
from dataclasses import dataclass

from semantic import Prediction
from session import BridgeError


@dataclass(frozen=True)
class Overheard:
    kind: str  # pause (early), keep, stop, now, later
    text: str = ""


UNKNOWN = Prediction("fragment", 0, 0)


class TurnPolicy:
    """Convert successive model predictions to playback actions, without a command lexicon."""

    def __init__(self):
        self.last = UNKNOWN
        self.paused = False
        self.hint = "listening"

    def observe(self, prediction, length):
        previous, self.last = self.last, prediction
        if self.paused:
            return False
        label, score = prediction.label, prediction.confidence
        repeat = previous.label == label and previous.confidence >= 0.65
        # A first syllable is not enough. Let a clear request for the floor
        # through immediately. Topic changes need two consistent hypotheses.
        pause = (
            label == "pause"
            and length >= 2
            and ((length >= 3 and score >= 0.90) or (repeat and score >= 0.73))
        )
        redirect = label == "change" and length >= 4 and repeat and score >= 0.84
        if pause or redirect:
            self.paused = True
            self.hint = "paused"
            return True
        if score < 0.58 or prediction.gap < 0.20:
            self.hint = "listening"
        elif label in ("question", "change"):
            self.hint = "question"
        elif label in ("later", "keep"):
            self.hint = label
        else:
            self.hint = "listening"
        return False

    @property
    def grace(self):
        # Wait a bit longer on an unfinished thought or an uncertain pause.
        return 29 if self.last.label == "fragment" or self.last.gap < 0.2 else 12

    def finalize(self, text):
        p = self.last
        if not text or p.label in ("keep", "fragment"):
            return Overheard("keep")
        if p.label == "pause":
            return (
                Overheard("stop", text)
                if self.paused or p.confidence >= 0.69
                else Overheard("keep")
            )
        if p.label == "later":
            return Overheard("now" if self.paused else "later", text)
        if p.label in ("change", "question"):
            if not self.paused and (p.confidence < 0.59 or p.gap < 0.20):
                return Overheard("keep")
            return Overheard("now", text)
        return Overheard("keep")


class Overlap:
    """One independently voiced segment. All speculative work stays on this Mac."""

    def __init__(self, recognizer, prior, model):
        self.recognizer = recognizer
        self.model = model
        self.policy = TurnPolicy()
        self.frames = list(prior)
        self.cut = len(self.frames)
        self.last_decode = 0
        self.worker = None
        self.words = ""
        self.decoded = 0
        self.overflow = False
        self.onset = self.cut
        self.floor_length = 0

    @property
    def paused(self):
        return self.policy.paused

    @property
    def hint(self):
        return self.policy.hint

    def push(self, frame, voiced):
        if len(self.frames) < 1150:
            self.frames.append(frame)
        else:
            self.overflow = True
        if voiced:
            self.cut = len(self.frames)

    def recognize(self, pcm, prefix_size):
        text = self.recognizer.decode(pcm).strip()
        prediction = self.model.predict(text) if text else UNKNOWN
        if prefix_size and prediction.label in ("pause", "fragment", "keep"):
            # The opening request for silence can dominate a longer utterance.
            # Score the remainder independently, but send only the complete
            # original transcript, never an edited command or a partial guess.
            content = "".join(char for char in text if char.isalnum())
            rest = content[prefix_size:]
            if len(rest) >= 4 and prediction.confidence < 0.9:
                follow = self.model.predict(rest)
                if follow.label in ("question", "change") and follow.confidence >= 0.72:
                    prediction = follow
        return text, prediction

    def poll(self):
        if self.overflow:
            self.close()
            return Overheard("keep")
        if self.worker and self.worker.done():
            try:
                self.words, prediction = self.worker.result()
            except (BridgeError, OSError, ValueError):
                self.words, prediction = "", UNKNOWN
            self.decoded = self.last_decode
            self.worker = None
            length = sum(c.isalnum() for c in self.words)
            if self.policy.observe(prediction, length):
                self.floor_length = length
                # Mute the old reply now and continue collecting this question.
                return Overheard("pause")
        silence = len(self.frames) - self.cut
        # Frequent partials at the beginning, then fewer as the buffer grows.
        # No speculative transcript can reach Codex or create a proposal.
        stride = 8 if self.cut - self.onset < 90 else 24
        if self.paused:
            stride = 50
        if (
            self.worker is None
            and self.cut != self.last_decode
            and (silence or self.cut - self.onset >= 8)
            and (silence or not self.last_decode or self.cut - self.last_decode >= stride)
        ):
            self.last_decode = self.cut
            pcm = b"".join(self.frames[: self.cut])
            self.worker = asyncio.create_task(
                asyncio.to_thread(
                    self.recognize, pcm if silence else pcm + bytes(3200), self.floor_length
                )
            )
        if silence < self.policy.grace or self.decoded != self.cut:
            return None
        return self.policy.finalize(self.words)

    def close(self):
        if self.worker:
            if self.worker.done() and not self.worker.cancelled():
                self.worker.exception()
            else:
                self.worker.cancel()
            self.worker = None
        self.frames.clear()
