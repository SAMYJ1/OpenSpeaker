"""Opt-in, offline OH2P 1.62.2 update policy for the owner's Home image only.

No live edits. The installed stock slot and vendor image verification code
are outside the scope of this module. Refuse to install through the running
custom image, leaving updates to a separate owner-managed maintenance boot.
"""

from hashlib import sha256

from Edge.Compact.measure import require

FACTORY = {
    "bin/ota": "7d4faa9b395b060efa85d569421ffaa62149539bb5f442b135891eb941117ba4",
    "etc/crontabs/root": "67cee60150ff03daefa15ab5f5aacd08abdb82351cf9757a7a698120993e1001",
    "bin/flash.sh": "1b084357ba349b38ac243479d7b2aecd473efd3d46ca0685eeb691f45390d55f",
    "sbin/sysupgrade": "2a9a1fe32797aabbcc61ecf8ac84d0a8c7cc8b42512bf0ea413270ec91585fae",
}
DENY = b"echo 'OpenSpeaker Home: firmware updates require a maintenance boot.' >&2\nexit 1\n"


def change(name, raw):
    require(name in FACTORY and b"\0" not in raw)
    if name == "etc/crontabs/root":
        lines = raw.splitlines(keepends=True)
        keep = [
            line for line in lines if line.rstrip() == b"* 3 * * * /bin/ota slient  # check ota"
        ]
        require(len(keep) == 1)
        rest = b"".join(line for line in lines if line != keep[0])
        require(b"/bin/ota" not in rest and b"flash.sh" not in rest and b"sysupgrade" not in rest)
        return rest
    shell = b"#!/bin/sh\n"
    require(raw.startswith(shell))
    policy = DENY
    if name == "bin/ota":
        policy = b'case "$1" in\n check|success) ;;\n *)\n' + DENY + b" ;;\nesac\n"
    return shell + policy + raw[len(shell) :]


def transform(name, raw):
    require(FACTORY.get(name) == sha256(raw).hexdigest(), "Requires the verified 1.62.2 original")
    return change(name, raw)
