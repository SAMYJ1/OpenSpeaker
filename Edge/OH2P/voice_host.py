"""Host for one explicitly paired, supervised OH2P voice trial.

The default host has no cloud client, recorder, microphone or speaker. Only an
operator can advance each phase. A new session never inherits a voice queue.
"""

import asyncio
import contextlib
import struct
import time
from dataclasses import dataclass

from Edge.OH2P.pair_trial import verify_material
from Edge.OH2P.receive_trial import address, context
from Edge.OH2P.voice_safety import Evidence

PROTOCOL = "openspeaker-oh2p/6"
HEADER = struct.Struct("!cIIH")
STATUS = struct.Struct("!4B4H4I4B")
Probe, Detect, Listen = 1, 2, 3
UPLINK = {b"S": 32, b"U": 0, b"P": 640}
DOWNLINK = {b"A": 2, b"B": 263, b"W": 1920, b"F": 0, b"H": 0, b"X": 0, b"Q": 0}


class Fault(Exception):
    pass


def check(ok):
    if not ok:
        raise Fault("音箱会话已安全停止")


class PacketStream:
    def __init__(self, reader, writer, *, uplink=UPLINK):
        self.uplink = uplink
        self.reader, self.writer = reader, writer
        self.sent = self.got = 0

    async def read(self):
        packet = await self.reader.readexactly(HEADER.size)
        kind, seq, epoch, size = HEADER.unpack(packet)
        check(self.uplink.get(kind) == size and 0 < epoch and self.got == seq < 65536)
        self.got += 1
        return kind, epoch, await self.reader.readexactly(size)

    def send(self, kind, epoch, payload=b""):
        check(DOWNLINK.get(kind) == len(payload) and self.sent < 65536)
        check(
            self.writer
            and not self.writer.is_closing()
            and self.writer.transport.get_write_buffer_size() < 24000
        )
        self.writer.write(HEADER.pack(kind, self.sent, epoch, len(payload)) + payload)
        self.sent += 1


@dataclass(frozen=True)
class Indicator:
    epoch: int
    mode: int
    why: int
    ready: int
    mic: int
    peaks: tuple
    captured: int
    sent: int
    output: int
    overlap: int
    last: int
    detail: int
    qualified: int
    detected: int

    @classmethod
    def decode(cls, epoch, data):
        check(len(data) == STATUS.size and epoch > 0)
        row = STATUS.unpack(data)
        a = cls(epoch, *row[:4], row[4:8], *row[8:])
        check(a.mode <= 3 and a.mic <= 2 and a.why <= 20 and a.last <= 20 and a.ready <= 1)
        check(a.qualified <= 7 and a.detected <= 7 and a.detected & ~a.qualified == 0)
        check(a.ready == (a.mode == 0 and a.why == 1))
        check(not a.mode or (a.mode, a.why) in [(1, 2), (2, 3), (3, 3), (3, 4)])
        check(
            max(a.peaks) <= 32768
            and a.captured <= 4000
            and a.sent <= a.captured
            and a.overlap <= a.captured
        )
        return a


class Conversation:
    """One wake, one transport. Drop speech instead of draining an old turn."""

    def __init__(self, pilot, epoch):
        self.owner = pilot
        self.epoch = epoch
        self.q = asyncio.Queue(maxsize=12)
        self.first = None
        self.count = 0
        self.live = True
        self.until = 0.0

    def feed(self, data):
        check(self.live and not self.q.full() and len(data) == 640)
        now = time.monotonic()
        if self.first is None:
            self.first = now
        check(abs((now - self.first) - self.count * 0.02) < 0.7 and self.count < 3050)
        self.count += 1
        self.q.put_nowait(data)

    async def read(self):
        check(self.live)
        x = await asyncio.wait_for(self.q.get(), 0.8)
        check(self.live)
        return x

    def pending(self):
        return max(0.0, self.until - time.monotonic())

    def write(self, pcm):
        check(
            self.live
            and self.owner.voice is self
            and len(pcm) == 1920
            and self.pending() < 0.12
            and not self.owner.evidence.locked
            and time.monotonic() - self.owner.updated <= 0.8
        )
        self.owner.wire.send(b"W", self.epoch, pcm)
        self.until = max(self.until, time.monotonic()) + 0.02

    def flush(self):
        if self.live and self.owner.voice is self:
            self.owner.wire.send(b"F", self.epoch)
            self.until = 0.0

    def native_heard(self):
        if self.live and self.owner.voice is self:
            self.owner.evidence.heard = True

    def discard(self):
        self.live = False
        while not self.q.empty():
            self.q.get_nowait()
        self.until = 0.0


class Pilot:
    protocol = PROTOCOL
    uplink = UPLINK

    def __init__(self, notify, respond=None, *, evidence=None):
        self.evidence = evidence or Evidence()
        self.notify, self.respond = notify, respond
        self.state = self.voice = self.job = self.wire = None
        self.requested = None
        self.ignored = 0
        self.updated = 0
        self.names = b""
        self.done = asyncio.Event()
        self.claimed = False
        self.complete = False
        self.error = False
        self.server = None

    def arm(self, mode, mic, names=b""):
        s = self.state
        if (
            not self.wire
            or self.done.is_set()
            or self.complete
            or self.error
            or not s
            or self.evidence.locked
            or not s.ready
            or self.requested
            or self.voice
            or time.monotonic() - self.updated > 0.8
            or mode not in (Probe, Detect, Listen)
            or mic not in range(3)
        ):
            return False
        if mode != Probe and not s.qualified & (1 << mic):
            return False
        if mode == Listen and (not s.detected & (1 << mic) or self.respond is None):
            return False
        if not isinstance(names, bytes) or len(names) not in (0, 261) or mode == Probe and names:
            return False
        if mode == Listen and self.names != names:
            return False
        self.names = names
        self.requested = (s.epoch, mode, mic)
        self.wire.send(b"B" if names else b"A", s.epoch, bytes([mode, mic]) + names)
        return True

    def drop(self):
        if self.voice:
            self.voice.discard()
        self.voice = None
        if self.job:
            self.job.cancel()
        self.job = None

    def stop(self):
        if self.requested:
            self.ignored = self.requested[0]
            self.drop()
            self.wire.send(b"X", self.ignored)

    def finish(self):
        if self.complete:
            return
        self.drop()
        if self.wire:
            self.ignored = self.state.epoch if self.state else 0
            self.wire.send(b"Q", self.ignored)
            self.complete = True
        else:
            self.done.set()

    def _status(self, kind, epoch, data):
        check(kind == b"S")
        return Indicator.decode(epoch, data)

    def receive(self, kind, epoch, data):
        if kind in (b"S", b"T"):
            s = self._status(kind, epoch, data)
            check(not self.state or s.epoch >= self.state.epoch)
            self.evidence.update(s)
            if self.evidence.locked or (self.voice and (s.mode != Listen or s.why != 4)):
                # Cancel even when the last event precedes the epoch change.
                self.drop()
                if self.requested and self.requested[0] == s.epoch:
                    self.requested = None
                    self.wire.send(b"X", s.epoch)
            if not self.state or s.epoch != self.state.epoch:
                self.drop()
                self.requested = None
            if s.mode:
                check(not self.evidence.locked and not s.last and not s.detail)
                check(self.requested == (s.epoch, s.mode, s.mic))
            self.state = s
            self.updated = time.monotonic()
            self.notify("state", s)
            return
        if self.evidence.locked or time.monotonic() - self.updated > 0.8:
            self.drop()
            raise Fault("状态过期或已禁麦，丢弃语音")
        if epoch <= self.ignored:
            return
        s = self.state
        check(
            s
            and s.epoch == epoch
            and s.mode == Listen
            and s.why == 4
            and self.requested == (epoch, Listen, s.mic)
        )
        if kind == b"U":
            check(self.voice is None and self.respond is not None)
            self.voice = Conversation(self, epoch)
            self.job = asyncio.create_task(self._run(self.voice))
            self.notify("wake", epoch)
        else:
            check(kind == b"P" and self.voice is not None)
            self.voice.feed(data)

    async def _run(self, voice):
        try:
            await self.respond(voice)
        except asyncio.CancelledError:
            raise
        except (OSError, Fault, TimeoutError, RuntimeError, ValueError):
            self.error = True
        finally:
            if voice.live:
                self.job = None
                try:
                    self.stop()
                except (Fault, OSError):
                    self.error = True
                    if self.wire:
                        self.wire.writer.close()

    async def beat(self, window):
        while window.remaining() > 0:
            self.wire.send(b"H", self.state.epoch if self.state else 0)
            await asyncio.wait_for(self.wire.writer.drain(), 0.35)
            await asyncio.sleep(0.25)
        raise Fault("本轮许可已到期")

    async def listen(self, root, window, target, host="127.0.0.1", port=0):
        verify_material(root, window, target)
        return await self._listen(root / "host", window, target, host, port)

    async def _listen(self, folder, window, target, host, port):
        check(host == "127.0.0.1" or target == f"{address(host)}:{port}")
        check(self.server is None and not self.claimed and window.may_start())
        tls, pin = context(folder)
        tls.set_alpn_protocols([self.protocol])

        async def accept(reader, writer):
            peer = writer.get_extra_info("ssl_object")
            if (
                self.claimed
                or self.done.is_set()
                or not window.may_start()
                or not peer
                or peer.selected_alpn_protocol() != self.protocol
                or peer.getpeercert(True) != pin
            ):
                writer.close()
                return
            self.claimed = True
            self.server.close()
            self.wire = PacketStream(reader, writer, uplink=self.uplink)
            job = asyncio.create_task(self.beat(window))

            def ended(_):
                if not self.done.is_set():
                    writer.close()

            job.add_done_callback(ended)
            try:
                deadline = time.monotonic() + 300.0
                while not self.complete:
                    limit = min(1.5, window.remaining(), deadline - time.monotonic())
                    check(limit > 0 and not job.done())
                    record = await asyncio.wait_for(self.wire.read(), limit)
                    check(window.remaining() > 0)
                    self.receive(*record)
                await asyncio.wait_for(writer.drain(), 0.3)
            except (OSError, Fault, TimeoutError, asyncio.IncompleteReadError):
                if not self.complete:
                    self.error = True
            finally:
                self.drop()
                self.wire = None
                job.cancel()
                await asyncio.gather(job, return_exceptions=True)
                writer.close()
                self.done.set()

        self.server = await asyncio.start_server(
            accept,
            address(host),
            port,
            ssl=tls,
            ssl_handshake_timeout=3,
            ssl_shutdown_timeout=0.3,
            limit=24576,
            backlog=2,
        )
        return self.server.sockets[0].getsockname()[:2]

    async def close(self):
        self.drop()
        if self.server:
            self.server.close()
        if self.wire:
            writer = self.wire.writer
            with contextlib.suppress(OSError, Fault, TimeoutError):
                self.finish()
                await asyncio.wait_for(writer.drain(), 0.3)
            writer.close()
        if self.claimed:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.done.wait(), 1)
        self.done.set()
        if self.server:
            await self.server.wait_closed()
