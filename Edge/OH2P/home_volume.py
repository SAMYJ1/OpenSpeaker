"""Build the private Home profile. No access to hardware or live mount points."""

import os
import tempfile
from pathlib import Path

from Edge.Compact.measure import require
from Edge.OH2P import session_volume as volume
from Edge.OH2P import voice_volume as voice
from Edge.OH2P.home_identity import FILES, verify_identity
from Edge.OH2P.home_updates import FACTORY

# Expected digests for all four owner maintenance policy changes, verified
# independently of the data used to assemble the candidate.
HOME_PATHS = {
    "bin/ota": (10856, "e4da6f17e98a3badaf0746b12dd27ec811623501f7407709d1f642bf0da9dcbb"),
    "bin/flash.sh": (5066, "36ff7f2ac4ac949e564a78ad632ccdc5a9c5a39b8e41cd7b65dafb60e43cbbe0"),
    "sbin/sysupgrade": (6592, "895a27f88b7309b2fe72e7d6696ad72ade7a2158cd0b665275d076798ccfd93e"),
    "etc/crontabs/root": (187, "cba485b5ec5fcab45ff64df6988bb82a6e553adb46a4ca1492a1e38566e689c2"),
}


def home_service():
    s = voice.voice_service()
    require(s.count(b"--voice-check-once") == 1 and s.count(b"procd_close_instance") == 1)
    return (
        s.replace(b"--voice-check-once", b"--home")
        .replace(
            b"# RC6 restricted pilot. No PCM until separate local proof and manual consent.",
            b"# OpenSpeaker Home. Only a provisioned device starts local wake service.",
        )
        .replace(
            b"    procd_close_instance",
            b"    procd_set_param respawn 60 5 3\n    procd_close_instance",
        )
    )


def check_layer(stock, base, pins, inputs):
    require(
        set(FACTORY) == set(HOME_PATHS)
        and set(FACTORY) <= stock.keys()
        and set(FACTORY) <= base.keys()
    )
    expected = dict(stock)
    for name, new in HOME_PATHS.items():
        f = stock[name]
        require(len(f) == 8 and f[0] == "R" and f[6] == FACTORY[name] and f[-1] == 0)
        require(base[name] == (*f[:5], *new, 0), "Unexpected Home update rules")
        expected[name] = base[name]
    result = voice._check_layer(expected, base, pins, inputs, home_service())
    return dict(
        result,
        type="home",
        changed=1 + len(FACTORY),
        changed_paths=sorted([*result["changed_paths"], *FACTORY]),
    )


def checked_home(inputs, folder):
    return voice._checked_voice(inputs, folder, check_layer)


def stage_home(inputs, root):
    root = Path(root)
    require(
        root.is_dir()
        and not root.is_symlink()
        and root.stat().st_uid == os.getuid()
        and not root.stat().st_mode & 0o077
    )
    verify_identity(root)
    dest = root / "one-speaker.squashfs"
    require(not dest.exists() and not dest.is_symlink())
    with tempfile.TemporaryDirectory(dir=root, prefix="proof-") as tmp:
        d = Path(tmp)
        entries = checked_home(inputs, d)
        files = {n: (root / "device" / n).read_bytes() for n in FILES}
        expected = volume.insert_devices(d / "base.pf", d / "session.pf", entries, files)
        require(len(expected) == 2136)
        private = volume._pack(inputs, d, expected)
        verify_identity(root)
        require(all((root / "device" / n).read_bytes() == b for n, b in files.items()))
        os.link(private, dest)
    return dest
