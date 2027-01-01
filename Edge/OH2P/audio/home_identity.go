//go:build oh2p_trial && oh2p_voice && oh2p_home

package audio

import (
	"bytes"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"net/netip"
	"os"
	"path/filepath"
	"time"
)

const homeALPN = "openspeaker-oh2p/8"
const homePort = 48537
const homeDiscovery = 48538

type homeIdentity struct {
	config              *tls.Config
	beacon              [20]byte
	notBefore, notAfter time.Time
}

func openHome(dir string) (*homeIdentity, error) {
	st, e := os.Lstat(dir)
	if e != nil || !st.IsDir() || st.Mode().Perm()&0077 != 0 {
		return nil, denied
	}
	all, e := os.ReadDir(dir)
	if e != nil || len(all) != 5 {
		return nil, denied
	}
	read := func(n string) []byte { return readPrivate(filepath.Join(dir, n)) }
	if string(read("permit.json")) != "{\"version\":8,\"mode\":\"home\"}\n" {
		return nil, denied
	}
	pair, e := tls.X509KeyPair(read("device.pem"), read("device.key"))
	if e != nil || len(pair.Certificate) != 1 {
		return nil, denied
	}
	b, rest := pem.Decode(read("ca.pem"))
	if b == nil || b.Type != "CERTIFICATE" || len(bytes.TrimSpace(rest)) != 0 {
		return nil, denied
	}
	ca, e := x509.ParseCertificate(b.Bytes)
	if e != nil || !ca.IsCA || !ca.MaxPathLenZero || ca.CheckSignatureFrom(ca) != nil {
		return nil, denied
	}
	verify := func(v *x509.Certificate, role string, usage x509.ExtKeyUsage) bool {
		return v != nil && !v.IsCA && v.VerifyHostname(role+".openspeaker.local") == nil && v.CheckSignatureFrom(ca) == nil && len(v.ExtKeyUsage) == 1 && v.ExtKeyUsage[0] == usage && v.NotAfter.Equal(ca.NotAfter) && v.NotBefore.Equal(ca.NotBefore)
	}
	pair.Leaf, e = x509.ParseCertificate(pair.Certificate[0])
	if e != nil || !verify(pair.Leaf, "device", x509.ExtKeyUsageClientAuth) {
		return nil, denied
	}
	pin := read("host.der")
	peer, e := x509.ParseCertificate(pin)
	if e != nil || !verify(peer, "host", x509.ExtKeyUsageServerAuth) {
		return nil, denied
	}
	roots := x509.NewCertPool()
	roots.AddCert(ca)
	h := &homeIdentity{notBefore: ca.NotBefore, notAfter: ca.NotAfter}
	copy(h.beacon[:], "OSH8")
	sum := sha256.Sum256(pin)
	copy(h.beacon[4:], sum[:16])
	h.config = &tls.Config{
		Certificates: []tls.Certificate{pair}, RootCAs: roots, ServerName: "host.openspeaker.local",
		MinVersion: tls.VersionTLS13, NextProtos: []string{homeALPN}, SessionTicketsDisabled: true,
		VerifyConnection: func(c tls.ConnectionState) error {
			if c.NegotiatedProtocol != homeALPN || len(c.PeerCertificates) == 0 || !bytes.Equal(c.PeerCertificates[0].Raw, pin) {
				return denied
			}
			return nil
		},
	}
	return h, nil
}
func (h *homeIdentity) matches(b []byte, host string, t time.Time) bool {
	ip, e := netip.ParseAddr(host)
	return e == nil && ip.Is4() && ip.IsPrivate() && !t.Before(h.notBefore) && t.Before(h.notAfter) && bytes.Equal(b, h.beacon[:])
}
