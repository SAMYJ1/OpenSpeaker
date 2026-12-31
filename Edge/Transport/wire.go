// A post-wake audio transport, not a remote command or file service.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"time"
)

const (
	ready      byte = 'R'
	input      byte = 'P'
	output     byte = 'W'
	clearAudio byte = 'F'
	closeAudio byte = 'X'
	protocol        = "openspeaker/1"
	maxSession      = 180 * time.Second
	frameBytes      = 640
	maxDown         = 9600
)

type packet struct {
	kind byte
	data []byte
}
type reader struct {
	io.Reader
	seq uint32
}
type writer struct {
	io.Writer
	seq uint32
}

func valid(kind byte, n int) bool {
	switch kind {
	case ready, clearAudio, closeAudio:
		return n == 0
	case input:
		return n == frameBytes
	case output:
		return n > 0 && n <= maxDown && n%2 == 0
	}
	return false
}
func (r *reader) read() (packet, error) {
	var h [7]byte
	if _, e := io.ReadFull(r.Reader, h[:]); e != nil {
		return packet{}, e
	}
	n := int(binary.BigEndian.Uint16(h[5:]))
	if binary.BigEndian.Uint32(h[1:]) != r.seq || !valid(h[0], n) {
		return packet{}, errors.New("invalid sequence or size")
	}
	r.seq++
	p := packet{h[0], make([]byte, n)}
	_, e := io.ReadFull(r.Reader, p.data)
	return p, e
}
func (w *writer) write(p packet) error {
	if !valid(p.kind, len(p.data)) {
		return errors.New("invalid audio packet")
	}
	data := make([]byte, 7+len(p.data))
	data[0] = p.kind
	binary.BigEndian.PutUint32(data[1:], w.seq)
	binary.BigEndian.PutUint16(data[5:], uint16(len(p.data)))
	copy(data[7:], p.data)
	n, e := w.Writer.Write(data)
	if e != nil {
		return e
	}
	if n != len(data) {
		return io.ErrShortWrite
	}
	w.seq++
	return nil
}

func secureConfig(dir string) (*tls.Config, error) {
	cert, e := tls.LoadX509KeyPair(filepath.Join(dir, "device.pem"), filepath.Join(dir, "device.key"))
	if e != nil {
		return nil, errors.New("device identity unavailable")
	}
	pem, e := os.ReadFile(filepath.Join(dir, "ca.pem"))
	if e != nil {
		return nil, e
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(pem) {
		return nil, errors.New("invalid private trust anchor")
	}
	pin, e := os.ReadFile(filepath.Join(dir, "host.der"))
	if e != nil {
		return nil, e
	}
	return &tls.Config{
		Certificates: []tls.Certificate{cert}, RootCAs: roots, MinVersion: tls.VersionTLS13,
		ServerName: "host.openspeaker.local", NextProtos: []string{protocol},
		VerifyConnection: func(s tls.ConnectionState) error {
			if s.NegotiatedProtocol != protocol || len(s.PeerCertificates) == 0 ||
				!bytes.Equal(s.PeerCertificates[0].Raw, pin) {
				return errors.New("not the paired host")
			}
			return nil
		},
	}, nil
}

func checkAddress(addr string) error {
	ap, e := netip.ParseAddrPort(addr)
	if e != nil || ap.Port() == 0 || !ap.Addr().Is4() || !(ap.Addr().IsPrivate() || ap.Addr().IsLoopback()) {
		return errors.New("expected a private IPv4 or loopback address and port")
	}
	return nil
}

// Each wake starts a new TLS connection. Nothing from a failed call is retried.
type link struct {
	frames chan []byte
	down   chan packet
	done   chan error
	ctx    context.Context
	cancel context.CancelFunc
}

func newLink(addr string, cfg *tls.Config) *link {
	ctx, cancel := context.WithTimeout(context.Background(), maxSession)
	l := &link{make(chan []byte, 35), make(chan packet, 10), make(chan error, 1), ctx, cancel}
	go func() { l.done <- l.run(addr, cfg) }()
	return l
}

func (l *link) run(addr string, cfg *tls.Config) error {
	defer l.cancel()
	if err := checkAddress(addr); err != nil {
		return err
	}
	d := tls.Dialer{Config: cfg, NetDialer: &net.Dialer{Timeout: 2 * time.Second}}
	c, e := d.DialContext(l.ctx, "tcp", addr)
	if e != nil {
		return fmt.Errorf("connect: %w", e)
	}
	defer c.Close()
	stop := context.AfterFunc(l.ctx, func() { c.Close() })
	defer stop()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	r := &reader{bufio.NewReader(c), 0}
	w := &writer{c, 0}
	first, err := r.read()
	if err != nil || first.kind != ready {
		return errors.New("peer is not ready")
	}
	c.SetReadDeadline(time.Now().Add(maxSession))
	readErr := make(chan error, 1)
	go func() {
		for {
			p, err := r.read()
			if err != nil {
				readErr <- err
				return
			}
			switch p.kind {
			case output, clearAudio:
				select {
				case l.down <- p:
				case <-l.ctx.Done():
					return
				}
			case closeAudio:
				readErr <- nil
				return
			default:
				readErr <- errors.New("unexpected message")
				return
			}
		}
	}()
	for {
		select {
		case <-l.ctx.Done():
			return l.ctx.Err()
		case err := <-readErr:
			return err
		case pcm := <-l.frames:
			if l.ctx.Err() != nil {
				return l.ctx.Err()
			}
			c.SetWriteDeadline(time.Now().Add(360 * time.Millisecond))
			if e := w.write(packet{input, pcm}); e != nil {
				return e
			}
		}
	}
}
