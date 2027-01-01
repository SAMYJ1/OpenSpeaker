import unittest

from Edge.OH2P.home_updates import FACTORY
from Edge.OH2P.home_volume import HOME_PATHS, check_layer, home_service


class HomeImage(unittest.TestCase):
    def test_dedicated_daily_boot(self):
        s = home_service()
        self.assertIn(b"audio-trial --home", s)
        self.assertNotIn(b"--owner-pilot", s)
        self.assertNotIn(b"--status-once", s)
        self.assertIn(b"procd_set_param respawn", s)
        self.assertLess(s.index(b"permit.json"), s.index(b"procd_open_instance"))
        self.assertEqual(set(FACTORY), set(HOME_PATHS))
        with self.assertRaises(ValueError):
            check_layer({}, {}, {}, None)
