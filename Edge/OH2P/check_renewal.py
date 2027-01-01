"""Check interoperability with Go using two disposable issuers and no network."""

import os
import secrets
import subprocess
import tempfile
from pathlib import Path

from Edge.OH2P.renew import DISCOVERY, initialize, invitation, require


def main():
    with tempfile.TemporaryDirectory(prefix="openspeaker-cross-check-") as base:
        d = Path(base)
        password = secrets.token_urlsafe().encode()
        for owner, device, name in (
            ("owner", "device", "invite"),
            ("other-owner", "other-device", "other"),
        ):
            initialize(d / owner, d / device, password)
            with invitation(d / owner, password, "10.0.2.88") as approved:
                (d / name).write_bytes(DISCOVERY + approved.der)
            require(not approved.folder.exists())
        subprocess.run(
            [
                "go",
                "test",
                "-count=1",
                "-tags",
                "oh2p_trial oh2p_voice oh2p_renew",
                "-run",
                "TestRC7",
                "-v",
                "./audio",
            ],
            cwd=Path(__file__).resolve().parent,
            env={
                **os.environ,
                "GOPROXY": "off",
                "GOTOOLCHAIN": "local",
                "GOWORK": "off",
                "RC7_FIXTURE": str(d),
            },
            stdin=subprocess.DEVNULL,
            check=True,
            timeout=180,
        )
    require(not d.exists())
    print("PASS  RC7 host and speaker certificates, invitation validity and role isolation")


if __name__ == "__main__":
    main()
