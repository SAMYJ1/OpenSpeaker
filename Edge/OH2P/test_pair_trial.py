"""Offline and loopback tests only. No access to speakers, accounts or LAN."""

import asyncio
import json
import os
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography import x509

from Edge.OH2P import pair_trial as p
from Edge.Tools.pair import issue


class Materials(unittest.TestCase):
    def test_host_and_device_are_separate_and_ephemeral(self):
        with p.temporary_material("192.168.1.7", 48527) as (root, window):
            self.assertEqual(window.end - window.start, 900)
            self.assertTrue(window.may_start())
            self.assertEqual({x.name for x in root.iterdir()}, {"device", "host"})
            self.assertEqual({x.name for x in (root / "device").iterdir()}, p.DEVICE_FILES)
            self.assertEqual({x.name for x in (root / "host").iterdir()}, p.HOST_FILES)
            self.assertEqual(os.stat(root).st_mode & 0o777, 0o700)
            self.assertEqual(
                json.loads((root / "device/permit.json").read_text()),
                {
                    "endpoint": "192.168.1.7:48527",
                    "not_before": window.start,
                    "not_after": window.end,
                },
            )
            pin = (root / "device/host.der").read_bytes()
            self.assertLess(sum(x.stat().st_size for x in (root / "device").iterdir()), 16384)
        self.assertFalse(root.exists())
        with p.temporary_material("192.168.1.7", 48527) as (fresh, _):
            self.assertNotEqual((fresh / "device/host.der").read_bytes(), pin)

    def test_bad_inputs(self):
        for addr in (
            "0.0.0.0",
            "127.0.0.1",
            "169.254.1.1",
            "example.com",
            "10.999.0.1",
            "8.8.8.8",
            "224.1.1.1",
            "100.64.1.2",
            "192.0.2.1",
            "::1",
        ):
            with self.assertRaises(ValueError):
                p.endpoint(addr, 2000)
        for port in (0, 80, -1, True, 65536, 1024.2):
            with self.assertRaises(ValueError):
                p.endpoint("10.0.0.1", port)
        with tempfile.TemporaryDirectory() as d:
            for lifetime in (0, 119, 901, True, 200.1):
                with self.assertRaises(ValueError):
                    issue(Path(d) / "invalid", status_seconds=lifetime)
            self.assertFalse((Path(d) / "invalid").exists())

    def test_clock_changes_do_not_extend_access(self):
        w = p.Window(20, 920, 100)
        for wall, steady, expected in (
            (20, 100, True),
            (809, 889, True),
            (810, 890, False),
            (32, 1110, False),
            (920, 101, False),
            (18, 103, False),
        ):
            with (
                patch.object(time, "time", return_value=wall),
                patch.object(time, "monotonic", return_value=steady),
            ):
                self.assertEqual(w.may_start(), expected)

    def test_reject_peer_or_permit_tampering(self):
        for rel in ("device/host.der", "device/permit.json", "host/device.der"):
            with p.temporary_material("10.0.0.9", 1200) as (root, window):
                f = root / rel
                f.write_bytes(f.read_bytes() + b" ")
                with self.assertRaises(ValueError):
                    p.verify_material(root, window, "10.0.0.9:1200")
        with p.temporary_material("10.0.0.9", 1200) as (root, window):
            os.chmod(root / "device/device.key", 0o644)
            with self.assertRaises(ValueError):
                p.verify_material(root, window, "10.0.0.9:1200")

    def test_normal_voice_pairing_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "regular"
            self.assertIsNone(issue(out))
            leaf = x509.load_pem_x509_certificate((out / "host/host.pem").read_bytes())
            self.assertTrue(
                89 * 86400 < leaf.not_valid_after_utc.timestamp() - time.time() <= 90 * 86400
            )
            self.assertFalse((out / "device/permit.json").exists())

    def test_self_test_does_not_open_a_socket(self):
        with patch("socket.socket", side_effect=AssertionError("offline only")):
            result = p.self_test()
            self.assertTrue(result["temporary_pair_verified"])
            self.assertFalse(result["receiver_started"] or result["stored_credentials"])


def client(device, protocol):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(cafile=str(device / "ca.pem"))
    ctx.set_alpn_protocols([protocol])
    ctx.load_cert_chain(device / "device.pem", device / "device.key")
    return ctx


async def connect(port, device, protocol=p.PROTOCOL):
    return await asyncio.open_connection(
        "127.0.0.1", port, ssl=client(device, protocol), server_hostname="host.openspeaker.local"
    )


class Receiver(unittest.IsolatedAsyncioTestCase):
    async def test_once_and_only_once(self):
        with p.temporary_material("10.0.0.1", 8543) as (root, window):
            trial = p.OneTrial(root / "host", may_start=window.may_start)
            self.addAsyncCleanup(trial.close)
            host, port = await trial.listen()
            self.assertEqual(host, "127.0.0.1")
            reader, writer = await connect(port, root / "device")
            tls = writer.get_extra_info("ssl_object")
            self.assertEqual(tls.getpeercert(True), (root / "device/host.der").read_bytes())
            self.assertEqual(tls.selected_alpn_protocol(), p.PROTOCOL)
            self.assertEqual(tls.version(), "TLSv1.3")
            self.assertEqual(await asyncio.wait_for(reader.readexactly(1), 2), b"\x01")
            self.assertFalse(trial.server.is_serving())
            with self.assertRaises(OSError):
                await connect(port, root / "device")
            sample = {
                "mic_muted": 1,
                "mute_file": 1,
                "wake_file": 0,
                "led": 7,
                "media": 80,
                "left": 80,
                "right": 80,
                "tts": -1,
                "alarm": -1,
                "window_ms": 5,
                "busy_hint": False,
                "inhibit": True,
                "changed": False,
            }
            for record in [
                {"seq": 0, "ms": 0, "event": "begin"},
                {"seq": 1, "ms": 6, "event": "sample", "values": sample},
                {"seq": 2, "ms": 90, "event": "end"},
            ]:
                writer.write(json.dumps(record).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()
            report = await asyncio.wait_for(p.wait_once(trial, window), 2)
            self.assertEqual(report["samples"], 1)
            self.assertFalse(report["capture_allowed"])

    async def test_reject_expired_or_audio_mode(self):
        for proto, allowed in ((p.PROTOCOL, False), ("openspeaker/1", True)):
            with p.temporary_material("10.0.0.1", 8543) as (root, _):
                trial = p.OneTrial(root / "host", may_start=lambda allow=allowed: allow)
                try:
                    _, port = await trial.listen()
                    reader, writer = await connect(port, root / "device", proto)
                    self.assertEqual(await asyncio.wait_for(reader.read(1), 2), b"")
                    writer.close()
                    await writer.wait_closed()
                    self.assertFalse(trial.used)
                    self.assertFalse(trial.trace.rows)
                finally:
                    await trial.close()

    async def test_expired_window_rejects_before_connect(self):
        with p.temporary_material("10.0.0.1", 8543) as (root, _):
            w = p.Window(1, 901, time.monotonic())
            trial = p.OneTrial(root / "host", may_start=w.may_start)
            with self.assertRaises(TimeoutError):
                await p.wait_once(trial, w)
            await trial.close()
            self.assertFalse(trial.connected.is_set())
            with self.assertRaises(ValueError):
                await trial.listen()

    async def test_staging_removed_on_cancel(self):
        paths = []
        listen = p.OneTrial.listen

        async def local(server, host, port):
            self.assertEqual((host, port), ("10.0.0.1", 48527))
            return await listen(server, "127.0.0.1", 0)

        with patch.object(p.OneTrial, "listen", new=local):

            def stop(device, window):
                paths.append(device)
                self.assertTrue((device / "permit.json").exists())
                raise asyncio.CancelledError

            with self.assertRaises(asyncio.CancelledError):
                await p.receive_once("10.0.0.1", 48527, stop)
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].parent.exists())
