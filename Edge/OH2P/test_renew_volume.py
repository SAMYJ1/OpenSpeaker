"""No vendor assets, private data or devices."""

import unittest

from Edge.OH2P import renew_volume as rc7
from Edge.OH2P import voice_volume as rc6


class EnrolledLayer(unittest.TestCase):
    def test_owner_service_is_explicit_and_dormant_if_unpaired(self):
        entry = rc7.renew_service()
        self.assertIn(b"--owner-pilot", entry)
        for text in (
            b"--voice-check-once",
            b"--status-once",
            b"respawn",
            b"/data/",
            b"mount ",
        ):
            self.assertNotIn(text, entry)
        self.assertLess(entry.index(b"permit.json"), entry.index(b"procd_open_instance"))
        self.assertNotEqual(entry, rc6.voice_service())
        self.assertEqual(rc7.DEVICE_FILES, {"ca.pem", "device.key", "device.pem", "permit.json"})
        with self.assertRaises(ValueError):
            rc7.check_layer({}, {}, {}, None)
