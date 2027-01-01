"""Per-speaker RC7 ownership and renewable approval, independent of any updater.

Only the encrypted owner file survives on the Mac. The device never receives
the issuer's private key. The ephemeral host certificate is also its invitation.
"""

import base64
import contextlib
import datetime as dt
import ipaddress
import json
import os
import secrets
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.x509.oid import ExtendedKeyUsageOID as EKU
from cryptography.x509.oid import NameOID

from Edge.OH2P.pair_trial import Window, endpoint

PROTOCOL = "openspeaker-oh2p/7"
HOST = "host.openspeaker.local"
DEVICE = "device.openspeaker.local"
MAGIC = b"OS7-OWNER-1\n"
DISCOVERY = b"OS7\x01"
PORT = 48527
INVITE_PORT = 48528
SECONDS = 900
ANCHOR_DAYS = 3650
DEVICE_FILES = frozenset(("device.pem", "ca.pem", "device.key", "permit.json"))


def require(ok):
    if not ok:
        raise ValueError("RC7 identity or time window rejected")


def _key():
    return ec.generate_private_key(ec.SECP256R1())


def _name(s):
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, s)])


def _now():
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _builder(label, key, issuer, start, until):
    return (
        x509.CertificateBuilder()
        .subject_name(_name(label))
        .issuer_name(issuer)
        .serial_number(x509.random_serial_number())
        .public_key(key.public_key())
        .not_valid_before(start)
        .not_valid_after(until)
    )


def _leaf(ca, issuer, key, start, end, ip=None):
    role = DEVICE if ip is None else HOST
    usage = EKU.CLIENT_AUTH if ip is None else EKU.SERVER_AUTH
    names = [x509.DNSName(role)]
    if ip is not None:
        names.append(x509.IPAddress(ip))
    return (
        _builder(role, key, ca.subject, start, end)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(x509.SubjectAlternativeName(names), False)
        .add_extension(x509.ExtendedKeyUsage([usage]), False)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, None, None),
            True,
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer.public_key()),
            False,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .sign(issuer, hashes.SHA256())
    )


def _private(k):
    return k.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())


def _save(path, data):
    with path.open("xb") as f:
        os.fchmod(f.fileno(), 0o600)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _box(password, salt):
    require(isinstance(password, bytes) and 0 < len(password) <= 1024)
    kdf = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(password)))


def fingerprint(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


@dataclass(frozen=True, repr=False)
class Owner:
    ca: object
    issuer: object
    device: object


def unlock(path, password):
    meta = Path(path).lstat()
    require(
        stat.S_ISREG(meta.st_mode)
        and meta.st_uid == os.getuid()
        and not meta.st_mode & 0o077
        and meta.st_nlink == 1
        and 1000 < meta.st_size <= 16384
    )
    raw = Path(path).read_bytes()
    require(raw.startswith(MAGIC))
    blob = raw[len(MAGIC) :]
    try:
        data = json.loads(_box(password, blob[:16]).decrypt(blob[16:]))
        require(set(data) == {"ca", "signer", "device"})
        ca = x509.load_pem_x509_certificate(data["ca"].encode())
        dev = x509.load_pem_x509_certificate(data["device"].encode())
        issuer = ser.load_pem_private_key(data["signer"].encode(), None)
        ca.verify_directly_issued_by(ca)
        dev.verify_directly_issued_by(ca)
        require(issuer.public_key() == ca.public_key() and dev.subject == _name(DEVICE))
        require(
            list(dev.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
            == [EKU.CLIENT_AUTH]
        )
        require(
            ca.not_valid_after_utc == dev.not_valid_after_utc
            and ca.not_valid_before_utc == dev.not_valid_before_utc
        )
        require(ca.not_valid_before_utc <= _now() < ca.not_valid_after_utc)
        return Owner(ca, issuer, dev)
    except (InvalidToken, ValueError, KeyError, TypeError) as exc:
        raise ValueError("RC7 owner file unavailable") from exc


def initialize(owner, device, password):
    """Provision once into an operator-owned private directory. Never overwrite."""
    owner, device = Path(owner), Path(device)
    require(isinstance(password, bytes) and len(password.decode("utf8")) >= 16)
    require(
        not owner.exists()
        and not owner.is_symlink()
        and not device.exists()
        and not device.is_symlink()
    )
    for directory in (owner.parent, device.parent):
        s = directory.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid == os.getuid() and not s.st_mode & 0o077)
    issuer = _key()
    start = _now() - dt.timedelta(minutes=3)
    expiry = start + dt.timedelta(days=ANCHOR_DAYS)
    label = "OpenSpeaker RC7 local issuer"
    ca = (
        _builder(label, issuer, _name(label), start, expiry)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), True)
        .add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, None, None),
            True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(issuer.public_key()), False)
        .sign(issuer, hashes.SHA256())
    )
    key = _key()
    leaf = _leaf(ca, issuer, key, start, expiry)
    ca_data = ca.public_bytes(ser.Encoding.PEM)
    cert = leaf.public_bytes(ser.Encoding.PEM)
    private = json.dumps(
        {
            "ca": ca_data.decode(),
            "device": cert.decode(),
            "signer": _private(issuer).decode(),
        }
    ).encode()
    salt = secrets.token_bytes(16)
    sealed = MAGIC + salt + _box(password, salt).encrypt(private)
    device.mkdir(mode=0o700)
    _save(device / "ca.pem", ca_data)
    _save(device / "device.pem", cert)
    _save(device / "device.key", _private(key))
    _save(
        device / "permit.json",
        json.dumps(
            {
                "version": 7,
                "issuer": fingerprint(ca),
                "speaker": fingerprint(leaf),
                "policy": "manual-muted",
            },
            separators=(",", ":"),
        ).encode("ascii"),
    )
    _save(owner, sealed)
    verify_device(device, unlock(owner, password))


def verify_device(folder, owner):
    st = folder.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    require({p.name for p in folder.iterdir()} == DEVICE_FILES)
    for p in folder.iterdir():
        m = p.lstat()
        require(
            stat.S_ISREG(m.st_mode)
            and m.st_nlink == 1
            and m.st_uid == os.getuid()
            and not m.st_mode & 0o077
            and 0 < m.st_size <= 4096
        )
    require((folder / "ca.pem").read_bytes() == owner.ca.public_bytes(ser.Encoding.PEM))
    require((folder / "device.pem").read_bytes() == owner.device.public_bytes(ser.Encoding.PEM))
    key = ser.load_pem_private_key((folder / "device.key").read_bytes(), None)
    require(
        key.public_key() == owner.device.public_key() and key.public_key() != owner.ca.public_key()
    )
    require(
        json.loads((folder / "permit.json").read_bytes())
        == {
            "version": 7,
            "issuer": fingerprint(owner.ca),
            "speaker": fingerprint(owner.device),
            "policy": "manual-muted",
        }
    )


@dataclass(frozen=True, repr=False)
class Approval:
    folder: Path
    addr: str
    der: bytes
    window: Window


@contextlib.contextmanager
def invitation(owner_path, password, host):
    endpoint(host, PORT)
    ip = ipaddress.IPv4Address(host)
    owner = unlock(owner_path, password)
    anchor = time.monotonic()
    start = _now()
    end = start + dt.timedelta(seconds=SECONDS)
    require(end < owner.ca.not_valid_after_utc)
    key = _key()
    host_cert = _leaf(owner.ca, owner.issuer, key, start, end, ip)
    cert = host_cert.public_bytes(ser.Encoding.DER)
    require(len(cert) < 1024)
    with tempfile.TemporaryDirectory(prefix="openspeaker-rc7-window-") as tmp:
        folder = Path(tmp)
        _save(folder / "ca.pem", owner.ca.public_bytes(ser.Encoding.PEM))
        _save(folder / "device.der", owner.device.public_bytes(ser.Encoding.DER))
        _save(folder / "host.pem", host_cert.public_bytes(ser.Encoding.PEM))
        _save(folder / "host.key", _private(key))
        del owner, key
        yield Approval(
            folder,
            host,
            cert,
            Window(int(start.timestamp()), int(end.timestamp()), anchor),
        )
