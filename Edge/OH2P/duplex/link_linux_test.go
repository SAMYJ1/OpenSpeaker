//go:build linux

package duplex_test

import (
	"context"
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"net"
	"testing"
	"time"
)

func TestInvalidArmCannotStartBeforeReadiness(t *testing.T) {
	for _, packet := range []d.Packet{{Kind: 'A', Epoch: 1, Data: []byte{3, 0}}, {Kind: 'W', Epoch: 1, Data: make([]byte, 1920)}} {
		a, b := net.Pipe()
		done := make(chan error, 1)
		go func() {
			defer a.Close()
			done <- d.Run(context.Background(), a, d.Sensors{Samples: make(chan d.Sample), Edges: make(chan d.Reason), Recheck: func() bool { return false }})
		}()
		b.SetDeadline(time.Now().Add(2 * time.Second))
		var r d.Decoder
		hello, e := r.Read(b)
		if e != nil || hello.Kind != 'S' || hello.Data[2] != 0 {
			t.Fatal("expected closed greeting")
		}
		w := d.Encoder{ToDevice: true}
		if e = w.Write(b, packet); e != nil {
			t.Fatal(e)
		}
		select {
		case e := <-done:
			if e == nil {
				t.Fatal("accepted early injection")
			}
		case <-time.After(time.Second):
			t.Fatal("link stuck")
		}
		b.Close()
	}
}
