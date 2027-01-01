"""Temporary status-only pairing for an authorized OH2P diagnostics lab.

No USB or device commands. The receiver has to be explicitly requested.
The unpaired archive remains unchanged. Never share the temporary directory.
"""

import argparse
import asyncio
import contextlib
import ipaddress
import json
import os
import signal
import ssl
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import ExtendedKeyUsageOID

from Edge.OH2P.receive_trial import PROTOCOL, OneTrial, address, context
from Edge.Tools.pair import issue

WINDOW = 900
# The receiver and current device both reserve enough time for connection
# setup and a complete 90-second observation. Never extend a grant on retry.
START_MARGIN = 110
DEVICE_FILES = frozenset({"ca.pem", "device.pem", "device.key", "host.der", "permit.json"})
HOST_FILES = frozenset({"ca.pem", "host.pem", "host.key", "device.der"})


def check(ok):
    if not ok:
        raise ValueError("Temporary status pairing rejected")


def endpoint(host, port):
    check(type(host) is str and type(port) is int and 1024 <= port < 65536)
    ip = ipaddress.IPv4Address(address(host))
    check(not ip.is_loopback and str(ip) == host)
    return f"{ip}:{port}"


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    anchor: float

    def remaining(self):
        # Neither clock rollback nor a system sleep may prolong the window.
        return min(self.end - time.time(), self.end - self.start - (time.monotonic() - self.anchor))

    def may_start(self):
        return time.time() >= self.start and self.remaining() > START_MARGIN


def verify_material(root, window, target):
    """Verify a freshly created pair, including role isolation and both peer pins."""
    check(window.end - window.start == WINDOW)
    for side, other, role, expected in (
        ("device", "host", ExtendedKeyUsageOID.CLIENT_AUTH, DEVICE_FILES),
        ("host", "device", ExtendedKeyUsageOID.SERVER_AUTH, HOST_FILES),
    ):
        path = root / side
        check(not path.is_symlink() and path.is_dir() and not path.stat().st_mode & 0o077)
        check({p.name for p in path.iterdir()} == expected)
        for p in path.iterdir():
            check(not p.is_symlink() and p.is_file() and not p.stat().st_mode & 0o077)
            check(0 < p.stat().st_size <= 16384)
        ca = x509.load_pem_x509_certificate((path / "ca.pem").read_bytes())
        leaf = x509.load_pem_x509_certificate((path / (side + ".pem")).read_bytes())
        check((path / "ca.pem").read_bytes() == (root / other / "ca.pem").read_bytes())
        leaf.verify_directly_issued_by(ca)
        for cert in (ca, leaf):
            check(int(cert.not_valid_before_utc.timestamp()) == window.start)
            check(int(cert.not_valid_after_utc.timestamp()) == window.end)
        check(leaf.public_bytes(Encoding.DER) == (root / other / (side + ".der")).read_bytes())
        ext = leaf.extensions
        check(list(ext.get_extension_for_class(x509.ExtendedKeyUsage).value) == [role])
        san = ext.get_extension_for_class(x509.SubjectAlternativeName).value
        check(san.get_values_for_type(x509.DNSName) == [side + ".openspeaker.local"])
    permit = (root / "device/permit.json").read_bytes()
    check(permit == permit_bytes(target, window))
    context(root / "host")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.load_cert_chain(root / "device/device.pem", root / "device/device.key")


def permit_bytes(target, window):
    return json.dumps(
        {"endpoint": target, "not_before": window.start, "not_after": window.end},
        separators=(",", ":"),
    ).encode("ascii")


@contextlib.contextmanager
def temporary_material(host, port):
    """One fresh pair in an OS-private temporary directory, never in the repo."""
    target = endpoint(host, port)
    with tempfile.TemporaryDirectory(prefix="openspeaker-status-") as d:
        root = Path(d) / "session"
        anchor = time.monotonic()
        start, end = issue(root, status_seconds=WINDOW)
        window = Window(start, end, anchor)
        with (root / "device/permit.json").open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(permit_bytes(target, window))
        verify_material(root, window, target)
        check(window.may_start())
        yield root, window


def self_test():
    # This private address is a dummy only. No socket is opened.
    with temporary_material("10.0.0.1", 48527) as (root, window):
        sizes = sum(p.stat().st_size for p in (root / "device").iterdir())
        check(sizes <= 16384)
    check(not root.exists())
    return {
        "temporary_pair_verified": True,
        "protocol": PROTOCOL,
        "valid_seconds": window.end - window.start,
        "latest_start_seconds": WINDOW - START_MARGIN,
        "max_observation_seconds": 90,
        "stored_credentials": False,
        "receiver_started": False,
        "device_contacted": False,
    }


async def wait_once(receiver, window):
    # Poll both clocks as a Mac may go to sleep while waiting for the guest.
    while not receiver.connected.is_set():
        if not window.may_start():
            raise TimeoutError
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(receiver.connected.wait(), 1)
    async with asyncio.timeout(98):
        while not receiver.result.done():
            if window.remaining() <= 0 or time.time() < window.start:
                raise TimeoutError
            await asyncio.wait({receiver.result}, timeout=0.25)
        report = receiver.result.result()
        check(window.remaining() > 0 and time.time() >= window.start)
        return report


def report_transport(counts):
    # A TCP accept alone may be unrelated traffic. Keep counts only.
    print(
        f"TCP 接入 {counts['tcp']}　TLS 完成 {counts['tls']}　设备身份通过 {counts['paired']}",
        flush=True,
    )


async def follow_transport(receiver, callback):
    previous = None
    while True:
        counts = receiver.transport_counts()
        if counts != previous:
            callback(counts)
            previous = counts
        await asyncio.sleep(0.25)


async def receive_once(host, port, staged, *, prepare=None, transport=None):
    """Do all offline work before listening. Publish once, only after binding."""
    with temporary_material(host, port) as (root, window):
        payload = root / "device"
        if prepare is not None:
            payload = prepare(payload, window, endpoint(host, port))
            check(window.may_start())
        receiver = OneTrial(root / "host", may_start=window.may_start)
        monitor = None
        try:
            await receiver.listen(host, port)
            check(window.may_start())
            staged(payload, window)
            if transport is not None:
                monitor = asyncio.create_task(follow_transport(receiver, transport))
            return await wait_once(receiver, window)
        finally:
            if monitor is not None:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)
            await receiver.close()
            if transport is not None and monitor is not None:
                transport(receiver.transport_counts())
            if receiver.result.done() and not receiver.result.cancelled():
                receiver.result.exception()


def notice(device, window):
    deadline = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(window.end))
    print("只接收一次配对设备的状态，不传音频。按 Ctrl+C 关闭。", flush=True)
    print("证书与授权同时到期，最晚须提前 110 秒接入。", deadline, flush=True)
    print("仅供受信任的本机实验环境读取的设备端临时目录", device, flush=True)


async def live(host, port):
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    stops = (signal.SIGTERM, signal.SIGHUP)
    for sig in stops:
        loop.add_signal_handler(sig, task.cancel)
    try:
        return await receive_once(host, port, notice, transport=report_transport)
    finally:
        for sig in stops:
            loop.remove_signal_handler(sig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--self-test", action="store_true")
    action.add_argument("--accept-one", action="store_true")
    parser.add_argument("--bind", help="One explicit private IPv4 address on this Mac")
    parser.add_argument("--port", type=int, default=48527)
    opts = parser.parse_args()
    if opts.self_test == (opts.bind is not None):
        parser.error("Only --accept-one takes and requires --bind")
    os.umask(0o077)
    try:
        result = self_test() if opts.self_test else asyncio.run(live(opts.bind, opts.port))
        print(json.dumps(result, ensure_ascii=False))
    except (KeyboardInterrupt, asyncio.CancelledError):
        raise SystemExit("已停止限时诊断。") from None
    except (OSError, TimeoutError, ValueError):
        raise SystemExit("诊断未完成。请核对私网地址、时钟、配对和连接状态。") from None


if __name__ == "__main__":
    main()
