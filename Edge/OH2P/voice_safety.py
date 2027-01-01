"""Stateful RC6 evidence, independent of the acoustic wake detector.

A marker edge has no polarity. Native and mute signals may coincide. Only an
explicit release can lift the local veto. Silence, disconnect and absence of a
marker cannot assert the state of the physical switch.
"""

import time

MUTED, RESTORED, NATIVE = 5, 6, 7
MUTE_EDGE, NATIVE_EDGE = 20, 21
MAX_GAP = 0.8
MIN_HOLD = 5.0


class Evidence:
    def __init__(self):
        self.mute = "unconfirmed"
        self.heard = self.native = False
        self.state = None
        self.edge = self.released = self.verified = self.violation = False
        self.counters = self.start = self.previous = None
        self.held = 0.0

    @property
    def control(self):
        if self.heard:
            return "native_confirmed" if self.native else "native_heard"
        return "native_signal" if self.native else "unconfirmed"

    @property
    def locked(self):
        return self.violation or self.mute in ("reported", "edge")

    def _begin_hold(self):
        self.start = self.previous = self.counters = None
        self.held = 0.0
        self.verified = self.released = False

    def _observe_hold(self, state, now):
        counts = (state.captured, state.sent, state.output, state.overlap)
        if self.counters is None:
            self.counters = counts
        if self.counters != counts or state.mode:
            self.violation = True
            self.verified = False
        if state.why == MUTED and not self.violation:
            # Do not bridge a missing interval with the last known reading.
            if self.previous is None or not 0 < now - self.previous <= MAX_GAP:
                self.start = now
            self.held = now - self.start
            self.verified = self.held >= MIN_HOLD
            self.previous = now
        else:
            self.previous = None

    def update(self, state, *, now=None):
        if self.state is state:
            return
        now = time.monotonic() if now is None else now
        if state.mode and (
            not self.state or self.state.epoch != state.epoch or not self.state.mode
        ):
            self.heard = self.native = self.edge = False
            if not self.locked:
                self.mute = "unconfirmed"
                self._begin_hold()
        previous = self.state
        self.state = state
        flags = (state.why, state.last)
        if NATIVE in flags or state.detail == NATIVE_EDGE:
            self.native = True
        edge = state.detail == MUTE_EDGE
        if MUTED in flags:
            if not self.locked:
                self._begin_hold()
            self.mute = "reported"
        elif state.mode == 0 and (
            state.why == RESTORED
            or (state.last == RESTORED and previous is not None and previous.last != RESTORED)
        ):
            # Detail may still carry 20 from a stopped child after recovery.
            self.released = self.released or self.locked
            self.mute = "released"
        elif edge and not self.edge and not self.locked:
            self._begin_hold()
            self.mute = "edge"
        self.edge = edge
        if self.locked or self.released:
            self._observe_hold(state, now)
