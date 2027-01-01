//go:build oh2p_trial && oh2p_voice && oh2p_renew

package audio

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"net/netip"
	"os"
	"path/filepath"
	"time"
)

// An invitation is an ordinary short-lived leaf certificate, signed by
// this speaker's owner. It is public and conveys no right to start PCM.
const renewalProtocol = "openspeaker-oh2p/7"
const invitePrefix = "OS7\x01"
const invitationPort = 48528
const hostDNS = "host.openspeaker.local"
const deviceDNS = "device.openspeaker.local"

type enrolment struct {
	root, device *x509.Certificate
	pair         tls.Certificate
	pool         *x509.CertPool
}
type pinned struct {
	Version int    `json:"version"`
	Issuer  string `json:"issuer"`
	Speaker string `json:"speaker"`
	Policy  string `json:"policy"`
}

func fingerprint(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}
func loadEnrolment(dir string) (*enrolment, error) {
	f, err := os.Lstat(dir)
	if err != nil || !f.IsDir() || f.Mode().Perm()&0077 != 0 {
		return nil, denied
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 4 {
		return nil, denied
	}
	read := func(file string) []byte { return readPrivate(filepath.Join(dir, file)) }
	var p pinned
	raw := read("permit.json")
	if len(raw) > 512 || len(object(raw)) != 4 || json.Unmarshal(raw, &p) != nil || p.Version != 7 || p.Policy != "manual-muted" {
		return nil, denied
	}
	block, rest := pem.Decode(read("ca.pem"))
	if block == nil || block.Type != "CERTIFICATE" || len(bytes.TrimSpace(rest)) != 0 || fingerprint(block.Bytes) != p.Issuer {
		return nil, denied
	}
	root, e := x509.ParseCertificate(block.Bytes)
	if e != nil || !root.IsCA || !root.MaxPathLenZero || root.CheckSignatureFrom(root) != nil {
		return nil, denied
	}
	pair, e := tls.X509KeyPair(read("device.pem"), read("device.key"))
	if e != nil || len(pair.Certificate) != 1 || fingerprint(pair.Certificate[0]) != p.Speaker {
		return nil, denied
	}
	leaf, e := x509.ParseCertificate(pair.Certificate[0])
	if e != nil || leaf.IsCA || leaf.VerifyHostname(deviceDNS) != nil || leaf.CheckSignatureFrom(root) != nil || !leaf.NotAfter.Equal(root.NotAfter) || !leaf.NotBefore.Equal(root.NotBefore) || len(leaf.ExtKeyUsage) != 1 || leaf.ExtKeyUsage[0] != x509.ExtKeyUsageClientAuth {
		return nil, denied
	}
	pool := x509.NewCertPool()
	pool.AddCert(root)
	return &enrolment{root, leaf, pair, pool}, nil
}
func (e *enrolment) accept(data []byte, from string, now time.Time) (grant, *tls.Config, bool) {
	reject := func() (grant, *tls.Config, bool) { return grant{}, nil, false }
	addr, err := netip.ParseAddr(from)
	if err != nil || !addr.Is4() || !addr.IsPrivate() || addr.String() != from || len(data) > 1028 || len(data) < 128 || !bytes.HasPrefix(data, []byte(invitePrefix)) {
		return reject()
	}
	// Own a copy before handing the datagram buffer back to the receiver.
	pin := bytes.Clone(data[len(invitePrefix):])
	cert, err := x509.ParseCertificate(pin)
	if err != nil || cert.IsCA || len(cert.IPAddresses) != 1 || len(cert.DNSNames) != 1 || len(cert.ExtKeyUsage) != 1 || cert.ExtKeyUsage[0] != x509.ExtKeyUsageServerAuth || cert.VerifyHostname(from) != nil {
		return reject()
	}
	p := grant{Endpoint: from + ":48527", Start: cert.NotBefore.Unix(), Until: cert.NotAfter.Unix()}
	if !p.valid(now) || !cert.NotAfter.Before(e.root.NotAfter) {
		return reject()
	}
	if _, err = cert.Verify(x509.VerifyOptions{Roots: e.pool, DNSName: hostDNS, CurrentTime: now, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}); err != nil {
		return reject()
	}
	if _, err = e.device.Verify(x509.VerifyOptions{Roots: e.pool, DNSName: deviceDNS, CurrentTime: now, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}}); err != nil {
		return reject()
	}
	config := &tls.Config{Certificates: []tls.Certificate{e.pair}, RootCAs: e.pool, MinVersion: tls.VersionTLS13,
		ServerName: hostDNS, NextProtos: []string{renewalProtocol}, SessionTicketsDisabled: true,
		VerifyConnection: func(s tls.ConnectionState) error {
			if s.NegotiatedProtocol != renewalProtocol || len(s.PeerCertificates) == 0 || !bytes.Equal(s.PeerCertificates[0].Raw, pin) || !p.active(time.Now()) {
				return denied
			}
			return nil
		}}
	return p, config, true
}
