"""Local interface selection and refusal to proceed without explicit consent."""

import unittest

from Edge.OH2P.renew_operator import choose, interfaces

EXAMPLE = """en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
    inet 10.12.1.17 netmask 0xfffffe00 broadcast 10.12.1.255
    status: active
utun8: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1380
    inet 10.7.0.8 netmask 0xffffff00 broadcast 10.7.0.255
en4: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
    inet 192.168.9.17 netmask 0xffffff00 broadcast 192.168.9.255
    status: inactive
en6: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
    inet 8.8.8.8 netmask 0xffffff00 broadcast 8.8.8.255
    status: active"""


class InterfaceSelection(unittest.TestCase):
    def test_lan_only_and_no_implicit_default(self):
        rows = interfaces(EXAMPLE)
        self.assertEqual(rows, [("en1", "10.12.1.17", "255.255.254.0")])
        for arg in ("", "0", "2", "-1", "word"):
            with self.assertRaises(ValueError):
                choose(rows, arg, "")
        self.assertEqual(choose(rows, "1", ""), ("10.12.1.17", "255.255.254.0", None))
        self.assertEqual(
            choose(rows, "1", "10.12.0.20"),
            ("10.12.1.17", "255.255.254.0", "10.12.0.20"),
        )
        with self.assertRaises(ValueError):
            choose(rows, "1", "10.12.2.2")

    def test_no_guess_from_bad_mask_or_inactive_interface(self):
        for x in ("0x0", "0xfff0fff0", "0xffffffff", "0xff000000"):
            self.assertEqual(interfaces(EXAMPLE.replace("0xfffffe00", x)), [])
        self.assertEqual(interfaces(EXAMPLE.replace("status: active", "status: inactive")), [])
