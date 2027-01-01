"""Exercise the real RC6 Mac receiver on loopback with a synthetic microphone.

The client below is a lab fixture. This never opens a device, connects to a
home network, or uses a prior session's credential.
"""

import asyncio
import ssl
import unittest

from Edge.OH2P.pair_trial import temporary_material
from Edge.OH2P.voice_console import Operator
from Edge.OH2P.voice_host import HEADER, PROTOCOL, STATUS, Listen, Pilot


class PairedHost(unittest.IsolatedAsyncioTestCase):
    async def test_muting_drops_playback_and_needs_new_manual_arm(self):
        op = Operator()
        states = asyncio.Queue()

        def notice(kind, value):
            if kind == "state":
                states.put_nowait(op.update(value))

        async def audio(io):
            while True:
                await io.read()
                io.write(bytes(1920))

        pilot = Pilot(notice, audio, evidence=op.evidence)
        with temporary_material("10.0.0.1", 48527) as (root, window):
            ip, port = await pilot.listen(root, window, "10.0.0.1:48527")
            self.assertEqual(ip, "127.0.0.1")
            d = root / "device"
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            tls.minimum_version = ssl.TLSVersion.TLSv1_3
            tls.load_verify_locations(cafile=str(d / "ca.pem"))
            tls.load_cert_chain(d / "device.pem", d / "device.key")
            tls.set_alpn_protocols([PROTOCOL])
            reader, writer = await asyncio.open_connection(
                ip, port, ssl=tls, server_hostname="host.openspeaker.local"
            )
            seq = tx = 0

            def emit(kind, epoch, data):
                nonlocal seq
                writer.write(HEADER.pack(kind, seq, epoch, len(data)) + data)
                seq += 1

            async def state(epoch, mode, why, last=0, detail=0, n=0):
                emit(
                    b"S",
                    epoch,
                    STATUS.pack(
                        mode, why, int(why == 1), 0, 0, 0, 0, 0, n, n, n, n, last, detail, 1, 1
                    ),
                )
                await writer.drain()
                return await asyncio.wait_for(states.get(), 1)

            async def take(want):
                nonlocal tx
                async with asyncio.timeout(1):
                    while True:
                        k, i, _, n = HEADER.unpack(await reader.readexactly(HEADER.size))
                        self.assertEqual(i, tx)
                        tx += 1
                        await reader.readexactly(n)
                        if k == b"H":
                            continue
                        self.assertEqual(k, want)
                        return n

            try:
                peer = writer.get_extra_info("ssl_object")
                self.assertEqual(peer.getpeercert(True), (d / "host.der").read_bytes())
                self.assertEqual(peer.selected_alpn_protocol(), PROTOCOL)
                await state(1, 0, 1)
                self.assertTrue(pilot.arm(Listen, 0))
                self.assertEqual(await take(b"A"), 2)
                await state(1, 3, 3)
                await state(1, 3, 4)
                emit(b"U", 1, b"")
                emit(b"P", 1, bytes(640))
                self.assertEqual(await take(b"W"), 1920)
                old = pilot.voice
                await state(2, 0, 7, 7, 21, 1)
                self.assertFalse(old.live)
                v = await state(2, 0, 5, 5, 21, 1)
                self.assertTrue(v["locked"])
                self.assertEqual(v["mute"], "reported")
                self.assertFalse((await state(2, 0, 1, 0, 0, 1))["ready"])
                self.assertFalse(pilot.arm(Listen, 0))
                # Simulate a stable muted device with unchanged audio counters.
                for _ in range(19):
                    v = await state(2, 0, 5, 5, 20, 1)
                    await asyncio.sleep(0.30)
                self.assertTrue(v["verified"])
                self.assertFalse(pilot.voice)
                self.assertFalse(pilot.arm(Listen, 0))
                await state(2, 0, 6, 6, 20, 1)
                for _ in range(14):
                    await state(2, 0, 0, 6, 20, 1)
                    await asyncio.sleep(0.3)
                released = await state(2, 0, 1, 6, 20, 1)
                self.assertTrue(released["ready"] and released["released"] and released["verified"])
                self.assertIsNone(pilot.voice)
                # Any automatic arm or queued audio would fail this sequence.
                self.assertTrue(pilot.arm(Listen, 0))
                await take(b"A")
                pilot.finish()
                await take(b"Q")
            finally:
                writer.close()
                await pilot.close()
        self.assertFalse(root.exists())
