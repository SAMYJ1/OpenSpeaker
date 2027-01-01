"""Simulated packet tests. No real speaker or access to the LAN."""

import asyncio
import unittest

from home_lan import BOARD, FRAME, HEADER, STATUS, BridgeError, Link


def status(epoch=1, why=3, mute=False):
    mode = 3 if why in (3, 4) else 0
    return (
        b"T",
        epoch,
        STATUS.pack(mode, why, 0, 0, 0, 0, 0, 0, 500000, 0, 0, 0, 0, 0, 0, 0)
        + BOARD.pack(
            8,
            int(mute),
            int(mute),
            44 if mute else 64,
            7 if mute else 0,
            54,
            20101,
            0,
            0,
            0,
            0,
            0,
            0,
            402100,
            0,
            42,
        ),
    )


class Output:
    def __init__(self):
        self.transport = self
        self.data = []

    def write(self, w):
        self.data.append(w)

    def is_closing(self):
        return False

    def get_write_buffer_size(self):
        return 0


class Race(unittest.IsolatedAsyncioTestCase):
    async def test_receiver_starts_only_on_wake_and_drops_late_playback(self):
        events = []
        turns = []

        async def handle(io):
            turns.append(io)
            await asyncio.sleep(5)

        w = Output()
        p = Link(w, handle, lambda key, value: events.append((key, value)))
        p.offer(0, b"")
        self.assertEqual(HEADER.unpack_from(w.data[0]), (b"A", 0, 1, 2))
        p.receive(*status())
        self.assertFalse(turns)
        with self.assertRaises(BridgeError):
            p.receive(b"P", 1, bytes(640))
        p.receive(*status(why=4))
        p.receive(b"U", 1, b"")
        p.receive(b"P", 1, bytes(640))
        await asyncio.sleep(0)
        self.assertEqual(len(turns), 1)
        t = turns[0]
        self.assertEqual(t.read(), bytes(640))
        t.write(bytes(FRAME * 3))
        self.assertGreater(t.pending(), 0)
        p.receive(*status(epoch=2, why=5, mute=True))
        self.assertFalse(t.can_send())
        self.assertEqual(t.pending(), 0)
        self.assertIsNone(t.read())
        t.write(bytes(FRAME))
        self.assertEqual(t.pending(), 0)
        p.receive(*status(epoch=3))
        p.receive(*status(epoch=3, why=4))
        p.receive(b"U", 3, b"")
        await asyncio.sleep(0)
        self.assertEqual(len(turns), 2)
        self.assertFalse(turns[0].can_send())
        p.receive(*status(epoch=4, why=7))
        self.assertFalse(turns[1].can_send())
        await p.close()

    async def test_older_than_manual_lease_and_out_of_order(self):
        w = Output()
        p = Link(w, None, lambda *args: None)
        p.receive(*status(epoch=40))
        p.sent = 65536
        p.send(b"H", 40)
        self.assertEqual(HEADER.unpack_from(w.data[-1])[1], 65536)
        with self.assertRaises(BridgeError):
            p.receive(*status(epoch=1))
        with self.assertRaises(BridgeError):
            p.receive(b"U", 40, b"")
        with self.assertRaises(BridgeError):
            p.receive(b"T", 41, bytes(80))
        await p.close()


class HomeServerTests(unittest.TestCase):
    def test_wired_or_wifi_network_on_mac_changes(self):
        from home_lan import interfaces

        text = """en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
    inet 10.5.0.4 netmask 0xffffff00 broadcast 10.5.0.255
    status: active
utun2: flags=8062<UP,POINTOPOINT,RUNNING> mtu 1500
    inet 10.0.0.2 netmask 0xffffff00 broadcast 10.0.0.255
    status: active
en5: flags=8863<UP,BROADCAST,SMART,RUNNING> mtu 1500
    inet 192.168.4.2 netmask 0xffffff00 broadcast 192.168.4.255
    status: inactive"""
        self.assertEqual(interfaces(text), [("10.5.0.4", "10.5.0.255")])
        self.assertEqual(
            interfaces(text.replace("10.5.0.", "192.168.3.")), [("192.168.3.4", "192.168.3.255")]
        )
        self.assertEqual(interfaces(text.replace("10.5.0.", "9.1.1.")), [])
