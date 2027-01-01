"""Create a new, isolated host and terminal identity. Only the two leaves are kept."""

import argparse
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def issue(folder, *, status_seconds=None):
    """Keep the standard voice pairing independent from brief status sessions."""
    now = datetime.now(UTC).replace(microsecond=0)
    if status_seconds is None:
        start, end = now - timedelta(minutes=3), now + timedelta(days=90)
    else:
        if type(status_seconds) is not int or not 120 <= status_seconds <= 900:
            raise ValueError("Status credentials require 120 through 900 seconds")
        start, end = now, now + timedelta(seconds=status_seconds)
    return _issue(folder, start, end, status_seconds)


def issue_home(folder):
    """One private installation, independent of the LAN address or session."""
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=3)
    return _issue(folder, start, start + timedelta(days=3650), None)


def _issue(folder, start, end, status_seconds):
    root = Path(folder)
    root.mkdir(mode=0o700, parents=False, exist_ok=False)

    def new_key():
        return ec.generate_private_key(ec.SECP256R1())

    def name(label):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)])

    issuer = name("OpenSpeaker local pairing")
    key = new_key()

    def chain(s, k):
        return (
            x509.CertificateBuilder()
            .subject_name(s)
            .issuer_name(issuer)
            .public_key(k.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(start)
            .not_valid_after(end)
        )

    ca = (
        chain(issuer, key)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, None, None), True
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM

    def write(path, data):
        with path.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(data)

    for part in ("host", "device"):
        (root / part).mkdir(mode=0o700)
    for part, peer, eku in [
        ("host", "device", ExtendedKeyUsageOID.SERVER_AUTH),
        ("device", "host", ExtendedKeyUsageOID.CLIENT_AUTH),
    ]:
        private = new_key()
        identity = part + ".openspeaker.local"
        cert = (
            chain(name(identity), private)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(identity)]), False)
            .add_extension(x509.ExtendedKeyUsage([eku]), False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False
            )
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(private.public_key()), False)
            .sign(key, hashes.SHA256())
        )
        write(root / part / "ca.pem", ca.public_bytes(pem))
        write(
            root / part / (part + ".key"),
            private.private_bytes(
                pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            ),
        )
        write(root / part / (part + ".pem"), cert.public_bytes(pem))
        write(root / peer / (part + ".der"), cert.public_bytes(serialization.Encoding.DER))
    if status_seconds is not None:
        return int(start.timestamp()), int(end.timestamp())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("new_directory", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    issue(args.new_directory)
    print("已创建本地配对材料，有效期 90 天。两端各自只需要自己的子目录。")
