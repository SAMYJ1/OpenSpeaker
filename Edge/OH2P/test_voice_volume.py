"""No device or network. Build only from a lab owner's independently verified base."""

import unittest

from Edge.OH2P import voice_volume as v


class TestVoiceLayer(unittest.TestCase):
    def test_no_start_on_unpaired_image(self):
        entry = v.voice_service()
        self.assertIn(b"--voice-check-once", entry)
        self.assertNotIn(b"--status-once", entry)
        self.assertNotIn(b"respawn", entry)
        self.assertLess(entry.index(b"permit.json"), entry.index(b"procd_open_instance"))
        self.assertNotIn(b"--supervised", entry)

    def test_no_adapter_or_credential_injection(self):
        self.assertEqual(len(v.RUNTIME), 4)
        self.assertNotIn("opt/openspeaker/trial/device.key", v.RUNTIME)
        with self.assertRaises(ValueError):
            v.check_layer({}, {}, {}, None)
