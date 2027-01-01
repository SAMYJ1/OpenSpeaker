"""Offline regression for the Mac RC6 pilot. No input device, network or recordings."""

import argparse
import asyncio
import json
from pathlib import Path

import numpy as np

from Edge.OH2P.voice_session import local_response


class EndOfTest(Exception):
    pass


class AcousticFixture:
    """Acoustic propagation in synthetic 20 ms blocks at the receiver boundary."""

    def __init__(self, question, followup, delay_ms, gain, second, *, noise=0.0, attenuation=1.0):
        self.ring = np.zeros(320 * 1150, np.float32)
        self.index = 0
        self.delay = delay_ms * 16
        self.gain = gain
        self.written = 0
        if noise:
            self.ring[:] = np.random.default_rng(46).normal(0, noise, len(self.ring))
        for tick, source in [(22, question), (510, followup)]:
            if tick == 510 and not second:
                break
            start = tick * 320
            self.ring[start : start + len(source)] += source * attenuation

    def pending(self):
        return 0.0

    async def read(self):
        if self.index >= 950:
            raise EndOfTest
        start = self.index * 320
        self.index += 1
        return np.rint(self.ring[start : start + 320]).clip(-32768, 32767).astype("<i2").tobytes()

    def write(self, data):
        k = self.index * 320 + self.delay
        audio = downsample(data)
        self.ring[k : k + 320] += audio * self.gain
        self.ring[k + 665 : k + 985] += audio * self.gain * 0.22
        self.written += 1


def downsample(pcm):
    return np.frombuffer(pcm, dtype="<i2").reshape(-1, 3).mean(axis=1).astype("f4")


async def verify(assets):
    with local_response(assets) as (reply, _):
        first, second = map(downsample, reply.phrases)
        rows = []
        for ms, gain, noise, level in [
            (0, 0, 0, 1.0),
            (650, 0.15, 0, 1.0),
            (940, 0.05, 0, 0.12),
            (1200, 0.08, 1.8, 0.016),
            (1700, 0.10, 0, 1.0),
        ]:
            for again in (False, True):
                test = AcousticFixture(
                    second, first, ms, gain, again, noise=noise, attenuation=level
                )
                events = []
                reply.notify = lambda s, events=events, test=test: events.append((test.index, s))
                try:
                    await reply(test)
                except EndOfTest:
                    pass
                times = [t for t, key in events if key == "reply"]
                expected = sum(len(x) for x in reply.phrases[: 1 + int(again)]) // 1920
                ok = (
                    len(events) == len(times) == 1 + int(again)
                    and 90 < times[0] < 265
                    and (not again or 600 < times[-1] < 860)
                    and test.written == expected
                )
                rows.append(
                    {
                        "delay_ms": ms,
                        "mix": gain,
                        "input_turns": 1 + int(again),
                        "responses": len(times),
                        "output_frames": test.written,
                        "passed": ok,
                    }
                )
        return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--assets", type=Path, required=True)
    result = asyncio.run(verify(p.parse_args().assets))
    print(json.dumps(result, indent=2))
    if not all(row["passed"] for row in result):
        raise SystemExit(1)
