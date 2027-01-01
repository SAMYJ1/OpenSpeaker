"""Synthetic files and loopback. No firmware, hardware or LAN."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from Edge.Compact.measure import MARK, manifest
from Edge.OH2P import pair_trial as p
from Edge.OH2P import session_volume as v
from Edge.OH2P.test_pair_trial import connect


class TemporaryVolume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.original = self.d / "template"
        self.output = self.d / "new"
        self.original.write_bytes(
            b"/ D 1776396243 755 0 0\n"
            b"orig R 1776396243 644 0 0 4 0 0\n"
            b"opt/openspeaker/pair/space-reserve R 1776396243 600 0 0 4 4 0\n" + MARK + b"sameABCD"
        )
        self.old = manifest(self.original)

    def test_only_five_role_files_replace_reserve(self):
        with p.temporary_material("10.0.0.5", 48527) as (root, _):
            parts = {f.name: f.read_bytes() for f in (root / "device").iterdir()}
            new = v.insert_devices(self.original, self.output, self.old, parts)
            self.assertEqual(new, manifest(self.output))
            self.assertEqual(self.old["orig"], new["orig"])
            self.assertEqual(set(new) - set(self.old), {v.TRIAL + k for k in p.DEVICE_FILES})
            self.assertEqual(set(self.old) - set(new), {v.RESERVE})
            for filename in parts:
                self.assertEqual(new[v.TRIAL + filename][2:5], ("600", 0, 0))
            self.assertNotIn((root / "host/host.key").read_bytes(), self.output.read_bytes())
            self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                v.insert_devices(self.original, self.output, self.old, parts)
        self.assertFalse(root.exists())

    def test_reject_invalid_material_and_modified_entries(self):
        files = {name: b"ok" for name in p.DEVICE_FILES}
        for bad in (
            {},
            {**files, "host.key": b"host"},
            {**files, "../a": b"bad"},
            {**files, "device.key": bytes(16385)},
            {**files, "permit.json": b""},
        ):
            with self.assertRaises(ValueError):
                v.insert_devices(self.original, self.output, self.old, bad)
        with self.assertRaises(ValueError):
            v.insert_devices(
                self.original, self.output, {**self.old, v.TRIAL + "existing": ()}, files
            )
        self.assertFalse(self.output.exists())

    def test_reject_expired_or_modified_session_before_packaging(self):
        with p.temporary_material("10.0.0.1", 48527) as (root, w):
            device = root / "device"
            with self.assertRaises(ValueError):
                v.stage(None, device, p.Window(1, 900, w.anchor), "10.0.0.1:48527")
            with self.assertRaises(ValueError):
                v.stage(None, device, w, "10.0.0.2:48527")
            (device / "unexpected").write_bytes(b"unexpected")
            with self.assertRaises(ValueError):
                v.stage(None, device, w, "10.0.0.1:48527")
            self.assertFalse((root / "private-status.squashfs").exists())

    def test_rehearsal_never_listens(self):
        def dummy(inputs, device, window, target):
            self.assertTrue(window.may_start())
            path = device.parent / "example"
            path.write_bytes(b"sample")
            return path

        with (
            patch.object(v, "stage", side_effect=dummy),
            patch("socket.socket", side_effect=AssertionError),
        ):
            result = v.rehearsal(None)
        self.assertTrue(result["ephemeral_copy_removed"])
        self.assertFalse(result["listener_started"] or result["device_accessed"])


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_no_bind_if_staging_fails(self):
        observed = []

        def refusal(inputs, device, window, target):
            observed.append(device)
            raise ValueError

        with (
            patch.object(v, "stage", side_effect=refusal),
            patch.object(p.OneTrial, "listen", side_effect=AssertionError),
            self.assertRaises(ValueError),
        ):
            await v.receive_volume(None, "10.0.0.9", 48527, lambda *_: self.fail())
        self.assertFalse(observed[0].parent.exists())

    async def test_session_lives_only_through_single_delivery(self):
        ordered = []
        original = p.OneTrial.listen

        async def local(obj, addr, port):
            self.assertEqual((addr, port), ("10.0.0.5", 48527))
            self.port = (await original(obj, "127.0.0.1", 0))[1]
            ordered.append("bound")

        def stage(inputs, device, window, target):
            self.path = device.parent / "sample"
            self.path.write_bytes(b"verified")
            self.assertEqual(target, "10.0.0.5:48527")
            ordered.append("built")
            return self.path

        async def run(path):
            reader, writer = await connect(self.port, path.parent / "device")
            self.assertEqual(await reader.readexactly(1), bytes([1]))
            values = {
                "mic_muted": 0,
                "mute_file": 0,
                "wake_file": 0,
                "led": 0,
                "media": 100,
                "left": 100,
                "right": 100,
                "tts": -1,
                "alarm": -1,
                "window_ms": 32,
                "busy_hint": False,
                "inhibit": False,
                "changed": False,
            }
            for seq, event in enumerate(("begin", "sample", "end")):
                m = {"seq": seq, "ms": seq * 100, "event": event}
                if seq == 1:
                    m["values"] = values
                writer.write(json.dumps(m).encode() + b"\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        def publish(path, w):
            self.assertEqual(path, self.path)
            self.assertTrue(path.is_file() and w.may_start())
            self.worker = asyncio.create_task(run(path))
            ordered.append("published")

        with (
            patch.object(v, "stage", side_effect=stage),
            patch.object(p.OneTrial, "listen", new=local),
        ):
            stats = await asyncio.wait_for(v.receive_volume(None, "10.0.0.5", 48527, publish), 4)
            await self.worker
        self.assertEqual(ordered, ["built", "bound", "published"])
        self.assertFalse(stats["capture_allowed"])
        self.assertFalse(self.path.parent.exists())


class TransportPhases(unittest.IsolatedAsyncioTestCase):
    async def test_tcp_without_tls_is_reported_separately(self):
        with p.temporary_material("10.0.0.1", 48527) as (root, window):
            receiver = p.OneTrial(root / "host", may_start=window.may_start)
            try:
                _, port = await receiver.listen()
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                await asyncio.sleep(0.05)
                self.assertEqual(receiver.transport_counts(), {"tcp": 1, "tls": 0, "paired": 0})
                self.assertFalse(receiver.used)
                self.assertEqual(receiver.trace.rows, [])
                reader, writer = await connect(port, root / "device", "openspeaker/1")
                await asyncio.wait_for(reader.read(1), 2)
                writer.close()
                await writer.wait_closed()
                self.assertEqual(receiver.transport_counts(), {"tcp": 2, "tls": 1, "paired": 0})
                self.assertFalse(receiver.used)
                reader, writer = await connect(port, root / "device")
                self.assertEqual(await asyncio.wait_for(reader.readexactly(1), 2), b"\x01")
                self.assertEqual(receiver.transport_counts(), {"tcp": 3, "tls": 2, "paired": 1})
                writer.close()
                await writer.wait_closed()
                with self.assertRaises(ValueError):
                    await asyncio.wait_for(receiver.result, 2)
            finally:
                await receiver.close()
