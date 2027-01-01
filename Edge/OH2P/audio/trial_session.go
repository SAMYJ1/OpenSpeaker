//go:build oh2p_trial

package audio

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"time"
)

const grantRoot = "/opt/openspeaker/trial"

var denied = errors.New("diagnostic session unavailable")

// The packaged candidate contains neither a grant nor pairing credentials.
// Any future supervised run requires a separate, short-lived pairing and a
// waiting receiver. No command, hostname or filesystem path comes from it.
type grant struct {
	Endpoint string `json:"endpoint"`
	Start    int64  `json:"not_before"`
	Until    int64  `json:"not_after"`
}

// Match the host admission margin. Once admitted, a running observation
// may finish inside the permit but may never cross either time boundary.
const admissionMargin = 110

func (g grant) wellFormed() bool {
	a, err := netip.ParseAddrPort(g.Endpoint)
	return err == nil && a.Addr().Is4() && a.Addr().IsPrivate() && a.Port() >= 1024 &&
		a.String() == g.Endpoint && g.Start > 0 && g.Until > g.Start && g.Until-g.Start <= 900 &&
		g.Until-g.Start >= 120
}
func (g grant) active(now time.Time) bool {
	n := now.Unix()
	return g.wellFormed() && n >= g.Start && n < g.Until
}
func (g grant) valid(now time.Time) bool {
	return g.active(now) && now.Unix() < g.Until-admissionMargin
}

func readPrivate(path string) []byte {
	f, e := os.Lstat(path)
	if e != nil || !f.Mode().IsRegular() || f.Mode().Perm()&0077 != 0 {
		return nil
	}
	return readStatic(path, 16384)
}
func readGrant(dir string) (grant, error) {
	var p grant
	f, err := os.Lstat(dir)
	if err != nil || !f.IsDir() || f.Mode().Perm()&0077 != 0 {
		note(permitUnavailable)
		return p, denied
	}
	raw := readPrivate(filepath.Join(dir, "permit.json"))
	if len(raw) == 0 {
		note(permitUnavailable)
		return grant{}, denied
	}
	m := object(raw)
	if len(m) != 3 || m["endpoint"] == nil || m["not_before"] == nil || m["not_after"] == nil ||
		json.Unmarshal(raw, &p) != nil || !p.wellFormed() {
		note(permitMalformed)
		return grant{}, denied
	}
	return p, nil
}

func (g grant) matches(cert *x509.Certificate) bool {
	return cert != nil && cert.NotBefore.Unix() == g.Start && cert.NotAfter.Unix() == g.Until
}

func config(dir string, now time.Time) (grant, *tls.Config, error) {
	return configFor(dir, now, diagProtocol)
}

func configFor(dir string, now time.Time, protocol string) (grant, *tls.Config, error) {
	p, err := readGrant(dir)
	if err != nil || !p.valid(now) {
		if err == nil {
			note(credentialRecheckFailed)
		}
		return grant{}, nil, denied
	}
	read := func(s string) []byte { return readPrivate(filepath.Join(dir, s)) }
	cert, e := tls.X509KeyPair(read("device.pem"), read("device.key"))
	if e != nil {
		note(localPairInvalid)
		return grant{}, nil, denied
	}
	leaf, e := x509.ParseCertificate(cert.Certificate[0])
	if e != nil || !p.matches(leaf) || leaf.VerifyHostname("device.openspeaker.local") != nil {
		note(localPairMismatch)
		return grant{}, nil, denied
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(read("ca.pem")) {
		note(issuerMissing)
		return grant{}, nil, denied
	}
	pin := read("host.der")
	peer, e := x509.ParseCertificate(pin)
	if e != nil || !p.matches(peer) || peer.VerifyHostname("host.openspeaker.local") != nil {
		note(peerPinInvalid)
		return grant{}, nil, denied
	}
	cfg := &tls.Config{
		Certificates: []tls.Certificate{cert}, RootCAs: roots, MinVersion: tls.VersionTLS13,
		ServerName: "host.openspeaker.local", NextProtos: []string{protocol},
		VerifyConnection: func(state tls.ConnectionState) error {
			if state.NegotiatedProtocol != protocol || len(state.PeerCertificates) == 0 || !bytes.Equal(state.PeerCertificates[0].Raw, pin) {
				note(negotiatedMismatch)
				return denied
			}
			return nil
		},
	}
	return p, cfg, nil
}

type timeoutWriter struct {
	c     net.Conn
	grant grant
}

func (w timeoutWriter) Write(b []byte) (int, error) {
	if !w.grant.active(time.Now()) {
		note(expiredInSession)
		return 0, denied
	}
	if err := w.c.SetWriteDeadline(time.Now().Add(800 * time.Millisecond)); err != nil {
		return 0, err
	}
	return w.c.Write(b)
}

func sendOnce(parent context.Context, p grant, cfg *tls.Config, collect func(context.Context, io.Writer) error) error {
	if cfg == nil || !p.valid(time.Now()) {
		note(tooLate)
		return denied
	}
	ctx, cancel := context.WithTimeout(parent, 98*time.Second)
	defer cancel()
	note(tcpStart)
	dialer := net.Dialer{Timeout: 3 * time.Second}
	raw, e := dialer.DialContext(ctx, "tcp4", p.Endpoint)
	if e != nil {
		note(networkFailure(e))
		return denied
	}
	defer raw.Close()
	note(tcpOK)
	// Never send application data until both the standard TLS verification
	// and the pinned peer and protocol checks have succeeded.
	onCancel := context.AfterFunc(ctx, func() { _ = raw.Close() })
	defer onCancel()
	conn := tls.Client(raw, cfg)
	if conn.SetDeadline(time.Now().Add(3*time.Second)) != nil {
		note(tlsFailed)
		return denied
	}
	if err := conn.HandshakeContext(ctx); err != nil {
		var ve *tls.CertificateVerificationError
		var ne net.Error
		switch {
		case errors.As(err, &ve):
			note(certificateFailed)
		case errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &ne) && ne.Timeout()):
			note(handshakeTimeout)
		}
		note(tlsFailed)
		return denied
	}
	defer conn.Close()
	note(tlsOK)
	if conn.SetDeadline(time.Now().Add(3*time.Second)) != nil {
		note(missingReady)
		return denied
	}
	// One fixed readiness byte, not an RPC channel. EOF or any further
	// inbound application data interrupts collection.
	var ready [1]byte
	if _, e = io.ReadFull(conn, ready[:]); e != nil || ready[0] != 1 {
		note(missingReady)
		return denied
	}
	note(hostReady)
	if e = conn.SetReadDeadline(time.Time{}); e != nil {
		return denied
	}
	go func() {
		var extra [1]byte
		_, _ = conn.Read(extra[:])
		cancel()
	}()
	if !p.active(time.Now()) {
		note(expiredInSession)
		return denied
	}
	e = collect(ctx, timeoutWriter{conn, p})
	if e != nil {
		note(sessionStopped)
	} else {
		note(sessionComplete)
	}
	return e
}
