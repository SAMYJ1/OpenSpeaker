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
	"strings"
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

func (g grant) valid(now time.Time) bool {
	a, e := netip.ParseAddrPort(g.Endpoint)
	if e != nil || !a.Addr().Is4() || !a.Addr().IsPrivate() || a.Port() < 1024 {
		return false
	}
	n := now.Unix()
	return g.Start >= n-900 && g.Start <= n && g.Until >= n+100 && g.Until <= g.Start+900
}
func readPrivate(path string) []byte {
	f, e := os.Lstat(path)
	if e != nil || !f.Mode().IsRegular() || f.Mode().Perm()&0077 != 0 {
		return nil
	}
	return readStatic(path, 16384)
}
func config(dir string, now time.Time) (grant, *tls.Config, error) {
	var p grant
	f, e := os.Lstat(dir)
	if e != nil || !f.IsDir() || f.Mode().Perm()&0022 != 0 {
		return p, nil, denied
	}
	read := func(s string) []byte { return readPrivate(filepath.Join(dir, s)) }
	raw := read("permit.json")
	m := object(raw)
	if len(m) != 3 || json.Unmarshal(raw, &p) != nil || !p.valid(now) {
		return grant{}, nil, denied
	}
	cert, e := tls.X509KeyPair(read("device.pem"), read("device.key"))
	if e != nil {
		return grant{}, nil, denied
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(read("ca.pem")) {
		return grant{}, nil, denied
	}
	pin := read("host.der")
	if len(pin) == 0 {
		return grant{}, nil, denied
	}
	cfg := &tls.Config{
		Certificates: []tls.Certificate{cert}, RootCAs: roots, MinVersion: tls.VersionTLS13,
		ServerName: "host.openspeaker.local", NextProtos: []string{diagProtocol},
		VerifyConnection: func(state tls.ConnectionState) error {
			if state.NegotiatedProtocol != diagProtocol || len(state.PeerCertificates) == 0 || !bytes.Equal(state.PeerCertificates[0].Raw, pin) {
				return denied
			}
			return nil
		},
	}
	return p, cfg, nil
}

// Only unambiguous, exact names in known boot selection fields count.
// Unrecognized block numbers or an ambiguous hint do not permit a trial.
func firstSlot(raw []byte) bool {
	if len(raw) == 0 || len(raw) > 16384 {
		return false
	}
	system := false
	seen := map[string]bool{}
	for _, field := range strings.Fields(string(raw)) {
		k, v, ok := strings.Cut(field, "=")
		if !ok {
			continue
		}
		switch k {
		case "root", "ubi.mtd", "boot_part", "boot_source":
			if seen[k] {
				return false
			}
			seen[k] = true
			id := v
			if k == "ubi.mtd" {
				id, _, _ = strings.Cut(v, ",")
			}
			switch k {
			case "root", "ubi.mtd":
				switch id {
				case "system0", "/dev/mtd/by-name/system0", "/dev/block/by-name/system0", "ubi0:system0":
					system = true
				default:
					return false
				}
			case "boot_part", "boot_source":
				if id != "boot0" && id != "system0" {
					return false
				}
			}
		}
	}
	return system
}

type timeoutWriter struct{ c net.Conn }

func (w timeoutWriter) Write(b []byte) (int, error) {
	if err := w.c.SetWriteDeadline(time.Now().Add(800 * time.Millisecond)); err != nil {
		return 0, err
	}
	return w.c.Write(b)
}

func sendOnce(parent context.Context, p grant, cfg *tls.Config, collect func(context.Context, io.Writer) error) error {
	if cfg == nil || !p.valid(time.Now()) {
		return denied
	}
	ctx, cancel := context.WithTimeout(parent, 98*time.Second)
	defer cancel()
	dialer := tls.Dialer{Config: cfg, NetDialer: &net.Dialer{Timeout: 3 * time.Second}}
	conn, e := dialer.DialContext(ctx, "tcp4", p.Endpoint)
	if e != nil {
		return denied
	}
	defer conn.Close()
	onCancel := context.AfterFunc(ctx, func() { _ = conn.Close() })
	defer onCancel()
	if e = conn.SetDeadline(time.Now().Add(3 * time.Second)); e != nil {
		return denied
	}
	// One fixed readiness byte, not an RPC channel. EOF or any further
	// inbound application data interrupts collection.
	var ready [1]byte
	if _, e = io.ReadFull(conn, ready[:]); e != nil || ready[0] != 1 {
		return denied
	}
	if e = conn.SetReadDeadline(time.Time{}); e != nil {
		return denied
	}
	go func() {
		var extra [1]byte
		_, _ = conn.Read(extra[:])
		cancel()
	}()
	return collect(ctx, timeoutWriter{conn})
}
