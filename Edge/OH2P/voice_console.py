"""Local operator interface. Its input contains no audio, text queries or credentials."""

import asyncio
import contextlib
import json
import re
import time

from Edge.OH2P.voice_host import Fault, Listen, Pilot, Probe, check
from Edge.OH2P.voice_safety import Evidence


class Operator:
    def __init__(self):
        self.state = None
        self.evidence = Evidence()
        self.peaks = [0] * 4
        self.used = 0
        self.since = 0.0

    def update(self, state):
        self.state = state
        self.evidence.update(state)
        self.since = time.monotonic()
        if state.mode == Probe or state.last == 20:
            self.peaks = list(state.peaks)
        return {
            "epoch": state.epoch,
            "mode": state.mode,
            "verified": self.evidence.verified,
            "held": min(5000, int(1000 * self.evidence.held)),
            "locked": self.evidence.locked,
            "released": self.evidence.released,
            "violation": self.evidence.violation,
            "why": state.why,
            "ready": bool(state.ready and not self.evidence.locked),
            "mute": self.evidence.mute,
            "control": self.evidence.control,
            "mic": state.mic,
            "peaks": self.peaks,
            "frames": state.captured,
            "sent": state.sent,
            "played": state.output,
            "overlap": state.overlap,
            "last": state.last,
            "detail": state.detail,
            "mask": state.qualified,
            "detected": state.detected,
        }

    def choose(self, line):
        m = re.fullmatch(r"arm ([1-9][0-9]{0,7}) ([123]) ([012])", line)
        if (
            not m
            or self.evidence.locked
            or not self.state
            or not self.state.ready
            or time.monotonic() - self.since > 0.8
        ):
            return None
        epoch, mode, mic = map(int, m.groups())
        s = self.state
        if epoch != s.epoch or epoch <= self.used:
            return None
        if mode != Probe and not s.qualified & (1 << mic):
            return None
        if mode == Listen and not s.detected & (1 << mic):
            return None
        self.used = epoch
        return mode, mic


def request(op, line, encode):
    command, sep, name = line.partition("|")
    if not sep or "|" in name or len(name) > 96:
        return None
    try:
        words = encode(name) if name else b""
    except (KeyError, ValueError):
        return None
    choose = op.choose(command)
    return (*choose, words) if choose else None


async def operate(panel, root, window, target, reply, encode, record=None, *, bind=None):
    """Run one short-lived local panel and one pinned TLS client. No retry.

    The caller supplies the private session, keeps the time window alive and
    deletes its own temporary volume after this coroutine has closed.
    """
    ui = await asyncio.create_subprocess_exec(
        str(panel),
        "--paired-panel",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=1024,
    )
    operator = Operator()
    started = None

    def notify(key, value):
        nonlocal started
        if key == "state":
            if started is None:
                started = time.monotonic()
            obj = operator.update(value)
            obj["seconds"] = max(0, int(min(300 + started - time.monotonic(), window.remaining())))
            check(ui.returncode is None and ui.stdin.transport.get_write_buffer_size() < 16384)
            ui.stdin.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("ascii"))
            if record is not None:
                record(obj)

    pilot = Pilot(notify, reply, evidence=operator.evidence)

    async def buttons():
        while True:
            raw = await ui.stdout.readline()
            if not raw or raw == b"quit\n":
                pilot.finish()
                return
            if raw == b"stop\n":
                pilot.stop()
                continue
            result = request(operator, raw.decode("utf-8").rstrip("\n"), encode)
            if not result or not pilot.arm(*result):
                if result:
                    operator.used = 0
                ui.stdin.write(b'{"problem":1}\n')

    async def countdown():
        while window.remaining() > 0:
            if not pilot.claimed and not window.may_start():
                break
            await asyncio.sleep(0.2)
        raise Fault("配对时间已到")

    tasks = []
    try:
        host, port = target.rsplit(":", 1)
        if bind is not None:
            # Private emulator lab. Only the loopback listener may override
            # the embedded RFC1918 address. No remote redirection.
            check(bind[0] == "127.0.0.1")
            host, port = bind
        await pilot.listen(root, window, target, host, int(port))
        tasks = [asyncio.create_task(coro) for coro in [buttons(), countdown(), pilot.done.wait()]]
        complete, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for job in complete:
            job.result()
        return pilot.claimed and pilot.complete and not pilot.error
    finally:
        for job in tasks:
            job.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pilot.close()
        if ui.returncode is None:
            with contextlib.suppress(OSError):
                ui.stdin.close()
            try:
                await asyncio.wait_for(ui.wait(), 2)
            except TimeoutError:
                ui.terminate()
                await ui.wait()
