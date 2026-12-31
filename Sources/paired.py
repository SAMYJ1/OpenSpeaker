"""Opt-in audio-only link for a paired LAN terminal. No command RPC is exposed."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import ssl
import struct
import time
from pathlib import Path

from session import BridgeError

ALPN = "openspeaker/1"
HEADER = struct.Struct("!cIH")
MAX_PLAYBACK = 9600
MAX_INPUT = 640
LIMIT = 180


def private_ip(value):
    ip = ipaddress.IPv4Address(value)
    networks = ("127.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8")
    if not any(ip in ipaddress.IPv4Network(net) for net in networks):
        raise ValueError("请选择本机回环或家庭局域网 IPv4 地址。")
    return str(ip)


def make_context(folder):
    path = Path(folder)
    if (path / "host.key").stat().st_mode & 0o077:
        raise ValueError("配对私钥仅允许机主访问。")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.num_tickets = 0
    ctx.load_cert_chain(path / "host.pem", path / "host.key")
    ctx.load_verify_locations(cafile=str(path / "ca.pem"))
    ctx.set_alpn_protocols([ALPN])
    return ctx, (path / "device.der").read_bytes()


class PairedTerminal:
    """One wake, one TLS connection. Discard on out-of-order or stale input."""

    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.sent = self.received = 0
        self.ends = 0
        self.live = True
        self.first = None

    def send(self, kind, pcm=b""):
        if not self.live or self.writer.is_closing():
            raise BridgeError("配对终端已断开。")
        if self.writer.transport.get_write_buffer_size() > 96000:
            raise BridgeError("音频输出积压，已断开。")
        self.writer.write(HEADER.pack(kind, self.sent, len(pcm)) + pcm)
        self.sent += 1

    async def read(self):
        async with asyncio.timeout(1.0):
            hdr = await self.reader.readexactly(HEADER.size)
            kind, seq, n = HEADER.unpack(hdr)
            if kind != b"P" or seq != self.received or n != MAX_INPUT or seq >= LIMIT * 50:
                raise BridgeError("输入格式、时长或顺序异常，连接已停止。")
            data = await self.reader.readexactly(n)
            when = time.monotonic()
            if self.first is None:
                self.first = when
            elapsed = when - self.first
            # Small initial jitter is allowed. Never play queued audio from a lost link.
            if seq / 50 - elapsed > 1.2 or elapsed - seq / 50 > 1.5:
                raise BridgeError("音频时钟异常，连接已停止。")
            self.received += 1
            return data

    def write(self, pcm):
        if not pcm or len(pcm) > MAX_PLAYBACK or len(pcm) % 2:
            raise BridgeError("返回音频格式错误。")
        self.send(b"W", pcm)
        self.ends = max(self.ends, time.monotonic()) + len(pcm) / 96000

    def pending(self):
        return max(0, self.ends - time.monotonic())

    def flush(self):
        self.ends = 0
        if self.live and not self.writer.is_closing():
            with contextlib.suppress(OSError, BridgeError):
                self.send(b"F")

    async def close(self):
        if self.live:
            with contextlib.suppress(OSError, BridgeError):
                self.send(b"X")
        self.live = False
        self.writer.close()
        with contextlib.suppress(OSError, TimeoutError):
            await asyncio.wait_for(self.writer.wait_closed(), 1.0)


class Receiver:
    def __init__(self, folder, run, on_status):
        self.ctx, self.identity = make_context(folder)
        self.run = run
        self.on_status = on_status
        self.owner = None
        self.server = None
        self.closing = False

    async def listen(self, host="127.0.0.1", port=0):
        self.server = await asyncio.start_server(
            self.accept,
            private_ip(host),
            port,
            ssl=self.ctx,
            limit=32768,
            backlog=2,
            ssl_handshake_timeout=4,
            ssl_shutdown_timeout=1,
        )
        return self.server.sockets[0].getsockname()

    async def accept(self, reader, writer):
        tls = writer.get_extra_info("ssl_object")
        if (
            self.closing
            or self.owner is not None
            or tls is None
            or tls.selected_alpn_protocol() != ALPN
            or tls.getpeercert(True) != self.identity
        ):
            writer.close()
            return
        self.owner = asyncio.current_task()
        terminal = PairedTerminal(reader, writer)
        try:
            terminal.send(b"R")
            await writer.drain()
            self.on_status("connected")
            async with asyncio.timeout(LIMIT):
                await self.run(terminal)
        except (OSError, asyncio.IncompleteReadError, BridgeError, TimeoutError):
            self.on_status("disconnected")
        finally:
            try:
                await terminal.close()
            finally:
                self.owner = None
                self.on_status("idle")

    async def close(self):
        self.closing = True
        if self.server:
            self.server.close()
        if self.owner and self.owner is not asyncio.current_task():
            self.owner.cancel()
            await asyncio.gather(self.owner, return_exceptions=True)
        if self.server:
            await self.server.wait_closed()
