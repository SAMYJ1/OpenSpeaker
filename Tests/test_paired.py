"""Local-only protocol and pairing tests. No sound hardware or cloud connections."""

import asyncio
import contextlib
import ssl
import sys
import tempfile
import unittest
from pathlib import Path

from paired import ALPN, HEADER, PairedTerminal, Receiver, make_context, private_ip
from session import BridgeError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Edge/Tools"))
from pair import issue


class AudioProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_sequence_or_size_error_stops_the_stream(self):
        for kind, seq, n in [(b"P", 1, 640), (b"P", 0, 639), (b"W", 0, 640), (b"!", 0, 640)]:
            r = asyncio.StreamReader()
            r.feed_data(HEADER.pack(kind, seq, n) + bytes(n))
            r.feed_eof()
            peer = PairedTerminal(r, None)
            with self.assertRaises(BridgeError):
                await peer.read()

    async def test_exactly_once_and_no_replay(self):
        r = asyncio.StreamReader()
        one = HEADER.pack(b"P", 0, 640) + b"a" * 640
        r.feed_data(one + one)
        peer = PairedTerminal(r, None)
        self.assertEqual(await peer.read(), b"a" * 640)
        with self.assertRaises(BridgeError):
            await peer.read()

    def test_no_public_or_wildcard_bind(self):
        for host in ("0.0.0.0", "203.0.113.10", "127.0.0.1:1", "::", "example.com"):
            with self.assertRaises(ValueError):
                private_ip(host)
        self.assertEqual(private_ip("192.168.1.3"), "192.168.1.3")

    async def test_pair_and_keep_other_sessions_out(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d) / "pair"
            issue(base)
            with self.assertRaises(FileExistsError):
                issue(base)
            host, client = base / "host", base / "device"
            for path in base.glob("*/*"):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertFalse((client / "host.key").exists())
            self.assertFalse((host / "device.key").exists())
            ctx = ssl.create_default_context(cafile=str(client / "ca.pem"))
            ctx.set_alpn_protocols([ALPN])
            ctx.load_cert_chain(client / "device.pem", client / "device.key")
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            events = []

            async def echo(terminal):
                b = await terminal.read()
                terminal.write(b)
                await terminal.read()

            receiver = Receiver(host, echo, events.append)
            address, port = await receiver.listen()

            async def dial():
                return await asyncio.open_connection(
                    address, port, ssl=ctx, server_hostname="host.openspeaker.local"
                )

            try:
                reader, writer = await dial()
                self.assertEqual(await reader.readexactly(7), HEADER.pack(b"R", 0, 0))
                other, second = await dial()
                self.assertEqual(await asyncio.wait_for(other.read(1), 1), b"")
                second.close()
                writer.write(HEADER.pack(b"P", 0, 640) + b"v" * 640)
                await writer.drain()
                self.assertEqual(
                    await reader.readexactly(647), HEADER.pack(b"W", 1, 640) + b"v" * 640
                )
                writer.close()
                with contextlib.suppress(OSError):
                    await writer.wait_closed()
                self.assertEqual(events.count("connected"), 1)
            finally:
                await receiver.close()
            (host / "host.key").chmod(0o644)
            with self.assertRaises(ValueError):
                make_context(host)


if __name__ == "__main__":
    unittest.main()
