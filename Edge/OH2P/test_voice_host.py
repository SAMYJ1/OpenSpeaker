import asyncio
import struct
import unittest

from Edge.OH2P.voice_host import (
    Detect,
    Fault,
    Indicator,
    Listen,
    PacketStream,
    Pilot,
    Probe,
)


class LinkTest(unittest.IsolatedAsyncioTestCase):
    async def test_uplink_rejects_missing_or_duplicate_audio(self):
        r = asyncio.StreamReader()
        s = PacketStream(r, None)
        b = struct.pack("!cIIH", b"P", 0, 7, 640) + bytes(640)
        r.feed_data(b * 2)
        k, e, body = await s.read()
        self.assertEqual((k, e, len(body)), (b"P", 7, 640))
        with self.assertRaises(Fault):
            await s.read()
        for bad in [b"W", b"X", b"A", b"E", b"U", b"S"]:
            r = asyncio.StreamReader()
            r.feed_data(bad + b[1:])
            with self.assertRaises(Fault):
                await PacketStream(r, None).read()

    async def test_no_speech_before_local_wake(self):
        pilot = Pilot(lambda *x: None)
        with self.assertRaises(Fault):
            pilot.receive(b"P", 1, bytes(640))
        with self.assertRaises(Fault):
            pilot.receive(b"U", 1, b"")
        self.assertFalse(pilot.arm(Listen, 0))
        self.assertFalse(pilot.arm(Probe, 3))
        self.assertFalse(pilot.arm(Detect, 0))

    def test_meter_invariants(self):
        with self.assertRaises(Fault):
            Indicator.decode(1, b"not a status")
        with self.assertRaises(Fault):
            Indicator.decode(1, bytes(31) + bytes([8]))


class Supervision(unittest.IsolatedAsyncioTestCase):
    async def test_deferred_reply_dies_with_its_wake(self):
        """An application can keep doing other work after the call ends."""
        from Edge.OH2P.voice_host import STATUS

        async def reply(session):
            await asyncio.sleep(4)

        pilot = Pilot(lambda *a: None, reply)

        class Wire:
            def send(self, *a):
                pass

        pilot.wire = Wire()

        def state(mode, why):
            return STATUS.pack(mode, why, int(why == 1), 0, 0, 0, 0, 0, 20, 0, 0, 0, 0, 0, 1, 1)

        pilot.receive(b"S", 2, state(0, 1))
        self.assertTrue(pilot.arm(Listen, 0))
        pilot.receive(b"S", 2, state(3, 4))
        pilot.receive(b"U", 2, b"")
        old = pilot.voice
        pilot.receive(b"P", 2, bytes(640))
        pilot.receive(b"S", 3, state(0, 5))
        self.assertFalse(old.live)
        with self.assertRaises(Fault):
            await old.read()
        with self.assertRaises(Fault):
            old.write(bytes(1920))
        pilot.receive(b"S", 3, state(0, 1))
        self.assertFalse(pilot.arm(Listen, 0))
        pilot.receive(b"S", 3, state(0, 6))
        pilot.receive(b"S", 3, state(0, 1))
        self.assertTrue(pilot.arm(Listen, 0))
        with self.assertRaises(Fault):
            pilot.receive(b"P", 2, bytes(640))
        self.assertIsNone(pilot.voice)

    async def test_disconnected_terminal_cannot_be_rearmed(self):
        from Edge.OH2P.voice_host import STATUS

        pilot = Pilot(lambda *a: None)

        class Wire:
            def send(self, *a):
                pass

        pilot.wire = Wire()
        pilot.receive(b"S", 4, STATUS.pack(0, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
        pilot.finish()
        self.assertFalse(pilot.arm(Probe, 1))


class RuntimeAliasTests(unittest.TestCase):
    def test_detect_a_new_alias_before_talking(self):
        from Edge.OH2P.voice_host import STATUS

        class Wire:
            def send(self, *a):
                pass

        v = Pilot(lambda *x: None, lambda *x: None)
        v.wire = Wire()
        v.receive(b"S", 1, STATUS.pack(0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 3, 3))
        new = bytes([1, 2, 100, 0, 22, 0]) + bytes(255)
        self.assertFalse(v.arm(Listen, 1, new))
        self.assertTrue(v.arm(Detect, 1, new))
        v.receive(b"S", 2, STATUS.pack(0, 1, 1, 1, 0, 0, 0, 0, 5, 0, 0, 0, 19, 0, 3, 2))
        self.assertFalse(v.arm(Listen, 1))
        self.assertTrue(v.arm(Listen, 1, new))
