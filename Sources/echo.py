"""Local far-end reference and double-talk gate. Never send audio before a wake."""

from collections import deque

import numpy as np
from pywebrtc_audio import EchoCanceller

# USB output runs at 48 kHz. All other blocks below are mono 16 kHz, 20 ms.
FRAME = 320


def rms(x):
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float32))))


class Duplex:
    def __init__(self):
        self.aec = EchoCanceller(sample_rate=16000, num_channels=1, stream_delay_ms=35)
        self.reset()

    def reset(self):
        self.aec.reset()
        self.far = bytearray()
        self.raw = np.zeros(1920, np.float32)
        self.played = np.zeros(9920, np.float32)
        self.preroll = deque(maxlen=44)
        self.consecutive = 0
        self.count = 0
        self.tail = 0
        self.echo = 0.0
        self.near = 0.0
        self.original = 0.0
        self.shift = 0
        self.lags = deque(maxlen=7)
        self.begin()

    def begin(self):
        self.consecutive = 0
        self.count = 0
        self.preroll.clear()
        self.far.clear()
        self.raw.fill(0)
        self.played.fill(0)
        self.lags.clear()
        self.echo = 0
        self.tail = 0
        self.shadow = None
        self.bad_frames = 0
        self.echo_hits = 0
        self.far_only = 0
        self.precise = False
        self.quiet = 0
        self.isolated = False
        self.shift = 0

    def render(self, pcm, queued=0.0):
        b = np.frombuffer(pcm, dtype="<i2")
        if b.size < 3:
            return
        x = np.mean(b[: b.size // 3 * 3].reshape(-1, 3), axis=1, dtype=np.float32).astype("<i2")
        # Reconcile buffered output with the device clock. Never grow without bound.
        at = int(min(max(queued, 0), 5.8) * 16000) * 2
        if abs(len(self.far) - at) > 1920:
            if at < len(self.far):
                del self.far[: len(self.far) - at]
            else:
                self.far[:0] = bytes(at - len(self.far))
        self.far.extend(x.tobytes())
        if len(self.far) > 192000:
            del self.far[:-192000]

    def rearm(self):
        self.consecutive = 0
        self.far_only = 0
        self.preroll.clear()

    def near_speech(self, voiced):
        # The VAD can stay high on residual far-end speech after a question.
        # Preserve a 280 ms tail, then stop extending the user's audio with
        # the loudspeaker alone. Real double talk reopens the segment.
        if self.isolated:
            return bool(voiced)
        if self.echo >= 0.9 or (self.precise and self.near < 90):
            self.far_only += 1
        elif self.echo < 0.84 and self.near >= 110:
            self.far_only = 0
        else:
            self.far_only = max(0, self.far_only - 1)
        return bool(voiced) and self.far_only <= 14

    def stop_playback(self):
        self.far.clear()
        self.tail = 18
        self.preroll.clear()

    def _correlation(self):
        # Find the delayed copy even if the room/device latency differs from the AEC hint.
        # Compare the last 120ms to the preceding half second of output.
        x = self.raw
        if rms(x) < 38:
            return 0.0
        y = self.played
        xy = np.correlate(y, x, mode="valid")
        yy = np.cumsum(np.square(y), dtype=np.float64)
        yy = np.append(0.0, yy)
        xx = max(float(np.dot(x, x)), 1.0)
        norms = np.maximum(yy[len(x) :] - yy[: -len(x)], 1.0)
        corr = np.abs(xy) / np.sqrt(norms * xx)
        idx = int(np.argmax(corr))
        best = float(corr[idx])
        if best > 0.68:
            lag = len(y) - len(x) - idx
            self.lags.append(lag)
            if len(self.lags) >= 4:
                est = max(0, int(np.median(self.lags)) - 480)
                if abs(est - self.shift) > 240:
                    self.shift = est
            if best > 0.87 and self.count % 10 == 0 and rms(x) > 320:
                self._fit_echo(lag)
        return min(1.0, best)

    def _fit_echo(self, lag):
        # A short stable acoustic path can be estimated without suppressing
        # near-end speech. Fit the direct signal and up to three reflections.
        # Only rely on it when the fit holds on a separate segment.
        length = len(self.raw)
        history = self.played
        start = len(history) - length
        low = max(start - lag - 960, 0)
        high = min(start, start - lag + 16)
        fit = length - 480
        offsets = [lag]
        basis = []
        for _ in range(4):
            k = start - offsets[-1]
            basis.append(history[k : k + length])
            X = np.stack(basis, axis=1)
            gains = np.linalg.lstsq(X[:fit], self.raw[:fit], rcond=None)[0]
            residual = self.raw - X @ gains
            if max(rms(residual[:fit]), rms(residual[fit:])) < max(75, rms(self.raw) * 0.07):
                if not np.isfinite(gains).all() or np.abs(gains).sum() > 3:
                    return
                self.shadow = list(zip(offsets, gains, strict=True))
                return
            scores = np.correlate(history[low : high + fit], residual[:fit], mode="valid")
            extra = start - (low + int(np.argmax(np.abs(scores))))
            if extra in offsets:
                return
            offsets.append(extra)

    def process(self, pcm):
        raw = np.frombuffer(pcm, dtype="<i2")
        if len(raw) != FRAME:
            raise ValueError("expected 20ms microphone frame")
        ref = bytes(self.far[:640]).ljust(640, b"\0")
        del self.far[:640]
        far = np.frombuffer(ref, dtype="<i2")
        self.played[:-FRAME] = self.played[FRAME:]
        self.played[-FRAME:] = far
        self.raw[:-FRAME] = self.raw[FRAME:]
        self.raw[-FRAME:] = raw
        self.original = rms(raw)
        self.count += 1
        if self.count % 2 == 0:
            self.echo = self._correlation()
            # A matching vowel can give a single high correlation. Require
            # a consistent delay before treating an isolated input as echo.
            if self.echo > 0.75:
                stable = len(self.lags) > 1 and abs(self.lags[-1] - self.lags[-2]) <= 32
                self.echo_hits = self.echo_hits + 1 if stable else 1
            else:
                self.echo_hits = max(0, self.echo_hits - 1)
        if self.shift:
            end = len(self.played) - self.shift
            far = self.played[end - FRAME : end].astype(np.int16)
        clean = self.aec.process(raw, far)
        self.precise = False
        # Some USB terminals already remove their own output. Running another
        # suppressor over an isolated mic can erase the first word of a question.
        if rms(far) > 150 and self.original < 80:
            self.quiet += 1
        # An already echo-cancelled USB mic can share a vowel with the far
        # end for two blocks. Re-enabling the suppressor on that alone
        # erases the next syllable. Demand a fitted path, high correlation
        # or several consistent observations before leaving isolation.
        strong_path = self.shadow is not None or self.echo > 0.92
        if self.echo_hits >= (2 if not self.isolated or strong_path else 5):
            self.isolated = False
            self.quiet = 0
        elif self.count >= 24 and self.quiet >= 12 and not self.shadow:
            self.isolated = True
        if self.isolated:
            clean = raw
        elif self.shadow:
            estimate = np.zeros(FRAME, np.float32)
            for lag, gain in self.shadow:
                k = len(self.played) - lag
                estimate += gain * self.played[k - FRAME : k]
            diff = raw - estimate
            # Require persistent mismatch. A single loud near-end syllable
            # can arrive while the previous correlation is still high.
            err = rms(diff)
            if self.echo > 0.89 and err > max(160, self.original * 0.42):
                self.bad_frames += 1
            else:
                self.bad_frames = max(0, self.bad_frames - 1)
            if self.bad_frames >= 5:
                self.shadow = None
                self.bad_frames = 0
            elif err <= max(160, self.original * 1.6):
                clean = np.clip(diff, -32767, 32767).astype("<i2")
                self.precise = True
        self.near = rms(clean)
        return clean.tobytes()

    def consider(self, pcm, human, keyword):
        self.preroll.append(pcm)
        # Require voiced near-end energy independent of the speaker. The first
        # few frames allow the echo filter to settle. Voice preroll keeps initial syllables.
        clean = self.near >= 95 and self.near >= self.original * 0.12
        if human and clean and self.echo < (0.93 if self.precise else 0.72):
            self.consecutive += 1
        else:
            self.consecutive = max(0, self.consecutive - 2)
        if self.count < 12:
            return None
        if (keyword and self.echo < 0.56 and self.consecutive >= 1) or self.consecutive >= 6:
            return list(self.preroll)
        return None

    def residual(self, pcm):
        if self.tail <= 0:
            return pcm
        self.tail -= 1
        return self.process(pcm)
