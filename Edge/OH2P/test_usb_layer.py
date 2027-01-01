"""USB boot extension policy checks, using only synthetic trees."""

import hashlib
import random
import subprocess
import unittest
from pathlib import Path

from Edge.Compact.check_lab import PRESET, SERVICE, START
from Edge.OH2P import usb_layer as layer


class GuardedUSB(unittest.TestCase):
    def test_does_not_transform_unrecognized_code(self):
        bad = b"#!/bin/sh\nboot_uac2(){ echo mock; }\n"
        with self.assertRaises(ValueError):
            layer.usb_script(bad)
        with self.assertRaises(ValueError):
            layer.service_script(bad)

    def test_dispatch_and_fallback(self):
        def called(supported, decline, rollback):
            script = layer.guarded_bind(b"bind_audio\n").decode()
            self.assertEqual(script.count("bind_audio"), 2)
            script = script.replace("[ -f /opt/openspeaker/trial/permit.json ]", "true")
            script = script.replace("[ -x /opt/openspeaker/bin/usb-boot ]", "true")
            script = script.replace("/opt/openspeaker/bin/usb-boot", "addon")
            scenario = f"""
times=0
addon() {{
case "$1" in
--prepare) return {int(not supported)};;
--rollback) return {int(not rollback)};;
*) exit 7;;
esac
}}
bind_audio() {{
times=$((times+1))
if [ "$times" = 1 ];then return {int(decline)};fi
return 0
}}
{script}
echo "$times"
"""
            return int(subprocess.check_output(["/bin/sh"], input=scenario.encode()))

        self.assertEqual(called(False, False, False), 1)
        self.assertEqual(called(False, True, False), 1)
        self.assertEqual(called(True, False, True), 1)
        self.assertEqual(called(True, True, False), 1)
        self.assertEqual(called(True, True, True), 2)

    def test_only_one_exact_factory_change(self):
        def regular(b, mode="755"):
            return ("R", 1, mode, 0, 0, len(b), hashlib.sha256(b).hexdigest(), 0)

        directory = ("D", 1, "755", 0, 0)
        private = ("D", 1, "700", 0, 0)
        old = ("/", layer.SCRIPT, "locked")
        stock = {
            old[0]: directory,
            old[1]: ("R", 1, "775", 0, 0, 5561, layer.ORIGINAL, 0),
            old[2]: regular(b"original"),
        }
        helper = regular(b"simulated")
        service = Path(__file__).with_name("trial_service").read_bytes()
        master = {
            **stock,
            layer.SCRIPT: ("R", 1, "775", 0, 0, *layer.GUARDED_USB, 0),
            SERVICE: regular(layer.service_script(service)),
            START: ("S", 1, "777", 0, 0, "../init.d/openspeaker-check"),
            "opt": directory,
            PRESET: directory,
            PRESET + "/trial": private,
            PRESET + "/pair": private,
            PRESET + "/bin": directory,
            PRESET + "/bin/audio-trial": regular(b"status"),
            PRESET + "/pair/space-reserve": regular(random.Random(723410).randbytes(16384), "600"),
            layer.HELPER: helper,
        }
        good = layer.checked_layout(stock, master, 1, service, helper[6])
        self.assertEqual(good["changed_paths"], [layer.SCRIPT])
        self.assertTrue(good["trial_folder_empty"])
        for path in (layer.HELPER, layer.SCRIPT, "locked", SERVICE, "unexpected"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                layer.checked_layout(
                    stock, {**master, path: regular(b"change")}, 1, service, helper[6]
                )
