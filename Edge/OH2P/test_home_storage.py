"""Disposable store; never query the login keychain during unit tests."""

import tempfile
import unittest
from pathlib import Path

from home_lan import Receiver
from home_storage import activate, active_host

from Edge.OH2P.home_identity import install_identity


class StoreCase(unittest.TestCase):
    def test_automatic_boot_and_private_key_lifetime(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            pair = folder / "init"
            install_identity(pair)
            storage = folder / "mac"
            secrets = {}
            activate(pair / "host", storage, secrets)
            self.assertFalse((storage / "host.key").exists())
            self.assertTrue(all(b"PRIVATE KEY" not in x.read_bytes() for x in storage.iterdir()))
            for n in range(2):
                with active_host(None, storage, secrets) as local:
                    client = Receiver(local, None, None)
                    self.assertEqual(client.pin, (pair / "host/device.der").read_bytes())
                self.assertFalse(local.exists())
            with self.assertRaises(FileExistsError):
                activate(pair / "host", storage, secrets)
            self.assertEqual(len(secrets), 1)
