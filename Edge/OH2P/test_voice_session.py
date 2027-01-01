import tempfile
import unittest
from pathlib import Path

from Edge.OH2P.voice_session import local_response


class NoCloud(unittest.TestCase):
    def test_absent_assets_prevent_start(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            self.assertRaises((OSError, ValueError)),
            local_response(Path(tmp)),
        ):
            self.fail("missing model must not fall back to another voice")
