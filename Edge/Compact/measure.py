"""Measure a private SquashFS build and compare each entry. No image is exported.

Intended only for trusted, already verified OH2P data on the build host.
No mounting, root privileges, hardware connections, startup or shell commands.
"""

import argparse
import hashlib
import json
import os
import random
import re
import struct
import subprocess
import tempfile
from collections import Counter
from pathlib import Path, PurePosixPath

if __package__:
    from .plain_xz import inspect_plain
else:
    from plain_xz import inspect_plain

LIMIT = 40 * 1024 * 1024
# Use a random-looking reservation large enough for a test identity and settings.
# No operational certificate, identity or private key enters the comparison.
BUDGET = 16 * 1024
MARK = b"#\n# START OF DATA - DO NOT MODIFY\n#\n"
NEW_PATHS = ("bin/edge", "bin/spot-lite", "kws/profile.bin")
SHARED_LIBRARY = "lib/libopenspeaker-alsa.so"


def require(condition, why="invalid filesystem input"):
    if not condition:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(pseudo):
    header, payload = pseudo.read_bytes().split(MARK, 1)
    entries = {}
    for row in header.splitlines():
        # Never allow executable pseudo-file definitions, host paths, escapes,
        # dynamic generators or xattrs. The reference uses R records for data.
        fields = row.decode().split(" ")
        require(len(fields) >= 6)
        name, kind, ts, mode, uid, gid, *more = fields
        require(kind in ("R", "D", "C", "S"), "unsupported entry type")
        require(name not in entries and name and (name == "/" or not name.startswith("/")))
        require(
            ".." not in PurePosixPath(name).parts and "\\" not in name and not name.startswith("#")
        )
        require(re.fullmatch("[0-7]{3,4}", mode) is not None)
        require(all(x.isdecimal() for x in (ts, uid, gid)))
        if kind == "R":
            size, offset, flag = map(int, more)
            require(0 <= offset and 0 <= size and offset + size <= len(payload))
            more = [size, sha(payload[offset : offset + size]), flag]
        elif kind == "D":
            require(not more)
        elif kind == "S":
            require(len(more) == 1 and not more[0].endswith("\\"))
        else:
            require(len(more) == 2 and all(x.isdecimal() for x in more))
        entries[name] = (kind, int(ts), mode, int(uid), int(gid), *more)
    return entries


def read_entries(image, pseudo):
    with pseudo.open("xb") as f:
        subprocess.run(
            [
                "unsquashfs",
                "-processors",
                "1",
                "-strict-errors",
                "-no-progress",
                "-pf",
                "-",
                image,
            ],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=f,
        )
    return manifest(pseudo)


def system_info(image, *, blocks=(131072,)):
    with image.open("rb") as f:
        header = f.read(96)
    require(len(header) == 96 and header[:4] == b"hsqs", "expected a SquashFS filesystem")
    inodes, ts, block = struct.unpack_from("<III", header, 4)
    comp, _, flags, _, major, minor = struct.unpack_from("<6H", header, 20)
    used = struct.unpack_from("<Q", header, 40)[0]
    require(
        comp == 4 and block in blocks and (major, minor) == (4, 0) and flags & 0x200,
        "unexpected data block size or format, expected XZ, SquashFS 4.0, no xattrs",
    )
    require(0 < used <= image.stat().st_size)
    return inodes, ts, used


def append_payload(source, working, package, stamp):
    # Only newly added objects appear beneath this previously absent directory.
    head, data = source.read_bytes().split(MARK, 1)
    extra = bytearray()
    lines = []
    for name in (
        "opt",
        "opt/openspeaker",
        "opt/openspeaker/bin",
        "opt/openspeaker/kws",
        "opt/openspeaker/pair",
    ):
        lines.append(f"{name} D {stamp} 755 0 0\n")
    if SHARED_LIBRARY in package:
        lines.append(f"opt/openspeaker/lib D {stamp} 755 0 0\n")
    for name, blob in sorted(package.items()):
        mode = "755" if name.startswith("bin/") else "600" if name.startswith("pair/") else "644"
        lines.append(
            f"opt/openspeaker/{name} R {stamp} {mode} 0 0 {len(blob)} {len(data) + len(extra)} 0\n"
        )
        extra.extend(blob)
    with working.open("xb") as stream:
        for chunk in (head, "".join(lines).encode(), MARK, data, extra):
            stream.write(chunk)
    return manifest(working)


def repack(temp, label, pseudo, expected, stock, stamp):
    blank = temp / "empty"
    image = temp / (label + ".squashfs")
    kind, root_time, mode, uid, gid = stock["/"]
    require(kind == "D")
    opts = [
        "-comp",
        "xz",
        "-b",
        "131072",
        "-no-xattrs",
        "-exports",
        "-noappend",
        "-no-progress",
        "-processors",
        "5",
        "-no-recovery",
        "-mkfs-time",
        str(stamp),
        "-root-mode",
        mode,
        "-root-uid",
        str(uid),
        "-root-gid",
        str(gid),
        "-root-time",
        str(root_time),
    ]
    subprocess.run(
        ["mksquashfs", blank, image, "-pf", pseudo, *opts],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    after = temp / (label + "-readback.pf")
    actual = read_entries(image, after)
    require(actual == expected, "content or metadata changed while packing")
    require(all(actual.get(k) == v for k, v in stock.items()), "a stock entry changed")
    require(all(k in stock or k == "opt" or k.startswith("opt/openspeaker") for k in actual))
    _, _, used = system_info(image)
    size = image.stat().st_size
    after.unlink()
    return {
        "compression_profile": inspect_plain(image.read_bytes()),
        "used_bytes": used,
        "padded_bytes": size,
        "headroom_bytes": LIMIT - size,
        "stock_entries_verified": len(stock),
        "new_entries": len(actual) - len(stock),
        "sha256": sha(image.read_bytes()),
    }


def measure(base, bundle, expected_hash, shared=None):
    from build import static_arm

    require(
        base.is_file() and not base.is_symlink() and base.stat().st_size <= LIMIT,
        "provide a verified regular file, never a device",
    )
    require(sha(base.read_bytes()) == expected_hash.lower(), "backup digest mismatch")
    inodes, stamp, used = system_info(base)
    files = {str(f.relative_to(bundle)) for f in bundle.rglob("*") if f.is_file()}
    require(
        files == set(NEW_PATHS) and not any(p.is_symlink() for p in bundle.rglob("*")),
        "unexpected bundle files",
    )
    package = {}
    for f in NEW_PATHS:
        p = bundle / f
        if f.startswith("bin/"):
            static_arm(p)
        package[f] = p.read_bytes()
    if shared is not None:
        require(shared.is_file() and not shared.is_symlink() and shared.stat().st_size <= LIMIT)
        data = shared.read_bytes()
        require(
            len(data) >= 52
            and data[:6] == b"\x7fELF\x01\x01"
            and struct.unpack_from("<HH", data, 16) == (3, 40)
            and struct.unpack_from("<I", data, 36)[0] & 0x400
            and b"os_shared_capture\x00" in data
            and b"os_shared_output\x00" in data,
            "expected ARM hard-float audio backend",
        )
        package[SHARED_LIBRARY] = data
    package["pair/space-reserve"] = random.Random(723410).randbytes(BUDGET)
    with tempfile.TemporaryDirectory(prefix="openspeaker-size-") as t:
        folder = Path(t).resolve()
        (folder / "empty").mkdir()
        original = folder / "original.pf"
        stock = read_entries(base.resolve(), original)
        require(
            inodes == len(stock) and "/" in stock and "opt" not in stock,
            "unexpected base layout",
        )
        control = repack(folder, "control", original, stock, stock, stamp)
        stage = folder / "added.pf"
        expected = append_payload(original, stage, package, stamp)
        candidate = repack(folder, "compact", stage, expected, stock, stamp)
        return {
            "region_bytes": LIMIT,
            "original_filesystem_bytes": used,
            "stock_entry_types": dict(Counter(row[0] for row in stock.values())),
            "added_file_bytes": {k: len(v) for k, v in package.items()},
            "control": control,
            "candidate": candidate,
            "fits": candidate["headroom_bytes"] >= 0,
            "physical_audio_validated": False,
            "boot_tested": False,
        }


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--shared", type=Path, help="include the optional ARM shared audio adapter")
    options = parser.parse_args()
    details = measure(options.base, options.bundle, options.sha256, options.shared)
    print(json.dumps(details, indent=2))
    if not details["fits"]:
        raise SystemExit(2)
