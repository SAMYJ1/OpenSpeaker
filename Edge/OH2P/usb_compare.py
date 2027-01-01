"""Bounded local acoustic check through the stock USB audio interface only.

The panel must request microphone permission and send an explicit start event
before opening the selected Xiaomi device. No audio files, cloud or sockets.
"""

import asyncio
import signal
import time

from Edge.OH2P.voice_session import local_response


class Stop(Exception):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class Trial:
    def __init__(self, mode, notify):
        if mode not in ("echo", "mute"):
            raise ValueError
        self.mode, self.notify = mode, notify
        self.responses = self.frames = self.written = self.last_output = 0
        self.follow = False
        self.before_prompt = 0

    def signal(self, key):
        if key != "reply":
            raise Stop(key if key in ("native", "end") else "fault")
        if self.responses and (not self.follow or self.responses >= 2):
            raise Stop("repeat")
        self.before_prompt = self.written
        self.responses += 1
        self.notify("answer", self.responses)

    def check(self, flag):
        if flag:
            raise Stop({1: "usb_mute", 2: "zero"}.get(flag, "fault"))
        if self.responses < 1 or self.written <= self.before_prompt:
            return
        tail = self.frames - self.last_output
        if self.mode == "echo":
            if self.responses == 1 and tail >= 600 and not self.follow:
                self.follow = True
                self.notify("follow", self.responses)
            elif self.responses == 2 and tail >= 70:
                raise Stop("pass")
        elif tail >= 150:
            raise Stop("missed")


class USBVoice:
    def __init__(self, device, trial):
        self.device, self.trial = device, trial
        self.start = self.current = time.monotonic()
        self.cancelled = False
        self.poll = self.start

    def pending(self):
        return self.device.pending()

    def check(self):
        now = time.monotonic()
        if self.cancelled:
            raise Stop("cancelled")
        if now - self.start >= 57:
            raise Stop("timeout")
        flag = self.device.io.mb_block_reason()
        if now >= self.poll:
            self.poll = now + 0.10
            flag = flag or self.device.io.mb_input_status()
            if not flag and not self.device.alive():
                raise Stop("removed")
        self.trial.check(flag)

    async def read(self):
        while True:
            self.check()
            pcm = self.device.read()
            if pcm is not None:
                self.trial.frames += 1
                self.current = time.monotonic()
                self.check()
                return pcm
            if time.monotonic() - self.current > 2:
                raise Stop("no_input")
            await asyncio.sleep(0.004)

    def write(self, pcm):
        self.check()
        if not self.device.can_send():
            raise Stop("fault")
        self.device.write(pcm)
        self.trial.written += 1
        self.trial.last_output = self.trial.frames


async def compare(assets, mode, notify, consent):
    from session import BridgeError
    from terminal import XiaoAIUSB

    probe = Trial(mode, notify)
    device = XiaoAIUSB(assets / "lib/libaudio.dylib", 0.27)
    if not device.device():
        raise Stop("removed")
    loop = asyncio.get_running_loop()
    result = "fault"
    with local_response(assets, probe.signal) as (reply, _):
        if not consent():
            raise Stop("cancelled")
        voice = USBVoice(device, probe)

        def cancel():
            voice.cancelled = True

        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            loop.add_signal_handler(sig, cancel)
        try:
            device.open()
            notify("listen", 0)
            async with asyncio.timeout(58):
                await reply(voice)
        except Stop as e:
            result = e.reason
        except TimeoutError:
            result = "timeout"
        except BridgeError:
            result = {1: "usb_mute", 2: "zero", 3: "fault"}.get(
                device.io.mb_block_reason(), "fault"
            )
        finally:
            device.close()
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                loop.remove_signal_handler(sig)
    if result == "pass" and probe.written * 1920 != sum(map(len, reply.phrases[:2])):
        result = "fault"
    return {
        "reason": result,
        "mode": mode,
        "responses": probe.responses,
        "input_frames": probe.frames,
        "output_frames": probe.written,
        "follow": probe.follow,
        "closed": True,
        "seconds": round(time.monotonic() - voice.start, 3),
    }
