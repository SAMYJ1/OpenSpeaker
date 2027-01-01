"""Offline compact-worker acceptance using synthetic PCM. No device, mic or cloud."""

import argparse
import os
import subprocess
import tempfile
from pathlib import Path

from compile_net import require
from voice_check import sample
from wake_profile import profile
from wakeword import DEFAULT_NAME, END, NATIVE, WAKE


def run_worker(binary, profile_path, segments):
    payload = bytearray()
    for voice in segments:
        require(len(voice) % 640 == 0)
        payload.append(0)
        for i in range(0, len(voice), 640):
            payload.append(1)
            payload.extend(voice[i : i + 640])
    frames = subprocess.run(
        [binary, profile_path], input=payload, stdout=subprocess.PIPE, check=True, timeout=120
    ).stdout
    require(frames[:1] == b"A", "missing worker handshake")
    result = []
    index = 1
    for data in segments:
        count = len(data) // 640
        require(frames[index] == 0)
        index += 1
        result.append([v for v in frames[index : index + count] if v])
        index += count
    require(len(frames) == index, "partial worker output")
    return result


def validate(folder, model, make_sample=sample):
    worker = folder / "bin/spot-lite"
    primary = folder / "kws/profile.bin"
    require(primary.read_bytes() == profile(model, DEFAULT_NAME), "run check with default names")
    cached = {}

    def voice(word):
        if word not in cached:
            cached[word] = make_sample(word)
        return cached[word]

    default = voice("小白小白")
    short = voice("小白")
    other = voice("星河星河")
    original = voice("小爱同学")
    exit_audio = voice("结束对话")
    unrelated = voice("今天天气很好。")
    cases = [
        (default, [WAKE]),
        (voice("你好小白"), [WAKE]),
        (original, [NATIVE]),
        (exit_audio, [END]),
        (other, []),
        (short, []),
        (short + short, []),
        (unrelated + short, []),
        (unrelated + default, [WAKE]),
        (unrelated, []),
    ]
    flags = run_worker(worker, primary, [a for a, _ in cases])
    for i, (_, expected) in enumerate(cases):
        require(flags[i] == expected, f"fixture {i}: {flags[i]} vs {expected}")
    with tempfile.TemporaryDirectory() as t:
        temp = Path(t)
        alternate = temp / "alternate.bin"
        alternate.write_bytes(profile(model, "星河星河、你好月亮、海豚海豚、小蓝小蓝"))
        flags = run_worker(worker, alternate, [default, other, original, exit_audio])
        require(flags == [[], [WAKE], [NATIVE], [END]], "replacement profile did not take effect")
        # The compact worker never accepts missing controls or trailing bytes.
        good = alternate.read_bytes()
        for broken in (good[:16], good[:-1], good + b"X", b"unusable" + good[8:]):
            bad = temp / "broken.bin"
            bad.write_bytes(broken)
            r = subprocess.run(
                [worker, bad], input=b"", capture_output=True, timeout=4, check=False
            )
            require(r.returncode == 4 and not r.stdout, "damaged profile started")
    for blocked in [
        "小爱同学",
        "小爱",
        "小爱同",
        "结束对话",
        "结束对话小白",
        "甲乙、丙丁、戊己、庚辛、壬癸",
    ]:
        try:
            profile(model, blocked)
        except ValueError:
            continue
        raise AssertionError("unsafe alias accepted")
    print(
        "Offline acceptance passed: default, split fragments, new profile, original assistant, invalid files."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True, help="macOS compact bundle")
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    validate(args.bundle.resolve(), args.model.resolve())
