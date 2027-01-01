"""Exercise owner update policy with synthetic script bodies only."""

import subprocess
import unittest

from Edge.OH2P.home_updates import change, transform


class HomeUpdates(unittest.TestCase):
    def test_known_install_paths_fail_before_invoking_original(self):
        mock = b'#!/bin/sh\nprintf "%s" "install reached"\n'
        for path in ["bin/ota", "bin/flash.sh", "sbin/sysupgrade"]:
            for arg in ["slient", "silent", "upgrade", "ble", "test", "", "-F", "new_action"]:
                with self.subTest(path=path, arg=arg):
                    result = subprocess.run(
                        ["/bin/sh", "-s", "--", arg],
                        input=change(path, mock),
                        capture_output=True,
                        timeout=1,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn(b"install reached", result.stdout)
                    self.assertIn(b"OpenSpeaker", result.stderr)

    def test_query_and_boot_ack_can_still_report(self):
        body = b'#!/bin/sh\nprintf "%s" "$1"\n'
        for name in ["check", "success"]:
            self.assertEqual(
                subprocess.check_output(
                    ["/bin/sh", "-s", "--", name], input=change("bin/ota", body)
                ),
                name.encode(),
            )

    def test_exactly_one_upgrade_job_removed_other_cron_is_unchanged(self):
        rest = b"42 8 * * * /bin/clock\n"
        job = b"* 3 * * * /bin/ota slient  # check ota\n"
        self.assertEqual(change("etc/crontabs/root", job + rest), rest)
        for content in [job + job, rest, job + b"0 12 * * * /bin/ota upgrade\n"]:
            with self.assertRaises(ValueError):
                change("etc/crontabs/root", content)

    def test_unrelated_system_and_unknown_revision_refused(self):
        for n in ["bin/ota", "etc/crontabs/root", "etc/passwd", "nonexistent"]:
            with self.assertRaises(ValueError):
                transform(n, b"#!/bin/sh\nexit 0\n")
