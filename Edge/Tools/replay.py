"""Offline wake / echo / privacy checks across a real loopback mTLS connection."""

import argparse
import asyncio
import ctypes as C
import os
import shutil
import ssl
import subprocess
import tempfile
import time
from pathlib import Path

from pair import issue
from paired import ALPN, HEADER, Receiver
from voice_check import sample
from wakeword import DEFAULT_NAME, END, NATIVE, WAKE, Detector, keywords


async def main(compact=None):
    build = Path(os.environ.get("OPEN_SPEAKER_BUILD", "build")).resolve()
    directory = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        keys = root / "pair"
        issue(keys)
        other = root / "second"
        issue(other)
        offline = sample("今天天气很好。")
        trigger = sample("小白小白")
        stock = sample("小爱同学")
        assets = build / "assets"
        if compact is not None:
            bundle = compact.resolve(strict=True)
            if not (bundle / "bin" / "spot-lite").is_file():
                raise ValueError("Build the macOS compact bundle for this test")
        else:
            bundle = root / "test-terminal"
            (bundle / "bin").mkdir(parents=True)
            shutil.copytree(assets / "kws", bundle / "kws")
            (bundle / "kws/keywords.txt").write_text(keywords(assets / "kws", DEFAULT_NAME))
            await asyncio.to_thread(
                subprocess.run,
                [
                    "clang",
                    "-O2",
                    str(directory / "Wake/spot.c"),
                    "-L" + str(assets / "lib"),
                    "-lSpeakerHub",
                    "-Wl,-rpath," + str(assets / "lib"),
                    "-o",
                    str(bundle / "bin/spot"),
                ],
                check=True,
            )
            await asyncio.to_thread(
                subprocess.run,
                [
                    "go",
                    "build",
                    "-trimpath",
                    "-buildvcs=false",
                    "-o",
                    str(bundle / "bin/edge"),
                    ".",
                ],
                cwd=directory / "Transport",
                check=True,
                env=dict(os.environ, CGO_ENABLED="0"),
            )
        det = Detector(
            C.CDLL(str(assets / "lib/libSpeakerHub.dylib")), assets / "kws", DEFAULT_NAME
        )
        series = offline + trigger
        found = [
            i // 640 for i in range(0, len(series), 640) if det.push(series[i : i + 640]) & WAKE
        ]
        if compact is not None:
            # Check that the two independent workers locate the trigger in
            # the same 160 ms chunk for this known synthetic phrase.
            frames_in = b"".join(b"\x01" + series[i : i + 640] for i in range(0, len(series), 640))
            completed = await asyncio.to_thread(
                subprocess.run,
                [bundle / "bin/spot-lite", bundle / "kws/profile.bin"],
                input=frames_in,
                stdout=subprocess.PIPE,
                check=True,
            )
            check = completed.stdout
            assert check[0] == 65 and len(check) == len(series) // 640 + 1
            hits = [i for i, flag in enumerate(check[1:]) if flag & WAKE]
            assert hits == found, (hits, found)
        det.reset()
        assert len(found) == 1
        onset = found[0] + 1 - len(offline) // 640
        print("expected first postwake packet", onset)
        secure = []
        recv = []
        connections = []
        replies = []

        async def use(io):
            tls = io.writer.get_extra_info("ssl_object")
            secure.append((tls.version(), tls.selected_alpn_protocol()))
            det.reset()
            while True:
                x = await io.read()
                if compact is not None and det.in_call(x) & (NATIVE | END):
                    io.flush()
                    return
                recv.append((len(secure), x))
                if io.received == 2:
                    io.write(bytes([42]) * 1920)

        server = Receiver(keys / "host", use, connections.append)
        host, port = await server.listen()
        proc = None

        async def frames(state, pcm):
            start = time.monotonic()
            for i in range(0, len(pcm), 640):
                proc.stdin.write(bytes([state]) + pcm[i : i + 640])
                await proc.stdin.drain()
                await asyncio.sleep(max(0, start + (i + 640) / 32000 - time.monotonic()))

        async def receive():
            while True:
                h = await proc.stdout.readexactly(7)
                kind, no, n = HEADER.unpack(h)
                body = await proc.stdout.readexactly(n)
                replies.append((kind, no, n, body == bytes([42]) * 1920))

        try:
            proc = await asyncio.create_subprocess_exec(
                str(bundle / "bin/edge"),
                "-keys",
                str(keys / "device"),
                "-peer",
                host + ":" + str(port),
                "-bundle",
                str(bundle),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            receiver = asyncio.create_task(receive())
            await frames(0, trigger)
            await frames(13, trigger)
            await frames(15, offline)
            print("no prewake connections", len(secure))
            assert not secure
            await frames(15, trigger)
            await frames(15, bytes(640 * 10))
            print("postwake", secure, len(recv), replies)
            assert len(secure) == 1 and 40 <= len(recv) <= 70 and any(v[3] for v in replies)
            expected = trigger[onset * 640 :] + bytes(640 * 10)
            actual = b"".join(pcm for _, pcm in recv)
            assert expected[: len(actual)] == actual and len(actual) >= len(expected) - 640 * 2, (
                len(expected),
                len(actual),
            )
            print("post-wake PCM byte-for-byte verified", len(actual))
            await frames(13, bytes([91]) * 640 * 15)
            end = len(recv)
            await frames(0, bytes([91]) * 640 * 20)
            assert len(recv) == end and all(p != bytes([91]) * 640 for i, p in recv)
            print("mute disconnection", connections)
            await frames(15, bytes(640 * 25))
            await frames(15, trigger)
            assert len(secure) == 2
            await frames(15, stock)
            await frames(15, bytes(640 * 10))
            assert server.owner is None
            print("stock wake released", connections, replies)
            ctx = ssl.create_default_context(cafile=str(keys / "host/ca.pem"))
            ctx.set_alpn_protocols([ALPN])
            ctx.load_cert_chain(other / "device/device.pem", other / "device/device.key")
            try:
                r, w = await asyncio.open_connection(
                    host, port, ssl=ctx, server_hostname="host.openspeaker.local"
                )
                assert await asyncio.wait_for(r.read(1), 2) == b""
                w.close()
            except (ssl.SSLError, ConnectionError, OSError):
                pass
            assert len(secure) == 2
            print("unpaired rejected", True)
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), 4)
            assert not proc.returncode, proc.returncode
        finally:
            if proc and proc.returncode is None:
                proc.terminate()
                await proc.wait()
            if proc:
                receiver.cancel()
                await asyncio.gather(receiver, return_exceptions=True)
            await server.close()
            det.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--compact", type=Path, help="use a local macOS bundle with the default profile"
    )
    asyncio.run(main(parser.parse_args().compact))
