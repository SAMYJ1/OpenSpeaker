"""Local RC7 operator. The renewal path never opens or builds an image."""

import asyncio
import getpass
import ipaddress
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
import warnings
from contextlib import contextmanager
from pathlib import Path

from Edge.OH2P.renew import initialize, invitation, require
from Edge.OH2P.renew_host import destination
from Edge.OH2P.voice_host import Fault


def interfaces(text):
    rows = []
    for block in re.split(r"(?m)(?=^[^\s])", text):
        head = re.match(r"(en\d+): flags=[0-9a-fA-F]+<([^>]+)>", block)
        if not head or not {"UP", "RUNNING", "BROADCAST"} <= set(head.group(2).split(",")):
            continue
        if not re.search(r"(?m)^\s*status: active\s*$", block):
            continue
        for addr, mask, bcast in re.findall(
            r"\binet ([\d.]+) netmask (0x[0-9a-fA-F]{8}) broadcast ([\d.]+)", block
        ):
            try:
                mask = str(ipaddress.IPv4Address(int(mask, 16)))
                if destination(addr, mask) != bcast:
                    continue
                row = (head.group(1), addr, mask)
                if row not in rows:
                    rows.append(row)
            except (ValueError, Fault, RuntimeError):
                continue
    return rows


def choose(rows, index, ip):
    require(index in {str(n) for n in range(1, len(rows) + 1)})
    _, host, mask = rows[int(index) - 1]
    try:
        destination(host, mask, ip or None)
    except (Fault, RuntimeError) as e:
        raise ValueError("请填写同一家庭网络中的音箱地址") from e
    return host, mask, ip or None


def local_password(message):
    # Refuse fallback to an echoed line, stdin pipe or process argument.
    require(sys.stdin.isatty() and sys.stderr.isatty())
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(message).encode("utf8")


@contextmanager
def first_enrolment(inputs, owner):
    """Explicit local hand-off only, never install or send the private volume."""
    from Edge.OH2P.renew_volume import stage_enrolled

    owner = Path(owner)
    require(not owner.exists() and not owner.is_symlink() and owner.suffix == ".osowner")
    require(sys.stdin.isatty() and sys.stderr.isatty())
    print("首次登记只生成本机的加密机主文件和临时音箱卷。确认私有目录和设备后再继续。")
    require(input("输入 RC7 确认只为本次试验登记，直接回车退出  ").strip() == "RC7")
    pw = local_password("请设置至少 16 个字符的独立长口令，输入不回显  ")
    require(pw == local_password("请再次输入同一口令  "))
    with tempfile.TemporaryDirectory(prefix="openspeaker-enrol-") as session:
        d = Path(session)
        initialize(owner, d / "device", pw)
        volume = stage_enrolled(inputs, d / "device", owner, pw)
        del pw
        yield volume


async def supervise(approval, panel, reply, convert, mask, speaker, record=None):
    from Edge.OH2P.voice_console import operate

    return await operate(
        panel,
        None,
        approval.window,
        None,
        reply,
        convert,
        record,
        approval=approval,
        network=(mask, speaker),
    )


def local_interfaces():
    info = subprocess.run(
        ["/sbin/ifconfig", "-a"],
        text=True,
        capture_output=True,
        check=True,
        timeout=5,
        stdin=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin:/sbin", "LC_ALL": "C"},
    )
    return interfaces(info.stdout)


async def reconnect(owner, panel, assets, record=None):
    """User initiated. No speaker discovery scan and no global microphone permission."""
    from Edge.OH2P.voice_session import local_response

    owner = Path(owner)
    if not owner.exists():
        print("此 Mac 尚未登记 RC7 机主文件。未打开网络或麦克风。请先完成受控的首次安装。")
        return False
    require(owner.suffix == ".osowner" and stat.S_ISREG(owner.lstat().st_mode))
    require(sys.stdin.isatty() and sys.stderr.isatty())
    rows = local_interfaces()
    if not rows:
        print("未找到启用中的家庭网络，请检查 Wi-Fi 或以太网。")
        return False
    print("请确认当前是受信任的家庭网络，音箱已启动 1.62.2 RC7。")
    for i, (name, addr, _) in enumerate(rows, 1):
        print(f"  {i}   {name}    {addr}")
    index = input("选择和音箱在同一网络的编号，直接回车取消  ").strip()
    if not index:
        return False
    ip = input("音箱 IPv4 地址，可留空在所选网络广播本次公开邀请  ").strip()
    host, mask, speaker = choose(rows, index, ip)
    print("单次邀请 15 分钟内有效，须预留 110 秒接入。连接最多 5 分钟。")
    print("仅在面板手动开始后才测音频。按 Control+C 可退出。请勿把口令发给其他人。")
    if input("输入 YES 发起本次配对  ").strip() != "YES":
        return False
    with local_response(assets) as (reply, convert):
        pw = local_password("请输入本机 RC7 机主口令，输入不回显  ")
        require(rows[int(index) - 1] in local_interfaces())
        with invitation(owner, pw, host) as a:
            del pw
            loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            for sig in (signal.SIGTERM, signal.SIGHUP):
                loop.add_signal_handler(sig, task.cancel)
            try:
                print(
                    "请按面板提示操作。新连接截止时间 "
                    + time.strftime("%H:%M:%S", time.localtime(a.window.end - 110)),
                    flush=True,
                )
                return await supervise(a, panel, reply, convert, mask, speaker, record)
            finally:
                for sig in (signal.SIGTERM, signal.SIGHUP):
                    loop.remove_signal_handler(sig)
