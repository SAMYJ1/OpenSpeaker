"""Offline RC7 image checks and single-speaker enrolment. No board access."""

import os
import secrets
import stat
import tempfile
from pathlib import Path

from Edge.Compact.measure import require, sha
from Edge.OH2P import session_volume as vol
from Edge.OH2P import voice_volume as voice
from Edge.OH2P.renew import DEVICE_FILES, initialize, unlock, verify_device


def renew_service():
    old = voice.voice_service()
    require(old.count(b"--voice-check-once") == 1)
    return old.replace(b"--voice-check-once", b"--owner-pilot").replace(
        b"# RC6 restricted pilot. No PCM until separate local proof and manual consent.",
        b"# RC7 enrolment. Local veto first. No active session or PCM at boot.",
    )


def check_layer(stock, base, pins, inputs):
    result = voice._check_layer(stock, base, pins, inputs, renew_service())
    return dict(result, type="renewable_voice")


def checked_renewal(inputs, folder):
    return voice._checked_voice(inputs, folder, check_layer)


def stage_enrolled(inputs, device, owner_path, password):
    """Create a private, identity-bearing copy only within a private staging directory."""
    device = Path(device)
    root = device.parent
    st = root.lstat()
    require(
        device.name == "device"
        and stat.S_ISDIR(st.st_mode)
        and st.st_uid == os.getuid()
        and not st.st_mode & 0o077
    )
    volume = root / "private-enrolled.squashfs"
    require(not volume.exists() and not volume.is_symlink())
    with tempfile.TemporaryDirectory(dir=root, prefix="rc7-build-") as folder:
        d = Path(folder).resolve()
        entries = checked_renewal(inputs, d)
        owner = unlock(owner_path, password)
        verify_device(device, owner)
        files = {n: (device / n).read_bytes() for n in DEVICE_FILES}
        require(DEVICE_FILES == vol.DEVICE_FILES - {"host.der"})
        expected = vol._insert(d / "base.pf", d / "session.pf", entries, files)
        require(len(expected) == 2135)
        scratch = vol._pack(inputs, d, expected)
        verify_device(device, unlock(owner_path, password))
        require(all((device / n).read_bytes() == v for n, v in files.items()))
        os.link(scratch, volume)
    return volume


def rehearsal(inputs):
    """Use a temporary, unrelated identity. No network and no saved credentials."""
    with tempfile.TemporaryDirectory(prefix="openspeaker-lab-") as session:
        d = Path(session)
        password = secrets.token_urlsafe().encode()
        owner = d / "lab.osowner"
        initialize(owner, d / "device", password)
        image = stage_enrolled(inputs, d / "device", owner, password)
        data = image.read_bytes()
        require(image.stat().st_mode & 0o777 == 0o600 and owner.read_bytes() not in data)
        report = {
            "enrolled_bytes": len(data),
            "remaining": vol.LIMIT - len(data),
            "files_checked": 2135,
            "owner_key_included": False,
            "listener_started": False,
            "device_accessed": False,
            "sha256": sha(data),
        }
    require(not d.exists())
    return dict(report, ephemeral_copy_removed=True)
