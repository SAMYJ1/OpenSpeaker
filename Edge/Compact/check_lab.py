"""Read-only comparison of trusted OH2P 1.62.2 local lab files.

Verify the two independent input digests before invoking unsquashfs. This
checks the file tree and byte counts, not device compatibility, trust in new
code, signature acceptance or permission to install.
"""

import argparse
import json
import os
import random
import struct
import subprocess
import tempfile
from pathlib import Path

if __package__:
    from .measure import BUDGET, LIMIT, read_entries, require, sha, system_info
    from .plain_xz import inspect_plain
else:
    from measure import BUDGET, LIMIT, read_entries, require, sha, system_info
    from plain_xz import inspect_plain

PRESET = "opt/openspeaker"
SERVICE = "etc/init.d/openspeaker-check"
START = "etc/rc.d/S99openspeaker-check"
PROFILE = {
    "usr/share/mico/version": "e0e3b13762392f8ccaa26dd5fb5394f54a215d9a67588e639cecaad9f47b86f2",
    "etc/openwrt_release": "47ed3596a52b65a3b36afae3ad75a21dc2a823212122e1ce0040439b781fb1e2",
}


def read_verified(file, digest, *, original=False):
    require(file.is_file() and not file.is_symlink(), "expected a regular local file")
    size = file.stat().st_size
    require(
        size == LIMIT if original else 0 < size <= LIMIT and size % 4096 == 0,
        "size mismatch",
    )
    data = file.read_bytes()
    require(len(data) == size and sha(data) == digest.lower(), "wrong input digest")
    return data


def tail_report(original, used, length):
    require(0 < used <= len(original) and 0 < length <= len(original))
    after = original[used:]
    reaches = original[used:length]
    return {
        "stock_used_bytes": used,
        "candidate_padded_bytes": length,
        "capacity_margin_bytes": len(original) - length,
        "original_end_margin_bytes": used - length,
        "non_ff_after_stock": len(after) - after.count(255),
        "non_ff_in_candidate_range_after_stock": len(reaches) - reaches.count(255),
    }


def compare(stock, candidate, stamp, service):
    require(all(candidate.get(k) == v for k, v in stock.items()), "original tree changed")
    additions = {k: v for k, v in candidate.items() if k not in stock}
    combined = f"{PRESET}/bin/edge" in additions
    expected = {
        "opt": ("D", "755"),
        PRESET: ("D", "755"),
        PRESET + "/trial": ("D", "700"),
        PRESET + "/pair": ("D", "700"),
        PRESET + "/pair/space-reserve": ("R", "600"),
        PRESET + "/bin": ("D", "755"),
        PRESET + "/bin/audio-trial": ("S", "777", "edge") if combined else ("R", "755"),
        SERVICE: ("R", "755"),
        START: ("S", "777", "../init.d/openspeaker-check"),
    }
    if combined:
        expected.update(
            {
                PRESET + "/bin/edge": ("R", "755"),
                PRESET + "/bin/spot-lite": ("R", "755"),
                PRESET + "/kws": ("D", "755"),
                PRESET + "/kws/profile.bin": ("R", "644"),
                PRESET + "/lib": ("D", "755"),
                PRESET + "/lib/libopenspeaker-alsa.so": ("R", "644"),
            }
        )
    require(additions.keys() == expected.keys(), "unexpected lab paths")
    for path, (kind, mode, *link) in expected.items():
        record = additions[path]
        require(record[:5] == (kind, stamp, mode, 0, 0), "unexpected lab metadata")
        if kind == "S":
            require(list(record[5:]) == link, "wrong link target")
        if kind == "R":
            require(len(record) == 8 and 0 < record[5] <= LIMIT and record[-1] == 0)
    require(additions[SERVICE][6] == sha(service), "different trial entry")
    reserve = random.Random(723410).randbytes(BUDGET)
    require(
        additions[PRESET + "/pair/space-reserve"][5:7] == (BUDGET, sha(reserve)),
        "unexpected reservation contents",
    )
    return {
        "type": "combined" if combined else "status",
        "original_entries": len(stock),
        "changed": 0,
        "added": len(additions),
        "trial_folder_empty": True,
    }


def verify(base, base_sha, candidate, candidate_sha, *, plain_128=False):
    original = read_verified(base, base_sha, original=True)
    packed = read_verified(candidate, candidate_sha)
    compression = {"compression_profile": inspect_plain(packed)} if plain_128 else {}
    n, stamp, used = system_info(base)
    count, ts, length = system_info(candidate, blocks=(131072, 262144))
    require(n == 2117 and ts == stamp and count - n in (9, 15), "unexpected profile")
    require(
        len(packed) == (length + 4095) // 4096 * 4096 and not any(packed[length:]),
        "unexpected trailing data",
    )
    with tempfile.TemporaryDirectory(prefix="openspeaker-compare-") as tmp:
        root = Path(tmp)
        stock = read_entries(base.resolve(), root / "factory.pf")
        require(
            len(stock) == n and all(stock.get(k, ())[6:7] == (h,) for k, h in PROFILE.items()),
            "different factory build",
        )
        trial = read_entries(candidate.resolve(), root / "trial.pf")
        require(len(trial) == count)
        service = (Path(__file__).resolve().parents[1] / "OH2P" / "trial_service").read_bytes()
        report = compare(stock, trial, stamp, service)
    read_verified(base, base_sha, original=True)
    read_verified(candidate, candidate_sha)
    return {
        **report,
        **compression,
        **tail_report(original, used, len(packed)),
        "block_bytes": struct.unpack_from("<I", packed, 12)[0],
        "boot_verified": False,
        "capture_allowed": False,
    }


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--base-sha256", required=True)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--candidate-sha256", required=True)
    parser.add_argument(
        "--plain-128",
        action="store_true",
        help="Require 128 KiB blocks, plain LZMA2, CRC32 and no BCJ filters",
    )
    opt = parser.parse_args()
    try:
        result = verify(
            opt.base, opt.base_sha256, opt.candidate, opt.candidate_sha256, plain_128=opt.plain_128
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Comparison failed. {exc}\n")
    print(json.dumps(result, indent=2))
