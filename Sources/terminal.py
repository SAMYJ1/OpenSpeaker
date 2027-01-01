"""One replaceable terminal: OH2P through CoreAudio. The conversation does not know its device ID."""

import array
import ctypes as C
import math
from typing import ClassVar, Protocol

from session import BridgeError


class Terminal(Protocol):
    def open(self): ...
    def alive(self) -> bool: ...
    def read(self) -> bytes | None: ...
    def write(self, pcm: bytes): ...
    def pending(self) -> float: ...
    def flush(self): ...
    def close(self): ...


def beep_pcm():
    # A short, non-musical status cue.
    return array.array(
        "h",
        (
            int(5800 * math.sin(i * math.tau * 690 / 48000) * math.sin(i * math.pi / 3360) ** 2)
            for i in range(3360)
        ),
    ).tobytes()


class XiaoAIUSB:
    _blocked: ClassVar[dict[int, str]] = {
        1: "USB 麦克风已静音，已停止监听。解除后请手动重新开始。",
        2: "USB 两个声道持续全零，已停止监听。请确认禁麦灯已灭，再手动开始。",
        3: "USB 输入或静音状态异常，已停止监听。请检查连接。",
    }

    def __init__(self, libpath, gain):
        self.io = C.CDLL(str(libpath))
        self.opened = False
        self.io.mb_device.restype = C.c_char_p
        self.io.mb_read.argtypes = [C.c_void_p, C.c_int]
        self.io.mb_write.argtypes = [C.c_char_p, C.c_int]
        for fn in [self.io.mb_close, self.io.mb_flush, self.io.mb_gain, self.io.mb_discard_input]:
            fn.restype = None
        self.io.mb_gain.argtypes = [C.c_float]
        self.io.mb_gain(gain)
        self.buf = C.create_string_buffer(640)

    def device(self):
        return self.io.mb_device()

    def open(self):
        self.opened = False
        outcome = self.io.mb_open()
        if outcome:
            raise BridgeError(
                {
                    -1: "未找到小爱音箱 Pro 的 USB 输入与输出。",
                    -2: "请只连接一台匹配的音箱。",
                    -3: "无法打开 USB 麦克风，请检查隐私与安全性设置。",
                    -4: self._blocked[1],
                    -5: self._blocked[3],
                }.get(outcome, "USB 音频不可用。")
            )
        self.opened = True

    def check_input(self, poll=False):
        reason = self.io.mb_input_status() if poll else self.io.mb_block_reason()
        if reason or not self.opened:
            raise BridgeError(self._blocked.get(reason, self._blocked[3]))

    def can_send(self):
        # On the RTC thread of execution, read the latched flags only.
        return self.opened and self.io.mb_block_reason() == 0 and bool(self.io.mb_input_active())

    def discard_input(self):
        self.io.mb_discard_input()

    def alive(self):
        return bool(self.io.mb_ready())

    def read(self):
        n = self.io.mb_read(self.buf, 320)
        if n < 0:
            self.check_input()
            raise BridgeError("USB 收音发生异常，已停止。")
        return self.buf.raw if n == 320 else None

    def write(self, pcm):
        if self.io.mb_write(pcm, len(pcm) // 2) < 0:
            self.check_input()
            raise BridgeError("USB 播放失败，已停止。")

    def pending(self):
        return self.io.mb_pending() / 48000.0

    def flush(self):
        self.io.mb_flush()

    def close(self):
        self.opened = False
        self.io.mb_close()
