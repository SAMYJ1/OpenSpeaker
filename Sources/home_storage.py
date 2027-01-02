"""Storage for the automatically configured household connection."""

import contextlib
import ctypes as C
import hashlib
import json
import os
import stat
import tempfile
import time
from pathlib import Path

from session import BridgeError

PUBLIC = ("host.pem", "ca.pem", "device.der")
LOCATION = Path.home() / "Library" / "Application Support" / "OpenSpeaker" / "Home"


def checked(p):
    st = p.lstat()
    if not (
        stat.S_ISREG(st.st_mode)
        and st.st_nlink == 1
        and st.st_uid == os.getuid()
        and not st.st_mode & 0o077
        and 0 < st.st_size <= 4096
    ):
        raise BridgeError("本机音箱配置文件无法核实。")
    return p.read_bytes()


def write(p, data):
    with p.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


class Keychain:
    def __init__(self, assets):
        self.lib = C.CDLL(str(assets / "lib/libHomeIdentity.dylib"))
        for name in ("os_home_add", "os_home_copy"):
            f = getattr(self.lib, name)
            f.argtypes = [C.c_char_p, C.c_void_p, C.c_int]
            f.restype = C.c_int

    def __getitem__(self, name):
        buf = C.create_string_buffer(4096)
        try:
            n = self.lib.os_home_copy(name.encode("ascii"), buf, len(buf))
            if not 100 <= n <= 4096:
                raise BridgeError("请确认 Mac 已登录且本机钥匙串可用。")
            return buf.raw[:n]
        finally:
            C.memset(buf, 0, len(buf))

    def __setitem__(self, name, data):
        if self.lib.os_home_add(name.encode("ascii"), data, len(data)) != 0:
            raise BridgeError("无法保存本机的音箱连接，请检查登录钥匙串。")


def activate(host, storage, keychain):
    """Only invoked by setup. Never replace an existing household."""
    if storage.exists() or storage.is_symlink():
        raise FileExistsError(storage.name)
    storage.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=storage.parent, prefix=".home-") as folder:
        stage = Path(folder)
        for name in PUBLIC:
            write(stage / name, checked(host / name))
        ref = hashlib.sha256(checked(stage / "host.pem")).hexdigest()
        key = checked(host / "host.key")
        keychain[ref] = key
        if keychain[ref] != key:
            raise BridgeError("机主配置核对失败。")
        if storage.exists() or storage.is_symlink():
            raise FileExistsError(storage.name)
        stage.rename(storage)


@contextlib.contextmanager
def active_host(assets, storage=LOCATION, keychain=None):
    if not storage.is_dir() or storage.is_symlink():
        raise BridgeError("没有家庭音箱的安装记录。请先完成一次性安装。")
    st = storage.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise BridgeError("家庭音箱目录权限需要重新核对。")
    if keychain is None:
        keychain = Keychain(assets)
    with tempfile.TemporaryDirectory(prefix="openspeaker-home-link-") as folder:
        stage = Path(folder)
        for name in PUBLIC:
            write(stage / name, checked(storage / name))
        key = hashlib.sha256(checked(stage / "host.pem")).hexdigest()
        write(stage / "host.key", keychain[key])
        yield stage


class InstallationCounts:
    """Optional first-install observation. Never retain speech, text or device identifiers."""

    numeric = (
        "epoch",
        "mode",
        "why",
        "mic",
        "mark",
        "led",
        "mutes",
        "releases",
        "native",
        "captured",
        "up",
        "down",
        "overlap",
        "last",
        "detail",
    )

    def __init__(self, folder, token):
        self.path = None
        if len(token) != 24 or any(c not in "0123456789abcdef" for c in token):
            return
        p = folder / ("openspeaker-meters-" + token + ".jsonl")
        try:
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                self.signature = os.fstat(fd).st_ino
            finally:
                os.close(fd)
        except OSError:
            return
        self.path = p
        self.deadline = time.monotonic() + 1800

    def record(self, key, value):
        if self.path is None:
            return
        if time.monotonic() >= self.deadline:
            self.path = None
            return
        if key not in (
            "board",
            "user",
            "assistant",
            "start",
            "stop",
            "connected",
            "desktopCommand",
            "desktopReply",
            "speaking",
            "warmReady",
            "warmHit",
            "warmJoining",
            "voiceEnd",
            "recall",
        ):
            return
        row = {"kind": key, "at": round(time.time(), 3)}
        if key == "board" and isinstance(value, dict):
            row.update({k: value[k] for k in self.numeric if type(value.get(k)) is int})
        if key == "stop" and isinstance(value, dict):
            for name in ("frames", "late", "maxGapMs", "padded"):
                if type(value.get(name)) is int:
                    row[name] = value[name]
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                st = os.fstat(fd)
                if st.st_ino != self.signature or st.st_nlink != 1 or not stat.S_ISREG(st.st_mode):
                    self.path = None
                    return
                os.write(fd, (json.dumps(row, separators=(",", ":")) + "\n").encode("ascii"))
            finally:
                os.close(fd)
        except OSError:
            self.path = None
