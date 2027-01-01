"""Supervised local RC6 session. The caller owns the verified image inputs.

This module provides no device updater. The optional staging callback receives
a local temporary volume. The paired operator still has to arm each audio phase.
"""

import contextlib
import ctypes as C
from functools import partial

from Edge.OH2P.pair_trial import endpoint, temporary_material
from Edge.OH2P.voice_console import operate
from Edge.OH2P.voice_reply import TrialReply
from Edge.OH2P.voice_volume import stage_voice


@contextlib.contextmanager
def local_response(assets, notify=None):
    """Prepare the two finite test phrases without a model account or remote provider."""
    if not (assets / "lib/libSpeakerHub.dylib").is_file():
        raise ValueError("未找到本机的离线语音资源")
    import numpy as np
    from echo import Duplex
    from local_voice import Melo
    from wakeword import DEFAULT_NAME, Detector

    from Edge.OH2P.voice_alias import token_list

    class PilotEcho(Duplex):
        def reset(self):
            super().reset()
            # Extend the local outgoing reference only. Retain no more
            # microphone history and leave the USB application's AEC alone.
            self.played = np.zeros(len(self.raw) + 32_000, dtype=np.float32)

    lib = C.CDLL(str(assets / "lib/libSpeakerHub.dylib"))
    speaker = Melo(lib, assets / "tts")
    try:
        speaker.open()
        prompts = []
        for words in [
            "小白已经听到了。请继续说话，试试现在能不能打断我。",
            "收到第二句话了。我会继续等你说话。",
        ]:
            x = speaker.generate(words)
            prompts.append(x + bytes(-len(x) % 1920))
    finally:
        speaker.close()
    convert = partial(token_list, assets / "kws")
    if convert(DEFAULT_NAME):
        raise ValueError("默认发音配置不符")
    detector = Detector(lib, assets / "kws", DEFAULT_NAME)
    try:
        priority = Detector(lib, assets / "kws", DEFAULT_NAME)
        try:
            yield (
                TrialReply(
                    detector,
                    prompts,
                    notify or (lambda _event: None),
                    PilotEcho,
                    priority_detector=priority,
                ),
                convert,
            )
        finally:
            priority.close()
    finally:
        detector.close()


async def serve(inputs, host, panel, assets, staged, record=None, *, port=48527):
    """Create one disposable pair. Starts with no active microphone or playback."""
    target = endpoint(host, port)
    with (
        local_response(assets) as (reply, convert),
        temporary_material(host, port) as (root, window),
    ):
        image = stage_voice(inputs, root / "device", window, target)
        staged(image, window)
        return await operate(panel, root, window, target, reply, convert, record)
