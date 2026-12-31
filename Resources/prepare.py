"""Prepare the offline models used by the app. Only extract pinned model or library files."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

base = Path(__file__).resolve().parent
manifest = json.loads((base / "dependencies.json").read_text())
target = Path(sys.argv[1]).resolve()
cache = Path(sys.argv[2]).resolve()
cache.mkdir(exist_ok=True, parents=True)
for name, o in manifest.items():
    plain = o.get("folder")
    p = cache / (name if plain else name + (".onnx" if name == "vad" else ".tar.bz2"))
    if not p.exists():
        subprocess.run(
            [
                "/usr/bin/curl",
                "-qfsSL",
                "--proto",
                "=https",
                "--retry",
                "2",
                "--max-time",
                "480",
                "--max-filesize",
                str(o["bytes"]),
                "-o",
                str(p) + ".partial",
                o["url"],
            ],
            check=True,
        )
        os.replace(str(p) + ".partial", p)
    if p.stat().st_size != o["bytes"] or hashlib.sha256(p.read_bytes()).hexdigest() != o["sha256"]:
        raise ValueError("integrity failed: " + str(p))
    print("verified", name, flush=True)
    if plain:
        if plain not in ("lib", "intent") or Path(name).name != name:
            raise ValueError("invalid dependency destination")
        dest = target / plain
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest / name)
        continue
    if name == "vad":
        shutil.copyfile(p, target / "kws" / "silero.onnx")
        continue
    with tarfile.open(p, mode="r|bz2") as t:
        for m in t:
            if not m.isfile():
                continue
            f = Path(m.name).name
            if name == "native-tts" and f in (
                "libsherpa-onnx-c-api.dylib",
                "libonnxruntime.dylib",
                "c-api.h",
            ):
                dest = target / "lib" / f
            elif name == "kws" and (
                f in ("tokens.txt", "en.phone")
                or f.endswith("chunk-8-left-64.int8.onnx")
                or f.startswith("decoder-")
                and f.endswith("chunk-8-left-64.onnx")
            ):
                dest = target / "kws" / ((f.split("-")[0] + ".onnx") if f.endswith(".onnx") else f)
            elif name == "sense" and f in ("model.int8.onnx", "tokens.txt"):
                dest = target / "asr" / f
            elif (
                name == "tts"
                and f
                in (
                    "model.onnx",
                    "tokens.txt",
                    "lexicon.txt",
                    "number.fst",
                    "date.fst",
                    "new_heteronym.fst",
                    "LICENSE",
                    "README.md",
                )
                and Path(m.name).parent.name == "vits-melo-tts-zh_en"
            ):
                dest = target / "tts" / f
            else:
                continue
            if m.size > 250000000:
                raise ValueError("unexpected asset size")
            dest.parent.mkdir(exist_ok=True, parents=True)
            with dest.open("wb") as output:
                shutil.copyfileobj(t.extractfile(m), output)
