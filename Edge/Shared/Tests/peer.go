//go:build ignore

// One ephemeral in-guest test peer. No DNS, external endpoints, user data, or real identity.
package main

import (
	"bytes"
	"crypto/tls"
	"crypto/x509"
	"encoding/binary"
	"fmt"
	"io"
	"math"
	"net"
	"os"
	"time"
)

func must(e error) {
	if e != nil {
		panic(e)
	}
}
func main() {
	crt, e := tls.LoadX509KeyPair("host/host.pem", "host/host.key")
	must(e)
	data, e := os.ReadFile("host/ca.pem")
	must(e)
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(data) {
		panic("ca")
	}
	pin, e := os.ReadFile("host/device.der")
	must(e)
	list, e := net.Listen("tcp4", "127.0.0.1:45917")
	must(e)
	defer list.Close()
	conf := &tls.Config{MinVersion: tls.VersionTLS13, NextProtos: []string{"openspeaker/1"}, Certificates: []tls.Certificate{crt}, ClientCAs: roots, ClientAuth: tls.RequireAndVerifyClientCert}
	start := time.Now()
	fmt.Println("TEST peer active on loopback")
	for k := 0; k < 2; k++ {
		raw, e := list.Accept()
		must(e)
		conn := tls.Server(raw, conf)
		conn.SetDeadline(time.Now().Add(time.Second * 9))
		must(conn.Handshake())
		state := conn.ConnectionState()
		if !bytes.Equal(state.PeerCertificates[0].Raw, pin) || state.NegotiatedProtocol != "openspeaker/1" {
			panic("unpaired")
		}
		_, e = conn.Write([]byte{'R', 0, 0, 0, 0, 0, 0})
		must(e)
		frame := make([]byte, 7+640)
		out := make([]byte, 7+1920)
		out[0] = 'W'
		binary.BigEndian.PutUint16(out[5:], 1920)
		for i := 0; i < 960; i++ {
			binary.LittleEndian.PutUint16(out[7+2*i:], uint16(int16(9200*math.Sin(float64(i)*2*math.Pi/40.0))))
		}
		var seq uint32
		peaks := 0
		for {
			if _, e = io.ReadFull(conn, frame); e != nil {
				break
			}
			if frame[0] != 'P' || binary.BigEndian.Uint32(frame[1:]) != seq || binary.BigEndian.Uint16(frame[5:]) != 640 {
				panic("format")
			}
			var a, b float64
			for j := 0; j < 320; j++ {
				v := float64(int16(binary.LittleEndian.Uint16(frame[7+2*j:])))
				ang := float64(j) * 2 * math.Pi / 20
				a += v * math.Sin(ang)
				b += v * math.Cos(ang)
			}
			if math.Hypot(a, b)/160 > 1200 {
				peaks++
			}
			seq++
			if seq == 22 || seq == 47 {
				time.Sleep(140 * time.Millisecond)
			}
			binary.BigEndian.PutUint32(out[1:], seq)
			if _, e = conn.Write(out); e != nil {
				break
			}
		}
		conn.Close()
		fmt.Println("SESSION", k, "uplink", seq, "marker frames", peaks, "elapsed", time.Since(start))
		if seq < 6 || peaks < 4 {
			panic("missing capture marker")
		}
	}
	fmt.Println("PEER VERIFIED")
}
