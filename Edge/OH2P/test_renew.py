"""Offline tests for the immutable RC7 identity and per-use invitation."""

import secrets
import tempfile
import unittest
from pathlib import Path

from cryptography import x509

from Edge.OH2P.renew import DEVICE_FILES, initialize, invitation, unlock


class RepeatPair(unittest.TestCase):
    def test_two_approvals_same_speaker_new_host_address(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            pw = secrets.token_urlsafe(24).encode()
            owner = base / "owner"
            device = base / "device"
            initialize(owner, device, pw)
            original = {x.name: x.read_bytes() for x in device.iterdir()}
            self.assertEqual(set(original), DEVICE_FILES)
            self.assertNotIn(b"PRIVATE KEY", owner.read_bytes())
            self.assertNotIn(pw, owner.read_bytes())
            self.assertEqual(owner.stat().st_mode & 0o777, 0o600)
            self.assertTrue(all(x.stat().st_mode & 0o077 == 0 for x in device.iterdir()))
            with self.assertRaises(ValueError):
                unlock(owner, b"wrong passphrase")
            with self.assertRaises((OSError, ValueError)):
                initialize(owner, base / "new", pw)
            with invitation(owner, pw, "10.0.0.15") as a:
                first = a.der
                old = a.folder
                self.assertTrue(a.window.may_start())
                self.assertEqual(a.window.end - a.window.start, 900)
                self.assertNotIn(original["device.key"], [p.read_bytes() for p in old.iterdir()])
            self.assertFalse(old.exists())
            with invitation(owner, pw, "10.0.0.22") as b:
                cert = x509.load_der_x509_certificate(b.der)
                self.assertNotEqual(first, b.der)
                self.assertEqual(x509.load_der_x509_certificate(first).issuer, cert.issuer)
                cert.verify_directly_issued_by(x509.load_pem_x509_certificate(original["ca.pem"]))
                self.assertEqual(original, {x.name: x.read_bytes() for x in device.iterdir()})
            self.assertFalse(b.folder.exists())

    def test_private_destinations(self):
        from Edge.OH2P.renew_host import destination
        from Edge.OH2P.voice_host import Fault

        self.assertEqual(destination("10.0.2.8", "255.255.254.0"), "10.0.3.255")
        self.assertEqual(destination("10.0.2.8", 24, "10.0.2.7"), "10.0.2.7")
        for mask, ip in [
            (0, None),
            (31, None),
            (24, "10.0.3.8"),
            (24, "10.0.2.8"),
            (24, "10.0.2.0"),
            (24, "10.0.2.255"),
        ]:
            with self.assertRaises(Fault):
                destination("10.0.2.8", mask, ip)
