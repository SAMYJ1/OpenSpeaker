"""A local voice check, intended for the supervised pilot only. No recorder."""

from Edge.OH2P.voice_host import check


class TrialReply:
    def __init__(self, detector, phrases, notify, echo_factory=None):
        check(
            1 <= len(phrases) <= 4
            and all(0 < len(b) <= 6 * 96000 and len(b) % 1920 == 0 for b in phrases)
        )
        self.detector = detector
        self.phrases = phrases
        self.notify = notify
        self.echo_factory = echo_factory

    async def __call__(self, voice):
        self.detector.reset()
        echo = self.echo_factory() if self.echo_factory else None
        speech = silence = turn = 0
        prompt = b""
        cursor = 0
        try:
            while True:
                raw = await voice.read()
                clean = echo.process(raw) if echo else raw
                flags = self.detector.in_call(clean)
                if flags & 8 or flags & 4:
                    self.notify("native" if flags & 8 else "end")
                    return
                if cursor >= len(prompt):
                    if flags & 1:
                        speech += 1
                        silence = 0
                    else:
                        silence += 1
                        if silence >= 15:
                            if speech >= 6:
                                prompt = self.phrases[min(turn, len(self.phrases) - 1)]
                                cursor = 0
                                turn += 1
                                self.notify("reply")
                            speech = silence = 0
                if cursor < len(prompt) and voice.pending() < 0.070:
                    block = prompt[cursor : cursor + 1920]
                    if echo:
                        echo.render(block, voice.pending())
                    voice.write(block)
                    cursor += 1920
        finally:
            self.detector.reset()
            if echo:
                echo.reset()
