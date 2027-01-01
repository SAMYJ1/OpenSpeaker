import secrets
import tempfile
import unittest
from pathlib import Path

from cryptography import x509

from Edge.OH2P.home_identity import beacon, install_identity, verify_identity


class HomeLink(unittest.TestCase):
    def test_no_addresses_or_short_invites(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "new"
            install_identity(root)
            verify_identity(root)
            for side, other in (("device", "host"), ("host", "device")):
                d = root / side
                self.assertEqual((d / f"{side}.key").stat().st_mode & 0o777, 0o600)
                self.assertFalse((d / f"{other}.key").exists())
            cert = x509.load_pem_x509_certificate((root / "host/host.pem").read_bytes())
            self.assertGreater((cert.not_valid_after_utc - cert.not_valid_before_utc).days, 3000)
            self.assertEqual(len(beacon(root / "host")), 20)
            with self.assertRaises(FileExistsError):
                install_identity(root)
            (root / "device/host.der").write_bytes(secrets.token_bytes(64))
            with self.assertRaises(ValueError):
                verify_identity(root)
