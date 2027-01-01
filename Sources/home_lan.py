"""Home speaker control link. Only an on-speaker wake yields a voice terminal."""

import asyncio
import contextlib
import hashlib
import ipaddress
import re
import socket
import struct
import subprocess
import time
from collections import deque
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from paired import make_context, private_ip
from session import BridgeError

ALPN = "openspeaker-oh2p/8"
PORT = 48537
DISCOVERY = 48538
HEADER = struct.Struct("!cIIH")
STATUS = struct.Struct("!4B4H4I4B")
BOARD = struct.Struct("!4B2H10I")
FRAME = 1920
UP = {b"T": 80, b"U": 0, b"P": 640}
DOWN = {b"W": FRAME, b"H": 0, b"X": 0, b"F": 0, b"A": 2, b"B": 263, b"Q": 0}


def ensure(ok):
    if not ok:
        raise BridgeError("音箱连接状态已变化，等候网络恢复。")


class RoomAudio:
    """One conversation. No retained audio across mute, reconnect or task changes."""

    def __init__(self, link, epoch):
        self.link = link
        self.epoch = epoch
        self.input = deque()
        self.output = bytearray()
        self.next_frame = 0.0
        self.started = self.last_write = self.last_sent = None
        self.render = None
        self.frames = self.late = self.max_gap_ms = self.padded = 0
        self.live = True

    def meters(self):
        return {
            "frames": self.frames,
            "late": self.late,
            "maxGapMs": self.max_gap_ms,
            "padded": self.padded,
        }

    def can_send(self):
        return (
            self.live
            and self.link.voice is self
            and self.epoch == self.link.epoch
            and self.link.sending
            and time.monotonic() - self.link.last < 1.0
        )

    def alive(self):
        return self.can_send()

    def open(self):
        ensure(self.can_send())

    def discard_input(self):
        self.input.clear()

    def read(self):
        return self.input.popleft() if self.can_send() and self.input else None

    def feed(self, data):
        ensure(self.can_send() and len(self.input) < 45 and len(data) == 640)
        self.input.append(data)

    def write(self, pcm):
        if not self.can_send():
            return
        ensure(len(pcm) % 2 == 0 and len(self.output) + len(pcm) <= 96000 * 10)
        if not pcm:
            return
        now = time.monotonic()
        if not self.output and (self.last_write is None or now > self.next_frame + 0.005):
            self.started = now
            self.last_sent = None
            self.next_frame = 0.0
        self.last_write = now
        self.output.extend(pcm)

    def pending(self):
        if not self.can_send():
            return 0.0
        return len(self.output) / 96000 + max(0.0, self.next_frame - time.monotonic())

    def pump(self, now):
        if not self.output or not self.can_send():
            return
        # RTC yields variable blocks. Only an idle final fragment needs padding.
        idle = now - self.last_write >= 0.075
        if len(self.output) < FRAME and not idle:
            return
        # Prime at most 120 ms. Keep up to 98 ms (five frames) in flight,
        # leaving one slot free in the speaker's revocable queue. The
        # hardware mixer still holds at most 30 ms; flush can revoke the rest.
        if self.started is not None:
            if len(self.output) < 6 * FRAME and not idle and now - self.started < 0.12:
                return
            self.started = None
        lead = self.next_frame - now
        if lead > 0.078001:
            return
        if self.last_sent is not None:
            self.max_gap_ms = max(self.max_gap_ms, round((now - self.last_sent) * 1000))
            if lead < -0.001:
                self.late += 1
        self.padded += max(0, FRAME - len(self.output)) // 2
        self.last_sent = now
        self.frames += 1
        block = bytes(self.output[:FRAME]).ljust(FRAME, b"\0")
        del self.output[:FRAME]
        self.link.send(b"W", self.epoch, block)
        if self.render:
            self.render(block, max(0.0, lead))
        self.next_frame = max(now, self.next_frame) + 0.02

    def flush(self):
        if self.can_send():
            self.link.send(b"F", self.epoch)
        self.next_frame = 0.0
        self.started = self.last_write = self.last_sent = None
        self.output.clear()

    def end_call(self):
        """Revoke this epoch before any slow RTC teardown or task receipt."""
        if not self.live or self.link.voice is not self:
            return
        send_end = self.can_send()
        self.close()
        self.link.ignored = max(self.link.ignored, self.epoch)
        # The pending set still owns the cleanup job. A new status must not cancel it.
        self.link.voice = self.link.job = None
        if send_end:
            with contextlib.suppress(OSError, BridgeError):
                self.link.send(b"X", self.epoch)

    def close(self):
        self.live = False
        self.flush()
        self.render = None
        self.input.clear()


class Link:
    """Own packet sequencing and cancel an interrupted session before the next wake."""

    def __init__(self, writer, on_wake, emit):
        self.writer, self.on_wake, self.emit = writer, on_wake, emit
        self.sent = self.received = self.epoch = 0
        self.last = time.monotonic()
        self.sending = False
        self.voice = self.job = None
        self.pending = set()
        self.info = None
        self.closed = False
        self.ignored = 0
        self.phase = None

    def send(self, kind, epoch, data=b""):
        ensure(
            DOWN.get(kind) == len(data)
            and not self.closed
            and not self.writer.is_closing()
            and self.writer.transport.get_write_buffer_size() < 48000
            and self.sent < 0xFFFFFFFF
        )
        self.writer.write(HEADER.pack(kind, self.sent, epoch, len(data)) + data)
        self.sent += 1

    def offer(self, mic, words):
        ensure(mic in range(3) and isinstance(words, bytes) and len(words) in (0, 261))
        if self.voice:
            self.drop()
        self.send(b"B" if words else b"A", max(1, self.epoch), bytes([3, mic]) + words)

    def drop(self):
        if self.voice:
            self.ignored = max(self.ignored, self.voice.epoch)
            self.voice.close()
            self.voice = None
        if self.job:
            self.job.cancel()
            self.job = None

    async def close(self):
        self.closed = True
        self.drop()
        if self.pending:
            await asyncio.gather(*tuple(self.pending), return_exceptions=True)

    async def _run(self, io):
        try:
            await self.on_wake(io)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - terminate this voice turn, not the household service
            self.emit(
                "homeError",
                str(exc) if isinstance(exc, BridgeError) else "本轮语音已结束，可再次唤醒。",
            )
        finally:
            if self.voice is io:
                self.job = None
                self.drop()
                if not self.closed:
                    with contextlib.suppress(OSError, BridgeError):
                        self.send(b"X", io.epoch)

    def status(self, epoch, data):
        row = STATUS.unpack_from(data)
        mode, why, ready, channel = row[:4]
        ensure(
            self.epoch <= epoch
            and mode in (0, 3)
            and why <= 20
            and ready <= 1
            and channel < 3
            and ((mode == 3) == (why in (3, 4)))
        )
        (
            ver,
            mic,
            mark,
            flags,
            led,
            read_ms,
            seq,
            mute,
            release,
            native,
            _,
            _,
            _,
            elapsed,
            _,
            age,
        ) = BOARD.unpack_from(data, 32)
        ensure(ver == 8 and mic in (0, 1, 255) and mark in (0, 1, 255) and not flags & 128)
        clear = (
            mic == mark == led == 0
            and not flags & 47
            and bool(flags & 64)
            and seq > 0
            and read_ms <= 450
            and age <= 625
        )
        muted = bool(flags & 8) or mic == 1 or mark == 1 or led == 7
        if mode != 0:
            ensure(clear)
        sending = mode == 3 and why == 4
        self.last = time.monotonic()
        if self.voice and (epoch != self.epoch or not sending):
            self.drop()
        self.epoch = epoch
        self.sending = sending
        phase = (
            "muted"
            if muted
            else "native"
            if why == 7
            else "conversation"
            if sending
            else "standby"
            if mode == 3
            else "quiet"
            if why in (0, 1, 6, 12)
            else "level"
            if why == 10
            else "recovering"
        )
        # Only numeric diagnostics. Never send captured samples to the GUI.
        self.info = {
            "epoch": epoch,
            "mode": mode,
            "why": why,
            "channel": channel,
            "phase": phase,
            "mic": mic,
            "mark": mark,
            "led": led,
            "uptime": elapsed,
            "mutes": mute,
            "releases": release,
            "native": native,
            "captured": row[8],
            "up": row[9],
            "down": row[10],
            "overlap": row[11],
            "last": row[12],
            "detail": row[13],
        }
        self.emit("homeBoard", self.info)
        if self.phase != phase:
            self.phase = phase
            self.emit("home", phase)

    def receive(self, k, epoch, data):
        ensure(UP.get(k) == len(data) and epoch > 0)
        if k == b"T":
            self.status(epoch, data)
            return
        if epoch <= self.ignored:
            return
        ensure(self.sending and self.epoch == epoch and time.monotonic() - self.last < 1.0)
        if k == b"U":
            ensure(self.voice is None and self.on_wake is not None)
            self.voice = RoomAudio(self, epoch)
            self.job = asyncio.create_task(self._run(self.voice))
            self.pending.add(self.job)
            self.job.add_done_callback(self.pending.discard)
        else:
            ensure(self.voice is not None)
            self.voice.feed(data)

    async def incoming(self, reader):
        while True:
            kind, seq, epoch, size = HEADER.unpack(await reader.readexactly(HEADER.size))
            ensure(seq == self.received < 0xFFFFFFFF and UP.get(kind) == size)
            self.received += 1
            self.receive(kind, epoch, await reader.readexactly(size))

    async def output_loop(self):
        beat = 0.0
        while True:
            now = time.monotonic()
            ensure(now - self.last < 1.35)
            if self.voice:
                self.voice.pump(now)
            if now >= beat:
                self.send(b"H", self.epoch)
                await asyncio.wait_for(self.writer.drain(), 0.4)
                beat = now + 0.24
            await asyncio.sleep(0.005 if self.voice else 0.04)

    async def serve(self, reader, mic, words):
        self.offer(mic, words)
        jobs = [asyncio.create_task(self.incoming(reader)), asyncio.create_task(self.output_loop())]
        try:
            done, _ = await asyncio.wait(jobs, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                job.result()
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            await self.close()


def interfaces(text):
    result = []
    for block in re.split(r"(?m)(?=^[^\s])", text):
        head = re.match(r"en\d+: flags=[0-9a-fA-F]+<([^>]+)>", block)
        if not head or not {"UP", "RUNNING", "BROADCAST"} <= set(head[1].split(",")):
            continue
        if not re.search(r"(?m)^\s*status: active\s*$", block):
            continue
        for addr, mask, target in re.findall(
            r"\binet ([\d.]+) netmask (0x[0-9a-fA-F]{8}) broadcast ([\d.]+)", block
        ):
            try:
                netmask = str(ipaddress.IPv4Address(int(mask, 16)))
                net = ipaddress.IPv4Interface((private_ip(addr), netmask)).network
                if net.prefixlen > 30 or not any(
                    net.subnet_of(ipaddress.IPv4Network(x))
                    for x in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
                ):
                    continue
                if str(net.broadcast_address) != target or addr in (
                    target,
                    str(net.network_address),
                ):
                    continue
                if (addr, target) not in result:
                    result.append((addr, target))
            except ValueError:
                continue
    return result


def local_networks():
    r = subprocess.run(
        ["/sbin/ifconfig", "-a"],
        capture_output=True,
        text=True,
        check=True,
        timeout=4,
        env={"PATH": "/usr/bin:/bin:/sbin", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL,
    )
    return interfaces(r.stdout)


class Receiver:
    def __init__(self, identity, handler, emit, words=b"", mic=0):
        self.handler, self.emit = handler, emit
        self.words, self.mic = words, mic
        self.tls, self.pin = make_context(identity)
        self.tls.set_alpn_protocols([ALPN])
        cert = x509.load_pem_x509_certificate((Path(identity) / "host.pem").read_bytes())
        self.beacon = b"OSH8" + hashlib.sha256(cert.public_bytes(Encoding.DER)).digest()[:16]
        self.link = self.session = None
        self.listeners = {}
        self.stopped = False

    def configure(self, mic, words):
        self.mic, self.words = mic, words
        if self.link:
            self.link.offer(mic, words)

    async def accept(self, r, w):
        tls = w.get_extra_info("ssl_object")
        if (
            self.stopped
            or self.session
            or not tls
            or tls.selected_alpn_protocol() != ALPN
            or tls.getpeercert(True) != self.pin
        ):
            w.close()
            return
        self.session = asyncio.current_task()
        self.link = Link(w, self.handler, self.emit)
        try:
            self.emit("home", "connected")
            await self.link.serve(r, self.mic, self.words)
        except (BridgeError, TimeoutError, OSError, asyncio.IncompleteReadError):
            pass
        finally:
            w.close()
            self.session = self.link = None
            if not self.stopped:
                self.emit("home", "searching")

    async def listen(self, addr="127.0.0.1", port=0):
        ensure(not self.stopped and addr not in self.listeners)
        server = await asyncio.start_server(
            self.accept,
            private_ip(addr),
            port,
            family=socket.AF_INET,
            ssl=self.tls,
            ssl_handshake_timeout=4,
            ssl_shutdown_timeout=0.4,
            limit=32768,
            backlog=3,
        )
        self.listeners[addr] = server
        return server.sockets[0].getsockname()[:2]

    async def close(self):
        self.stopped = True
        servers = list(self.listeners.values())
        self.listeners.clear()
        for server in servers:
            server.close()
        if self.session:
            running = self.session
            if self.link:
                with contextlib.suppress(BridgeError, OSError):
                    self.link.send(b"Q", self.link.epoch)
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
        for server in servers:
            await server.wait_closed()

    def announce(self, addr, dst):
        # No device list, address probing or DNS requests.
        ensure(addr in self.listeners)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind((addr, 0))
            sock.setblocking(False)
            sock.sendto(self.beacon, (dst, DISCOVERY))

    async def run(self, stop, networks=local_networks):
        self.emit("home", "searching")
        addrs = []
        refresh = 0
        try:
            while not stop.is_set():
                if time.monotonic() >= refresh:
                    try:
                        addrs = await asyncio.to_thread(networks)
                    except (subprocess.SubprocessError, OSError):
                        addrs = []
                    refresh = time.monotonic() + 4
                    for addr in set(self.listeners) - {a for a, _ in addrs}:
                        server = self.listeners.pop(addr)
                        server.close()
                        if self.link and self.link.writer.get_extra_info("sockname")[0] == addr:
                            self.link.writer.close()
                        await server.wait_closed()
                if not self.link:
                    any_sent = False
                    for addr, target in addrs:
                        try:
                            if addr not in self.listeners:
                                await self.listen(addr, PORT)
                            self.announce(addr, target)
                            any_sent = True
                        except OSError:
                            continue
                    self.emit("home", "searching" if any_sent else "offline")
                try:
                    await asyncio.wait_for(stop.wait(), 2.0)
                except TimeoutError:
                    pass
        finally:
            await self.close()
