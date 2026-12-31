"""Build a user-space ARMv7 test bundle without reading a device or a firmware image."""

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from wakeword import DEFAULT_NAME, keywords

ROOT = Path(__file__).resolve().parents[2]
DEPS = json.loads(Path(__file__).with_name("dependencies.json").read_text())
LIB = "lib/arm-linux-gnueabihf"
FILES = {
    "armhf": {
        "libsherpa-onnx-c-api.so": "libsherpa-onnx-c-api.so",
        "libonnxruntime.so": "libonnxruntime.so",
    },
    "libc6": {
        LIB + "/" + name: name
        for name in (
            "ld-linux-armhf.so.3",
            "libc.so.6",
            "libm.so.6",
            "libdl.so.2",
            "libpthread.so.0",
            "librt.so.1",
        )
    },
    "libgcc-s1": {LIB + "/libgcc_s.so.1": "libgcc_s.so.1"},
    "libstdc++6": {"usr/lib/arm-linux-gnueabihf/libstdc++.so.6.0.30": "libstdc++.so.6"},
    "gcc-12-base": {"usr/share/doc/gcc-12-base/copyright": "GCC-Debian.txt"},
}
FILES["libc6"]["usr/share/doc/libc6/copyright"] = "glibc-Debian.txt"


def run(*args, **kw):
    return subprocess.run(list(map(str, args)), check=True, **kw)


def asset(key, cache):
    spec = DEPS[key]
    local = cache / spec["name"]
    if not local.exists():
        tmp = local.with_suffix(".partial")
        run(
            "curl",
            "-qfsSL",
            "--proto",
            "=https",
            "--retry",
            "2",
            "--max-time",
            "360",
            "--max-filesize",
            spec["bytes"],
            "-o",
            tmp,
            spec["url"],
        )
        tmp.replace(local)
    if (
        local.stat().st_size != spec["bytes"]
        or hashlib.sha256(local.read_bytes()).hexdigest() != spec["sha256"]
    ):
        raise ValueError("Incorrect dependency: " + spec["name"])
    return local


def libraries(cache, dest):
    for key, items in FILES.items():
        path = asset(key, cache)
        options = {"name": path, "mode": "r|bz2"}
        if key != "armhf":
            data = run("bsdtar", "-xOf", path, "data.tar.xz", stdout=subprocess.PIPE).stdout
            options = {"fileobj": io.BytesIO(data), "mode": "r|xz"}
        found = set()
        with tarfile.open(**options) as file:
            for entry in file:
                if not entry.isfile():
                    continue
                src = Path(entry.name).name if key == "armhf" else entry.name.removeprefix("./")
                if src not in items:
                    continue
                found.add(src)
                name = items[src]
                target = dest / ("notices" if name.endswith(".txt") else "lib") / name
                with target.open("xb") as output:
                    shutil.copyfileobj(file.extractfile(entry), output)
                if name.startswith("ld-linux-"):
                    target.chmod(0o700)
        if found != set(items):
            raise ValueError("Library missing: " + key)


def prepare(args):
    out = args.out.resolve()
    cache = args.cache.resolve()
    build = args.build.resolve()
    assets = build / "assets"
    if not (assets / "kws/tokens.txt").is_file():
        raise ValueError("Build OpenSpeaker first")
    cache.mkdir(exist_ok=True, parents=True)
    out.mkdir(exist_ok=False, mode=0o700, parents=True)
    for name in ("lib", "kws", "bin", "notices"):
        (out / name).mkdir(mode=0o700)
    libraries(cache, out)
    for name in ("tokens.txt", "encoder.onnx", "decoder.onnx", "joiner.onnx", "silero.onnx"):
        shutil.copyfile(assets / "kws" / name, out / "kws" / name)
    (out / "kws/keywords.txt").write_text(keywords(assets / "kws", args.wake))
    run(
        args.zig,
        "cc",
        "-target",
        "arm-linux-gnueabihf.2.25",
        "-mcpu=cortex_a9",
        "-O2",
        "-std=c11",
        "-Wall",
        "-Werror",
        "-ffunction-sections",
        "-fdata-sections",
        "-I" + str(assets / "lib"),
        ROOT / "Edge/Wake/spot.c",
        ROOT / "Sources/Voice.c",
        "-Wl,--gc-sections",
        "-Wl,--allow-shlib-undefined",
        "-L" + str(out / "lib"),
        "-lsherpa-onnx-c-api",
        "-lm",
        "-o",
        out / "bin/spot",
    )
    if args.strip:
        for file in ["bin/spot", "lib/libonnxruntime.so", "lib/libsherpa-onnx-c-api.so"]:
            run(args.strip, "--strip-unneeded", out / file)
    run(
        "go",
        "build",
        "-trimpath",
        "-buildvcs=false",
        "-ldflags=-s -w",
        "-o",
        out / "bin/edge",
        ".",
        cwd=ROOT / "Edge/Transport",
        env=dict(os.environ, GOOS="linux", GOARCH="arm", GOARM="7", CGO_ENABLED="0"),
    )
    print("Built", out, "(user-mode lab only, no installer or credentials)")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--build", type=Path, default=ROOT / "build")
    p.add_argument("--zig", default="zig")
    p.add_argument("--strip", help="Optional ARM GNU strip executable")
    p.add_argument("--wake", default=DEFAULT_NAME)
    os.umask(0o077)
    prepare(p.parse_args())
