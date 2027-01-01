"""Only a loopback listener, disposable test identities and synthetic packets."""

import asyncio
import contextlib
import secrets
import ssl
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from Edge.OH2P.renew import DISCOVERY, HOST, INVITE_PORT, PORT, PROTOCOL, initialize, invitation
from Edge.OH2P.renew_host import RenewalPilot
from Edge.OH2P.test_renew_status import packet
from Edge.OH2P.voice_host import HEADER, STATUS, Fault


class Host(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.pw = secrets.token_urlsafe().encode()
        self.issuer = self.d / "lab.osowner"
        self.dev = self.d / "device"
        initialize(self.issuer, self.dev, self.pw)

    def client(self, device, protocol):
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        c.minimum_version = ssl.TLSVersion.TLSv1_3
        c.load_verify_locations(cafile=str(self.dev / "ca.pem"))
        c.load_cert_chain(device / "device.pem", device / "device.key")
        c.set_alpn_protocols([protocol])
        return c

    async def exchange(self, addr, device, protocol):
        return await asyncio.wait_for(
            asyncio.open_connection(*addr, ssl=self.client(device, protocol), server_hostname=HOST),
            3,
        )

    async def test_two_independent_approvals_do_not_carry_audio_or_ready_state(self):
        for turn in range(2):
            with invitation(self.issuer, self.pw, "10.0.0.8") as a:
                p = RenewalPilot(lambda *args: None)
                try:
                    addr = await p.listen(a, bind=("127.0.0.1", 0))
                    r, w = await self.exchange(addr, self.dev, PROTOCOL)
                    self.assertEqual(w.get_extra_info("ssl_object").getpeercert(True), a.der)
                    self.assertEqual(w.get_extra_info("ssl_object").version(), "TLSv1.3")
                    data = STATUS.pack(0, 5, 0, 0, *([0] * 12)) + packet(0)
                    w.write(HEADER.pack(b"T", 0, 1, len(data)) + data)
                    await w.drain()
                    self.assertEqual(
                        HEADER.unpack(await asyncio.wait_for(r.readexactly(11), 1))[0], b"H"
                    )
                    async with asyncio.timeout(1):
                        while not p.state:
                            await asyncio.sleep(0.01)
                    self.assertTrue(p.claimed and p.evidence.locked)
                    self.assertFalse(p.arm(1, 1))
                    self.assertIsNone(p.voice)
                    self.assertFalse(p.server.is_serving())
                    p.finish()
                    await asyncio.wait_for(p.done.wait(), 2)
                    w.close()
                    self.assertTrue(p.complete and not p.error)
                finally:
                    await p.close()
            self.assertFalse(a.folder.exists())
            if not turn:
                first = a.der
            else:
                self.assertNotEqual(first, a.der)

    async def test_untrusted_client_old_protocol_and_swapped_invitation(self):
        other = self.d / "other"
        initialize(self.d / "other.osowner", other, self.pw)
        with invitation(self.issuer, self.pw, "10.0.0.8") as a:
            p = RenewalPilot(lambda *args: None)
            try:
                for x in [
                    replace(a, addr="10.0.0.9"),
                    replace(a, der=a.der[:-1]),
                    replace(a, window=replace(a.window, anchor=a.window.anchor - 924)),
                ]:
                    with self.assertRaises(Fault):
                        await p.listen(x, bind=("127.0.0.1", 0))
                addr = await p.listen(a, bind=("127.0.0.1", 0))
                for device, protocol in ((other, PROTOCOL), (self.dev, "openspeaker-oh2p/6")):
                    with contextlib.suppress(ssl.SSLError, ConnectionError):
                        r, w = await self.exchange(addr, device, protocol)
                        try:
                            self.assertEqual(await asyncio.wait_for(r.read(1), 2), b"")
                        finally:
                            w.close()
                    self.assertFalse(p.claimed)
                    self.assertTrue(p.server.is_serving())
            finally:
                await p.close()

    async def test_announcement_contains_only_the_public_leaf(self):
        with invitation(self.issuer, self.pw, "10.0.0.8") as a:
            p = RenewalPilot(lambda *args: None)
            p.approval = a
            from unittest.mock import Mock

            p.server = Mock()
            local = Mock()
            local.getsockname.return_value = (a.addr, PORT)
            p.server.sockets = [local]
            sent = []

            def send(data, peer):
                sent.append((data, peer))
                p.done.set()
                return len(data)

            with patch("Edge.OH2P.renew_host.socket.socket") as net:
                sock = net.return_value.__enter__.return_value
                sock.sendto.side_effect = send
                await p.announce("255.255.255.0")
                sock.bind.assert_called_once_with((a.addr, 0))
            self.assertEqual(sent, [(DISCOVERY + a.der, ("10.0.0.255", INVITE_PORT))])
