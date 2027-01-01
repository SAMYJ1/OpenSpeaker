"""Installation-time, per-speaker LAN credentials. No password or user gesture."""

import hashlib
import os
import stat
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.x509.oid import ExtendedKeyUsageOID as Usage

from Edge.Compact.measure import require
from Edge.Tools.pair import issue_home

POLICY = b'{"version":8,"mode":"home"}\n'
FILES = frozenset({"device.pem", "device.key", "ca.pem", "host.der", "permit.json"})
ALPN = "openspeaker-oh2p/8"
PORT = 48537
DISCOVERY = 48538


def install_identity(root):
    root = Path(root)
    issue_home(root)
    with (root / "device/permit.json").open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(POLICY)
    verify_identity(root)


def beacon(folder):
    cert = x509.load_pem_x509_certificate((Path(folder) / "host.pem").read_bytes())
    return b"OSH8" + hashlib.sha256(cert.public_bytes(ser.Encoding.DER)).digest()[:16]


def verify_identity(root):
    for side, other, usage in [
        ("device", "host", Usage.CLIENT_AUTH),
        ("host", "device", Usage.SERVER_AUTH),
    ]:
        path = root / side
        require(
            path.is_dir()
            and not path.is_symlink()
            and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077
        )
        allowed = FILES if side == "device" else {"host.pem", "host.key", "ca.pem", "device.der"}
        require({p.name for p in path.iterdir()} == allowed)
        for p in path.iterdir():
            st = p.lstat()
            require(
                stat.S_ISREG(st.st_mode)
                and st.st_uid == os.getuid()
                and st.st_nlink == 1
                and 0 < st.st_size <= 4096
                and not st.st_mode & 0o077
            )
        ca = x509.load_pem_x509_certificate((path / "ca.pem").read_bytes())
        leaf = x509.load_pem_x509_certificate((path / f"{side}.pem").read_bytes())
        key = ser.load_pem_private_key((path / f"{side}.key").read_bytes(), None)
        require(key.public_key() == leaf.public_key() and key.public_key() != ca.public_key())
        require((root / other / f"{side}.der").read_bytes() == leaf.public_bytes(ser.Encoding.DER))
        require((root / other / "ca.pem").read_bytes() == (path / "ca.pem").read_bytes())
        ca.verify_directly_issued_by(ca)
        leaf.verify_directly_issued_by(ca)
        require(
            list(leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [usage]
        )
        require(
            list(leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value)
            == [x509.DNSName(f"{side}.openspeaker.local")]
        )
        require(
            leaf.not_valid_after_utc == ca.not_valid_after_utc
            and leaf.not_valid_before_utc == ca.not_valid_before_utc
        )
    require((root / "device/permit.json").read_bytes() == POLICY)
