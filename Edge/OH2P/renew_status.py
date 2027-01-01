"""RC7-only independent safety telemetry; never infer physical mute from silence."""

import struct
import time
from dataclasses import dataclass

from Edge.OH2P.voice_host import check
from Edge.OH2P.voice_safety import MAX_GAP, MIN_HOLD, Evidence

EXTRA = struct.Struct("!4B2H10I")


@dataclass(frozen=True)
class Signals:
    version: int
    mic: int
    marker: int
    flags: int
    led: int
    read_ms: int
    sample: int
    mutes: int
    releases: int
    native: int
    on_ms: int
    off_ms: int
    native_ms: int
    now_ms: int
    stable_ms: int
    age_ms: int

    @property
    def locked(self):
        return bool(self.flags & 8)

    @property
    def verified(self):
        return bool(self.flags & 16)

    @property
    def reported(self):
        return bool(self.flags & 32)

    @property
    def released(self):
        return bool(self.flags & 64)

    @property
    def known(self):
        return (
            self.mic <= 1
            and self.marker <= 1
            and self.led <= 999
            and not self.flags & 1
            and self.sample > 0
            and self.read_ms <= 450
            and self.age_ms <= 625
        )

    @property
    def clear(self):
        return self.known and self.mic == self.marker == self.led == 0 and not self.flags & 6

    @classmethod
    def decode(cls, raw):
        check(len(raw) == EXTRA.size)
        s = cls(*EXTRA.unpack(raw))
        check(
            s.version == 7
            and not (s.flags & 128)
            and s.mic in (0, 1, 255)
            and s.marker in (0, 1, 255)
        )
        check(
            (s.led <= 999 or s.led == 65535)
            and s.stable_ms <= 5000
            and s.now_ms <= 301000
            and s.sample <= 1200
        )
        check(max(s.on_ms, s.off_ms, s.native_ms) <= s.now_ms)
        check(s.reported == bool(s.known and s.mic == s.marker == 1 and s.led == 7 and s.flags & 4))
        check(s.locked != s.released and s.verified == (s.stable_ms == 5000))
        if s.reported or s.mic == 1 or s.marker == 1 or s.led == 7:
            check(s.locked)
        if s.released:
            check(s.verified and s.releases > 0 and s.off_ms >= s.on_ms)
        return s


class PanelHistory(Evidence):
    """Merge independent counters without treating RC6's reason field as proof."""

    def __init__(self):
        super().__init__()
        self.extra = None
        self.proved = False
        self.last_sample = None
        self.last_report = None

    def ingest(self, state, raw, now=None):
        now = time.monotonic() if now is None else now
        s = Signals.decode(raw)
        prev = self.extra
        if (
            self.last_report is not None
            and prev is not None
            and prev.locked
            and (now < self.last_report or now - self.last_report > MAX_GAP)
        ):
            self.proved = self.verified = False
            self.previous = None
            self.held = 0.0
        self.last_report = now
        if prev is not None:
            check(
                all(
                    getattr(s, n) >= getattr(prev, n)
                    for n in (
                        "sample",
                        "mutes",
                        "releases",
                        "native",
                        "on_ms",
                        "off_ms",
                        "native_ms",
                        "now_ms",
                    )
                )
            )
        else:
            check(s.locked)
        if state.mode or state.ready:
            check(s.clear and s.released and not s.locked)
        if (
            state.mode
            and not self.locked
            and not self.violation
            and (not self.state or not self.state.mode)
        ):
            self.heard = self.native = False
        if (
            (prev and s.native > prev.native)
            or state.detail in (21, 23)
            or 7 in (state.why, state.last)
        ):
            self.native = True
        if s.locked and (not prev or not prev.locked or s.mutes > prev.mutes):
            baseline = self.counters if prev and prev.locked else None
            self._begin_hold()
            self.counters = baseline
            self.proved = False
            self.last_sample = None
        self.state = state
        self.extra = s
        if s.locked:
            self.mute = (
                "reported"
                if s.reported
                else (
                    "edge" if s.mutes or s.releases or state.detail in (20, 23) else "unconfirmed"
                )
            )
            counts = (state.captured, state.sent, state.output, state.overlap)
            if self.counters is None:
                self.counters = counts
            if self.counters != counts or state.mode:
                self.violation = True
                self.verified = self.proved = False
            if self.proved and not s.verified:
                self.verified = self.proved = False
                self.previous = None
                self.held = 0.0
            if not s.reported or self.violation:
                self.previous = None
                if not self.proved:
                    self.held = 0.0
            elif s.sample != self.last_sample:
                if self.previous is None or not 0 < now - self.previous <= MAX_GAP:
                    self.start = now
                    self.verified = self.proved = False
                self.previous = now
                self.last_sample = s.sample
                self.held = min(now - self.start, s.stable_ms / 1000)
                if self.held >= MIN_HOLD and s.verified:
                    self.proved = self.verified = True
            self.released = False
        elif s.released:
            before = prev is not None and prev.locked
            if before and (
                not self.proved or not s.clear or s.releases == prev.releases and prev.off_ms == 0
            ):
                self.violation = True
            if before and self.counters != (
                state.captured,
                state.sent,
                state.output,
                state.overlap,
            ):
                self.violation = True
            self.released = self.proved and not self.violation
            self.verified = self.released
            self.mute = "released" if self.released else "unconfirmed"
        check(not state.mode or not self.locked)

    @property
    def locked(self):
        return self.violation or self.extra is None or self.extra.locked or not self.released

    def update(self, state, *, now=None):
        # The transport must deliver a single, atomic RC7 status per snapshot.
        check(self.state is state)

    def details(self):
        if not self.extra:
            return {}
        s = self.extra
        return {
            "board": {
                "known": s.known,
                "elapsed": s.now_ms,
                "readMs": s.read_ms,
                "sourceMic": s.mic,
                "sourceMark": s.marker,
                "sourceLED": s.led,
                "currentMute": s.reported,
                "deviceHold": s.stable_ms,
                "muteEdges": s.mutes,
                "releaseEdges": s.releases,
                "wakeEdges": s.native,
                "muteAt": s.on_ms,
                "releaseAt": s.off_ms,
                "wakeAt": s.native_ms,
                "sensorAge": s.age_ms,
                "deviceLocked": s.locked,
                "sourceSequence": s.sample,
            }
        }
