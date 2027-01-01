"""A local voice check, intended for the supervised pilot only. No recorder."""

from Edge.OH2P.voice_host import check


class TrialReply:
    def __init__(self, detector, phrases, notify, echo_factory=None, *, priority_detector=None):
        check(
            1 <= len(phrases) <= 4
            and all(0 < len(b) <= 6 * 96000 and len(b) % 1920 == 0 for b in phrases)
        )
        self.detector = detector
        self.phrases = phrases
        self.notify = notify
        self.echo_factory = echo_factory
        self.priority_detector = priority_detector

    async def __call__(self, voice):
        self.detector.reset()
        if self.priority_detector:
            self.priority_detector.reset()
        echo = self.echo_factory() if self.echo_factory else None
        speech = silence = turn = 0
        # Use level statistics only, never a recording. Learn the local
        # baseline from unvoiced frames before our first playback.
        ambient = []
        floor = 4.0
        evidence = True
        tail = 0
        prompt = b""
        cursor = 0
        try:
            while True:
                raw = await voice.read()
                clean = echo.process(raw) if echo else raw
                flags = self.detector.in_call(clean)
                if self.priority_detector is not None:
                    # Raw speech is a veto only. Never merge VAD or wake bits:
                    # speaker leakage must not be counted as a new turn.
                    flags |= self.priority_detector.in_call(raw) & (8 | 4)
                if flags & 8 or flags & 4:
                    if flags & 8 and hasattr(voice, "native_heard"):
                        voice.native_heard()
                    self.notify("native" if flags & 8 else "end")
                    return
                if not turn and echo is not None and not flags & 1 and len(ambient) < 50:
                    ambient.append(echo.original)
                    if len(ambient) >= 6:
                        quiet = sorted(ambient)[len(ambient) // 5]
                        floor = max(4.0, min(24.0, 2 * quiet))
                if turn and echo is not None:
                    # Hold the veto across gaps in the decaying loudspeaker
                    # response. Never withhold the native or stop detector.
                    tail = 9 if echo.echo >= 0.52 else max(0, tail - 1)
                    evidence = (
                        not tail
                        and echo.original > floor
                        and echo.near > max(floor, echo.original * 0.20)
                    )
                if cursor >= len(prompt):
                    # A VAD flag may remain true well after a prompt.
                    # Count new voice evidence only outside correlated audio.
                    if flags & 1:
                        # A correlated vowel is not a pause. Discard it as
                        # evidence for a new turn without ending an ongoing one.
                        if evidence:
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
            if self.priority_detector:
                self.priority_detector.reset()
            if echo:
                echo.reset()
