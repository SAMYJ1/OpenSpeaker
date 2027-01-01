"""Build the headless keyword + audio client. Does not touch a device or stock image."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path

from compile_net import compile_all, require
from wake_profile import profile
from wakeword import DEFAULT_NAME

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def compile_worker(target, out, work, zig, *, aliases=False):
    flags = [
        "-O3",
        "-std=c11",
        "-fno-strict-aliasing",
        "-Wall",
        "-Werror",
        "-I.",
        HERE / "neural.c",
        HERE / "frontend.c",
        HERE / "spot_lite.c",
        "parameters.S",
    ]
    if aliases:
        flags.extend(["-DOS_VOICE_ALIASES", "alias_weights.S"])
    if target == "armv7":
        command = [
            zig,
            "cc",
            "-target",
            "arm-linux-musleabihf",
            "-mcpu=cortex_a9",
            "-static",
            "-s",
            *flags,
            "-lm",
            "-Wl,--gc-sections",
        ]
    else:
        require(
            platform.system() == "Darwin" and platform.machine() == "arm64",
            "Mac target needs an Apple Silicon Mac",
        )
        command = ["clang", *flags]
    subprocess.run([*command, "-o", out], cwd=work, check=True)
    data = out.read_bytes()
    if aliases:
        require(data.count((work / "alias_weights.bin").read_bytes()) == 1)
    constants = (work / "constants.bin").read_bytes()
    require(
        len(constants) > 0 and data.count(constants) == 1,
        "embedded parameters do not match compiled graph",
    )


def compile_edge(target, out):
    env = dict(os.environ, CGO_ENABLED="0", GOENV="off", GOFLAGS="", GOWORK="off", GOPROXY="off")
    if target == "armv7":
        env.update(GOOS="linux", GOARCH="arm", GOARM="7")
    else:
        env.update(GOOS="darwin", GOARCH="arm64")
    subprocess.run(
        ["go", "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w -buildid=", "-o", out, "."],
        cwd=HERE.parent / "Transport",
        env=env,
        check=True,
    )


def static_arm(path):
    """Reject ELF shared-library interpreters or any dynamic section."""
    import struct

    data = path.read_bytes()
    require(
        data[:6] == b"\x7fELF\x01\x01" and struct.unpack_from("<H", data, 18)[0] == 40,
        "expected ARM ELF32",
    )
    offset = struct.unpack_from("<I", data, 28)[0]
    size, count = struct.unpack_from("<HH", data, 42)
    require(size >= 32 and count > 0 and offset + count * size <= len(data))
    types = [struct.unpack_from("<I", data, offset + i * size)[0] for i in range(count)]
    require(1 in types and 2 not in types and 3 not in types, "dynamic linkage in compact runtime")


def build(args):
    out = args.out.absolute()
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    model = args.model.resolve(strict=True)
    config = profile(model, args.wake)
    with tempfile.TemporaryDirectory(dir=out.parent) as stage:
        work = Path(stage).resolve()
        dest = work / "client"
        (dest / "bin").mkdir(parents=True)
        (dest / "kws").mkdir()
        (dest / "kws/profile.bin").write_bytes(config)
        compile_all(model, work)
        if args.voice_aliases:
            from alias_weights import extract

            extract(model, work)
        compile_worker(
            args.target, dest / "bin/spot-lite", work, args.zig, aliases=args.voice_aliases
        )
        compile_edge(args.target, dest / "bin/edge")
        if args.target == "armv7":
            for path in (dest / "bin").iterdir():
                static_arm(path)
        result = {
            str(f.relative_to(dest)): {
                "bytes": f.stat().st_size,
                "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
            }
            for f in sorted(dest.rglob("*"))
            if f.is_file()
        }
        require(
            set(result) == {"kws/profile.bin", "bin/spot-lite", "bin/edge"},
            "unintended runtime files",
        )
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        dest.rename(out)
        print(json.dumps({"target": args.target, "files": result}, indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("armv7", "mac"), required=True)
    parser.add_argument("--model", type=Path, default=ROOT / "build/assets/kws")
    parser.add_argument("--wake", default=DEFAULT_NAME)
    parser.add_argument(
        "--voice-aliases",
        action="store_true",
        help="Embed the fixed decoder for supervised, temporary vocabulary changes",
    )
    parser.add_argument("--zig", default="zig")
    parser.add_argument("--out", type=Path, required=True)
    build(parser.parse_args())
