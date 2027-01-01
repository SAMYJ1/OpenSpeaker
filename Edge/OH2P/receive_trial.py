"""One-shot receiver for the opt-in lab status stream. Defaults to loopback.

Both peers must already be paired. No device commands, content fields or
audio path. The finite list of integers below is the entire application data.
"""

import argparse
import asyncio
import contextlib
import ipaddress
import json
import os
import socket
import ssl
from pathlib import Path

PROTOCOL = "openspeaker-status/1"
FIELDS = {
    "mic_muted": 1,
    "mute_file": 1,
    "wake_file": 1,
    "led": 999,
    "media": 255,
    "left": 255,
    "right": 255,
    "tts": 1,
    "alarm": 1,
    "window_ms": 8000,
}
FLAGS = {"busy_hint", "inhibit", "changed"}
EDGES = {"wake_write", "mute_set", "mute_cleared", "voice_change"}
LIMIT = 640
QUIET_MS = 4000


def require(test):
    if not test:
        raise ValueError("Invalid or incomplete status trace")


def no_duplicates(items):
    row = dict(items)
    require(len(row) == len(items))
    return row


class Timeline:
    def __init__(self):
        self.rows = []
        self.ended = False
        self.stopped = 0
        self.wake_count = 0
        self.silences = []
        self.windows = []
        self.volume = []
        self.pending = False
        self.quiet_since = None
        self.last_sample = None
        self.lost_windows = 0
        self.saw_mute = False
        self.saw_recover = False
        self.mute_recorded = False
        self.mute_latched = False
        self.mute_since = None
        self.mute_intervals = []
        self.unknown_samples = 0

    def read(self, data):
        require(not self.ended and len(self.rows) < LIMIT and len(data) <= 401)
        row = json.loads(data, object_pairs_hook=no_duplicates)
        require(isinstance(row, dict))
        n = row.get("seq")
        ms = row.get("ms")
        kind = row.get("event")
        require(type(n) is int and n == len(self.rows))
        require(type(ms) is int and 0 <= ms <= 93000 and (not n or ms >= self.rows[-1]["ms"]))
        require(type(kind) is str and kind in EDGES | {"begin", "sample", "end"})
        require((n == 0) == (kind == "begin"))
        require(
            row.keys()
            == ({"seq", "ms", "event", "values"} if kind == "sample" else {"seq", "ms", "event"})
        )
        if kind == "sample":
            v = row["values"]
            require(type(v) is dict and v.keys() == set(FIELDS) | FLAGS)
            require(
                all(
                    type(v[k]) is int and (0 if k == "window_ms" else -1) <= v[k] <= high
                    for k, high in FIELDS.items()
                )
            )
            require(all(type(v[k]) is bool for k in FLAGS))
            self.windows.append(v["window_ms"])
            if any(v[k] == -1 for k in ("mic_muted", "mute_file", "led")):
                self.unknown_samples += 1
            if self.last_sample is not None and ms - self.last_sample > 1000:
                self.lost_windows += 1
                self.quiet_since = None
            self.last_sample = ms
            if v["media"] >= 0 and (not self.volume or self.volume[-1] != v["media"]):
                self.volume.append(v["media"])
            if v["mic_muted"] == v["mute_file"] == 1:
                self.saw_mute = True
            if (
                self.saw_mute
                and not self.mute_latched
                and v["mic_muted"] == v["mute_file"] == 0
                and not v["inhibit"]
            ):
                self.saw_recover = True
            if v["busy_hint"] or v["led"] in {1, 2, 3, 9, 11, 41} or v["tts"] == 1:
                self.stopped += 1
                self.pending = True
                self.quiet_since = None
            elif (
                self.mute_latched
                or v["led"] != 0
                or v["mic_muted"] != 0
                or v["mute_file"] != 0
                or v["alarm"] == 1
                or v["changed"]
                or v["inhibit"]
                or v["window_ms"] > 500
            ):
                self.quiet_since = None
            elif self.pending:
                if self.quiet_since is None:
                    self.quiet_since = ms
                elif ms - self.quiet_since >= QUIET_MS:
                    # This is an observation only, never a grant to reactivate.
                    self.silences.append(
                        {
                            "first_neutral_ms": self.quiet_since,
                            "observed_through_ms": ms,
                        }
                    )
                    self.pending = False
                    self.quiet_since = None
        elif kind in EDGES:
            self.quiet_since = None
            if kind == "wake_write":
                self.wake_count += 1
                self.pending = True
            elif kind == "mute_set":
                self.mute_recorded = True
                self.mute_latched = True
                if self.mute_since is None:
                    self.mute_since = ms
            elif kind == "mute_cleared":
                self.mute_latched = False
                if self.mute_since is not None:
                    self.mute_intervals.append([self.mute_since, ms])
                self.mute_since = None
        elif kind == "end":
            require(self.windows)
            self.ended = True
        self.rows.append(row)
        return row

    def summary(self):
        require(self.ended)
        return {
            "duration_ms": self.rows[-1]["ms"],
            "samples": len(self.windows),
            "wake_writes": self.wake_count,
            "busy_samples": self.stopped,
            "mute_edge": self.mute_recorded,
            "mute_marker_intervals_ms": self.mute_intervals,
            "mute_marker_unclosed": self.mute_latched,
            "unknown_samples": self.unknown_samples,
            "mute_observed": self.saw_mute,
            "unmute_observed": self.saw_recover,
            "observed_quiet": self.silences,
            "media_levels": self.volume,
            "gaps": self.lost_windows,
            "longest_read_ms": max(self.windows),
            "idle_proven": False,
            "raw_mute_proven": False,
            "capture_allowed": False,
        }


def context(folder):
    path = Path(folder)
    key = path / "host.key"
    require(not key.is_symlink() and key.is_file() and not key.stat().st_mode & 0o077)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.num_tickets = 0
    tls.verify_mode = ssl.CERT_REQUIRED
    tls.load_cert_chain(path / "host.pem", key)
    tls.load_verify_locations(cafile=str(path / "ca.pem"))
    tls.set_alpn_protocols([PROTOCOL])
    return tls, (path / "device.der").read_bytes()


def address(value):
    a = ipaddress.IPv4Address(value)
    require(
        any(
            a in ipaddress.IPv4Network(net)
            for net in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
    )
    return str(a)


class CountingSocket(socket.socket):
    """Count raw accepts before TLS. Never store or publish peer addresses."""

    count = 0

    def accept(self):
        sock, endpoint = super().accept()
        self.count += 1
        return sock, endpoint


class OneTrial:
    def __init__(self, keys, *, may_start=None):
        self.may_start = may_start
        self.connected = asyncio.Event()
        self.closed = False
        self.tls, self.pin = context(keys)
        self.result = asyncio.get_running_loop().create_future()
        self.trace = Timeline()
        self.server = None
        self.active = None
        self.used = False
        self.listener = None
        self.handshakes = 0

    def transport_counts(self):
        return {
            "tcp": self.listener.count if self.listener is not None else 0,
            "tls": self.handshakes,
            "paired": int(self.used),
        }

    async def listen(self, host="127.0.0.1", port=0):
        require(not self.closed and self.server is None and not self.used and 0 <= port < 65536)
        addr = address(host)
        listener = CountingSocket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setblocking(False)
            listener.bind((addr, port))
            self.listener = listener
            self.server = await asyncio.start_server(
                self.accept,
                sock=listener,
                ssl=self.tls,
                ssl_handshake_timeout=4,
                ssl_shutdown_timeout=1,
                limit=512,
                backlog=1,
            )
        except BaseException:
            listener.close()
            raise
        return self.server.sockets[0].getsockname()

    async def accept(self, reader, writer):
        tls = writer.get_extra_info("ssl_object")
        if tls:
            self.handshakes += 1
        if (
            self.used
            or self.closed
            or (self.may_start is not None and not self.may_start())
            or not tls
            or tls.selected_alpn_protocol() != PROTOCOL
            or tls.getpeercert(True) != self.pin
        ):
            writer.close()
            return
        self.used = True
        self.connected.set()
        self.active = writer
        self.server.close()
        try:
            writer.write(bytes([1]))
            await writer.drain()
            async with asyncio.timeout(96):
                while not self.trace.ended:
                    line = await asyncio.wait_for(reader.readline(), 8)
                    require(line.endswith(b"\n"))
                    self.trace.read(line)
                require(not await asyncio.wait_for(reader.read(1), 2))
            if not self.result.done():
                self.result.set_result(self.trace.summary())
        except (ValueError, TimeoutError, OSError, RecursionError):
            if not self.result.done():
                self.result.set_exception(ValueError("Trial interrupted or invalid"))
        finally:
            writer.close()
            self.active = None

    async def close(self):
        self.closed = True
        if self.active:
            self.active.close()
        if self.server:
            self.server.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.server.wait_closed(), 2)


async def receive(opt):
    require(opt.accept_one and 1024 <= opt.port < 65536)
    trial = OneTrial(opt.host_keys)
    try:
        await trial.listen(opt.bind, opt.port)
        print("Waiting for one paired, status-only trial.", flush=True)
        summary = await asyncio.wait_for(trial.result, 180)
        print(json.dumps(summary, ensure_ascii=False))
        if opt.out:
            with opt.out.open("x", encoding="utf8") as f:
                for row in trial.trace.rows:
                    f.write(json.dumps(row) + "\n")
    finally:
        await trial.close()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accept-one", action="store_true", required=True)
    parser.add_argument("--host-keys", type=Path, required=True)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=48527)
    parser.add_argument("--out", type=Path)
    try:
        asyncio.run(receive(parser.parse_args()))
    except (ValueError, OSError, TimeoutError):
        raise SystemExit("No verified report. Check pairing, target, timeout and output path.")
