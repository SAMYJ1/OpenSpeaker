"""RC6-only validation. No device access, updater or persistent identity."""

from dataclasses import dataclass
from pathlib import Path

from Edge.Compact.check_lab import SERVICE, read_verified
from Edge.Compact.measure import require, sha, system_info
from Edge.Compact.plain_xz import inspect_plain
from Edge.OH2P import session_volume as vol
from Edge.OH2P import usb_layer as usb

ROOT = "opt/openspeaker/"
PROGRAM = ROOT + "bin/audio-trial"
RUNTIME = {
    ROOT + "bin/pcm": ("755", 512 << 10),
    ROOT + "bin/spot-lite": ("755", 5 << 20),
    ROOT + "route.conf": ("644", 4096),
    ROOT + "kws/profile.bin": ("644", 2 << 20),
}
ROUTE_SHA = "b24e2dd1a402b49c6b285b23b983b56a48fac3d16b11078e7126b6a7e4b1d743"


@dataclass(frozen=True)
class VoiceInputs(vol.VolumeInputs):
    runtime: tuple = ()


def voice_service():
    original = Path(__file__).with_name("trial_service").read_bytes()
    s = usb.service_script(original)
    require(s.count(b"--status-once") == 1)
    return s.replace(b"--status-once", b"--voice-check-once").replace(
        b"# Optional, bounded status observation for a separately paired lab image.\n# Never launch the wake worker, open PCM or change factory services.",
        b"# RC6 restricted pilot. No PCM until separate local proof and manual consent.",
    )


def check_layer(stock, base, pins, inputs):
    return _check_layer(stock, base, pins, inputs, voice_service())


def _check_layer(stock, base, pins, inputs, script):
    require(set(pins) == set(RUNTIME) and pins[ROOT + "route.conf"] == ROUTE_SHA)
    require(isinstance(inputs, VoiceInputs) and inputs.usb_helper_sha256)
    require(len(stock) == 2117 and len(base) == 2132)
    rest = dict(base)
    for path, (mode, limit) in RUNTIME.items():
        entry = rest.pop(path, ())
        require(entry[:5] == ("R", vol.STAMP, mode, 0, 0) and len(entry) == 8)
        require(0 < entry[5] <= limit and entry[6] == pins[path] and entry[7] == 0)
    require(rest.pop(ROOT + "kws", None) == ("D", vol.STAMP, "755", 0, 0))
    require(rest.get(PROGRAM, ())[6:7] == (inputs.program_sha256,))
    prefix = ("R", vol.STAMP, "755", 0, 0)
    require(rest.get(SERVICE) == prefix + (len(script), sha(script), 0))
    # Check the exact version-specific service above. Then re-use the strict RC5 layout
    # validator on the common subset including every single factory path.
    orig = Path(__file__).with_name("trial_service").read_bytes()
    old = usb.service_script(orig)
    rest[SERVICE] = prefix + (len(old), sha(old), 0)
    result = usb.checked_layout(stock, rest, vol.STAMP, orig, inputs.usb_helper_sha256)
    require(result["changed_paths"] == [usb.SCRIPT] and result["trial_folder_empty"])
    return dict(result, type="supervised_voice", added=result["added"] + len(RUNTIME) + 1)


def checked_voice(inputs, folder):
    return _checked_voice(inputs, folder, check_layer)


def _checked_voice(inputs, folder, validate):
    a = read_verified(inputs.factory, inputs.factory_sha256, original=True)
    b = read_verified(inputs.master, inputs.master_sha256)
    count, stamp, used = system_info(inputs.master)
    require(
        count == 2132
        and stamp == vol.STAMP
        and len(b) == (used + 4095) // 4096 * 4096
        and not any(b[used:])
    )
    require(system_info(inputs.factory)[:2] == (2117, vol.STAMP))
    inspect_plain(b)
    src = folder / "stock.sqfs"
    src.write_bytes(a)
    stock = vol.tree(inputs.unpacker, src, folder / "factory.pf")
    master = folder / "master.sqfs"
    master.write_bytes(b)
    base = vol.tree(inputs.unpacker, master, folder / "base.pf")
    validate(stock, base, dict(inputs.runtime), inputs)
    return base


def stage_voice(inputs, device, window, target):
    require(isinstance(inputs, VoiceInputs))
    return vol._stage(inputs, device, window, target, checked_voice, "private-voice.squashfs")
