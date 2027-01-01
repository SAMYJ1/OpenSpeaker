"""Build a disposable, paired status-only SquashFS in a private lab session.

No device interfaces. Existing files are never opened for writing. The only
permitted change is replacing an inert size reservation with the five files
from a newly created local status session. No host private key is included.
"""

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from Edge.Compact.check_lab import PRESET, compare, read_verified
from Edge.Compact.measure import (
    BUDGET,
    LIMIT,
    MARK,
    manifest,
    require,
    sha,
    system_info,
)
from Edge.Compact.plain_xz import inspect_plain
from Edge.OH2P.pair_trial import DEVICE_FILES, verify_material

RESERVE = PRESET + "/pair/space-reserve"
TRIAL = PRESET + "/trial/"
STAMP = 1776396243


@dataclass(frozen=True)
class VolumeInputs:
    # Hashes come from an independent trusted manifest on the local Mac.
    factory: Path
    factory_sha256: str
    master: Path
    master_sha256: str
    program_sha256: str
    unpacker: Path
    packer: Path
    usb_helper_sha256: str | None = None


def local_run(tool, args, folder, *, output=subprocess.DEVNULL):
    require(tool.is_absolute() and tool.is_file() and not tool.is_symlink())
    subprocess.run(
        [tool, *args],
        cwd=folder,
        env={
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "C",
            "HOME": str(folder),
            "TMPDIR": str(folder),
        },
        check=True,
        timeout=100,
        stdin=subprocess.DEVNULL,
        stdout=output,
        stderr=subprocess.DEVNULL,
    )


def tree(tool, volume, pseudo):
    # Only read a local regular file. Never accept a device or mount point.
    require(volume.is_file() and not volume.is_symlink() and 0 < volume.stat().st_size <= LIMIT)
    with pseudo.open("xb") as stream:
        local_run(
            tool,
            [
                "-processors",
                "1",
                "-strict-errors",
                "-no-progress",
                "-pf",
                "-",
                volume.resolve(),
            ],
            pseudo.parent,
            output=stream,
        )
    return manifest(pseudo)


def checked_master(inputs, folder):
    original = read_verified(inputs.factory, inputs.factory_sha256, original=True)
    master = read_verified(inputs.master, inputs.master_sha256)
    n, ts, _ = system_info(inputs.factory)
    m, ts2, used = system_info(inputs.master)
    expected_count = 2126 if inputs.usb_helper_sha256 is None else 2127
    require(n == 2117 and m == expected_count and ts == ts2 == STAMP and not any(master[used:]))
    inspect_plain(master)
    a = folder / "factory.sqfs"
    b = folder / "master.sqfs"
    # Work only from the exact byte strings that passed the input checks.
    a.write_bytes(original)
    b.write_bytes(master)
    old = tree(inputs.unpacker, a, folder / "factory.pf")
    base = tree(inputs.unpacker, b, folder / "base.pf")
    service = Path(__file__).with_name("trial_service").read_bytes()
    if inputs.usb_helper_sha256 is None:
        status = compare(old, base, STAMP, service)
    else:
        from Edge.OH2P.usb_layer import checked_layout

        status = checked_layout(old, base, STAMP, service, inputs.usb_helper_sha256)
    require(
        len(old) == n
        and len(base) == m
        and status["type"] == "status"
        and status["trial_folder_empty"]
    )
    require(base[PRESET + "/bin/audio-trial"][6] == inputs.program_sha256)
    return base


def insert_devices(pseudo, destination, entries, files):
    require(set(files) == DEVICE_FILES)
    return _insert(pseudo, destination, entries, files)


def _insert(pseudo, destination, entries, files):
    require(
        files
        and set(files) <= DEVICE_FILES
        and all(files.values())
        and sum(map(len, files.values())) <= BUDGET
    )
    require(RESERVE in entries and not any(n.startswith(TRIAL) for n in entries))
    header, body = pseudo.read_bytes().split(MARK, 1)
    # Only data records, no shell expansion or generator pseudo-files.
    lines = [
        line + b"\n" for line in header.splitlines() if line.split(b" ", 1)[0] != RESERVE.encode()
    ]
    expected = dict(entries)
    del expected[RESERVE]
    extra = bytearray()
    for name, data in sorted(files.items()):
        path = TRIAL + name
        expected[path] = ("R", STAMP, "600", 0, 0, len(data), sha(data), 0)
        lines.append(f"{path} R {STAMP} 600 0 0 {len(data)} {len(body) + len(extra)} 0\n".encode())
        extra.extend(data)
    with destination.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(b"".join(lines))
        out.write(MARK)
        out.write(body)
        out.write(extra)
    require(manifest(destination) == expected)
    return expected


def _pack(inputs, d, expected):
    (d / "empty").mkdir(mode=0o700)
    scratch = d / "session.sqfs"
    args = [
        d / "empty",
        scratch,
        "-pf",
        d / "session.pf",
        "-comp",
        "xz",
        "-b",
        "131072",
        "-no-xattrs",
        "-exports",
        "-noappend",
        "-no-progress",
        "-processors",
        "4",
        "-no-recovery",
        "-mkfs-time",
        str(STAMP),
        "-root-mode",
        "755",
        "-root-uid",
        "0",
        "-root-gid",
        "0",
        "-root-time",
        str(STAMP),
    ]
    local_run(inputs.packer, args, d)
    require(scratch.is_file() and not scratch.is_symlink() and scratch.stat().st_size <= LIMIT)
    os.chmod(scratch, 0o600)
    count, stamp, used = system_info(scratch)
    raw = scratch.read_bytes()
    require(len(raw) == (used + 4095) // 4096 * 4096 and not any(raw[used:]))
    require(count == len(expected) and stamp == STAMP)
    inspect_plain(raw)
    actual = tree(inputs.unpacker, scratch, d / "proof.pf")
    require(actual == expected)
    return scratch


def stage(inputs, device, window, target):
    """Only within temporary_material. Caller owns and closes that context."""
    return _stage(inputs, device, window, target, checked_master, "private-status.squashfs")


def _stage(inputs, device, window, target, validate, filename):
    require(filename in ("private-status.squashfs", "private-voice.squashfs"))
    root = device.parent
    require(device.name == "device" and not root.is_symlink() and root.is_dir())
    require(root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077)
    require(window.may_start())
    verify_material(root, window, target)
    volume = root / filename
    require(not volume.exists() and not volume.is_symlink())
    with tempfile.TemporaryDirectory(dir=root, prefix="verify-") as tmp:
        d = Path(tmp).resolve()
        entries = validate(inputs, d)
        names = {p.name for p in device.iterdir()}
        require(names == DEVICE_FILES and window.may_start())
        files = {name: (device / name).read_bytes() for name in sorted(DEVICE_FILES)}
        expected = insert_devices(d / "base.pf", d / "session.pf", entries, files)
        scratch = _pack(inputs, d, expected)
        require(window.may_start())
        verify_material(root, window, target)
        # Publish only after checking every node. Never replace an existing path.
        os.link(scratch, volume)
    return volume


def rehearsal(inputs):
    """Exercise the real format with isolated test identities. Bind no address."""
    from Edge.OH2P.pair_trial import temporary_material

    with temporary_material("10.0.0.1", 48527) as (root, window):
        path = stage(inputs, root / "device", window, "10.0.0.1:48527")
        size = path.stat().st_size
        require(path.parent == root and window.may_start())
    require(not root.exists())
    return {
        "session_volume_bytes": size,
        "ephemeral_copy_removed": True,
        "listener_started": False,
        "private_identity_exported": False,
        "boot_verified": False,
        "device_accessed": False,
    }


async def receive_volume(inputs, host, port, staged, *, transport=None):
    """Prepare one private volume and listen on one explicit LAN interface."""
    from functools import partial

    from Edge.OH2P.pair_trial import receive_once

    return await receive_once(
        host, port, staged, prepare=partial(stage, inputs), transport=transport
    )
