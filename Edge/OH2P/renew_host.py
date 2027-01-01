"""RC7 one-shot host. Reopen using a fresh approval, never a retained stream."""

import asyncio
import ipaddress
import os
import socket
import stat
from types import MappingProxyType

from cryptography import x509
from cryptography.hazmat.primitives import serialization as ser
from cryptography.x509.oid import ExtendedKeyUsageOID as EKU

from Edge.OH2P.pair_trial import endpoint
from Edge.OH2P.renew import (
    DEVICE,
    DISCOVERY,
    HOST,
    INVITE_PORT,
    PORT,
    PROTOCOL,
    SECONDS,
)
from Edge.OH2P.renew_status import EXTRA, PanelHistory
from Edge.OH2P.voice_host import STATUS, Indicator, Pilot, check


def _validate(a):
    st = a.folder.lstat()
    check(stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    check({p.name for p in a.folder.iterdir()} == {"host.pem", "host.key", "device.der", "ca.pem"})
    for p in a.folder.iterdir():
        st = p.lstat()
        check(
            stat.S_ISREG(st.st_mode)
            and st.st_uid == os.getuid()
            and st.st_nlink == 1
            and not st.st_mode & 0o077
            and 0 < st.st_size <= 4096
        )
    ca = x509.load_pem_x509_certificate((a.folder / "ca.pem").read_bytes())
    dev = x509.load_der_x509_certificate((a.folder / "device.der").read_bytes())
    cert = x509.load_pem_x509_certificate((a.folder / "host.pem").read_bytes())
    ca.verify_directly_issued_by(ca)
    check(
        ca.extensions.get_extension_for_class(x509.BasicConstraints).value
        == x509.BasicConstraints(True, 0)
    )
    for peer, purpose, names in (
        (dev, EKU.CLIENT_AUTH, [x509.DNSName(DEVICE)]),
        (
            cert,
            EKU.SERVER_AUTH,
            [x509.DNSName(HOST), x509.IPAddress(ipaddress.IPv4Address(a.addr))],
        ),
    ):
        peer.verify_directly_issued_by(ca)
        check(
            list(peer.extensions.get_extension_for_class(x509.SubjectAlternativeName).value)
            == names
        )
        check(
            list(peer.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value) == [purpose]
        )
        check(not peer.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        check(
            ca.not_valid_before_utc
            <= peer.not_valid_before_utc
            < peer.not_valid_after_utc
            <= ca.not_valid_after_utc
        )
    check(
        dev.not_valid_after_utc == ca.not_valid_after_utc
        and dev.not_valid_before_utc == ca.not_valid_before_utc
    )
    check(cert.public_bytes(ser.Encoding.DER) == a.der and 128 <= len(a.der) < 1024)
    check(
        cert.not_valid_before_utc.timestamp() == a.window.start
        and cert.not_valid_after_utc.timestamp() == a.window.end
    )
    check(a.window.end - a.window.start == SECONDS and a.window.may_start())
    return endpoint(a.addr, PORT)


def destination(host, mask, speaker=None):
    """Limit delivery to one known local IP or this interface's directed broadcast."""
    endpoint(host, PORT)
    net = ipaddress.IPv4Interface((host, mask)).network
    check(
        net.prefixlen <= 30
        and any(
            net.subnet_of(ipaddress.IPv4Network(r))
            for r in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")
        )
    )
    excluded = (net.broadcast_address, net.network_address)
    check(ipaddress.IPv4Address(host) not in excluded)
    if speaker is None:
        return str(net.broadcast_address)
    ip = ipaddress.IPv4Address(speaker)
    check(ip in net and ip not in excluded and str(ip) != host)
    return str(ip)


class RenewalPilot(Pilot):
    protocol = PROTOCOL
    uplink = MappingProxyType({b"T": STATUS.size + EXTRA.size, b"U": 0, b"P": 640})

    def __init__(self, notify, respond=None, *, evidence=None):
        super().__init__(notify, respond, evidence=evidence or PanelHistory())
        check(isinstance(self.evidence, PanelHistory))

    def _status(self, kind, epoch, data):
        check(kind == b"T" and len(data) == self.uplink[kind])
        state = Indicator.decode(epoch, data[: STATUS.size])
        self.evidence.ingest(state, data[STATUS.size :])
        return state

    async def listen(self, approval, *, bind=None):
        target = _validate(approval)
        host, port = approval.addr, PORT
        if bind is not None:
            check(bind[0] == "127.0.0.1")
            host, port = bind
        self.approval = approval
        return await self._listen(approval.folder, approval.window, target, host, port)

    async def announce(self, mask, speaker=None):
        a = self.approval
        target = destination(a.addr, mask, speaker)
        check(
            self.server
            and self.server.sockets
            and self.server.sockets[0].getsockname()[:2] == (a.addr, PORT)
        )
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            if speaker is None:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind((a.addr, 0))
            sock.setblocking(False)
            data = DISCOVERY + a.der
            while not self.claimed and not self.done.is_set() and a.window.may_start():
                check(sock.sendto(data, (target, INVITE_PORT)) == len(data))
                await asyncio.sleep(1)
        await self.done.wait()
