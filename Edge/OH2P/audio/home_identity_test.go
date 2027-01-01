//go:build oh2p_trial && oh2p_voice && oh2p_home

package audio

import (
	"crypto/tls"
	"crypto/x509"
	"os"
	"testing"
	"time"
)

func TestHomeIdentityRoundtrip(t *testing.T) {
	base := os.Getenv("OS_HOME_LAB")
	if base == "" {
		t.Skip("cross-platform identity fixture")
	}
	h, err := openHome(base + "/device")
	if err != nil {
		t.Fatal(err)
	}
	b, _ := os.ReadFile(base + "/announce")
	p, _ := os.ReadFile(base + "/device/host.der")
	leaf, _ := x509.ParseCertificate(p)
	if !h.matches(b, "10.77.0.88", time.Now()) || !h.matches(b, "192.168.55.22", time.Now().Add(7*24*time.Hour)) {
		t.Fatal("same Mac after network change")
	}
	if h.matches(b[:5], "10.77.0.88", time.Now()) || h.matches(b, "8.8.8.8", time.Now()) || h.matches(b, "127.0.0.1", time.Now()) || h.matches(b, "10.77.0.88", leaf.NotAfter.Add(time.Second)) {
		t.Fatal("invalid discovery")
	}
	b[6] ^= 1
	if h.matches(b, "10.77.0.88", time.Now()) {
		t.Fatal("unknown household")
	}
	if h.config.InsecureSkipVerify || h.config.MinVersion != tls.VersionTLS13 || h.config.VerifyConnection == nil {
		t.Fatal("not authenticated")
	}
	st := tls.ConnectionState{NegotiatedProtocol: homeALPN, PeerCertificates: []*x509.Certificate{leaf}}
	if h.config.VerifyConnection(st) != nil {
		t.Fatal("certificate mismatch")
	}
	st.NegotiatedProtocol = "openspeaker-oh2p/7"
	if h.config.VerifyConnection(st) == nil {
		t.Fatal("wrong ALPN")
	}
	st.NegotiatedProtocol = homeALPN
	st.PeerCertificates[0] = h.config.Certificates[0].Leaf
	if h.config.VerifyConnection(st) == nil {
		t.Fatal("role confused")
	}
}
