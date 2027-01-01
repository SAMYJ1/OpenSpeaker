//go:build linux

package duplex_test

import (
	"context"
	"encoding/binary"
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"net"
	"testing"
	"time"
)

func TestRenewalAlwaysStartsInhibited(t *testing.T) {
	a, b := net.Pipe()
	defer b.Close()
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	samples := make(chan d.Sample, 2)
	edges := make(chan d.Reason, 3)
	done := make(chan error, 1)
	go func() {
		defer a.Close()
		done <- d.Run(ctx, a, d.Sensors{Samples: samples, Edges: edges, Recheck: func() bool { return true }, Independent: true})
	}()
	var r d.Decoder
	b.SetDeadline(time.Now().Add(time.Second))
	x, e := r.Read(b)
	if e != nil || x.Kind != 'T' || len(x.Data) != 80 || x.Data[2] != 0 || x.Data[35]&8 == 0 {
		t.Fatal("must wait with PCM closed")
	}
	edges <- d.Native
	edges <- d.Muted
	for range 5 {
		x, e = r.Read(b)
		if e != nil || x.Data[2] != 0 {
			t.Fatal("unexpected readiness")
		}
		if binary.BigEndian.Uint32(x.Data[44:]) == 1 && binary.BigEndian.Uint32(x.Data[52:]) == 1 {
			if x.Data[1] != byte(d.Muted) {
				t.Fatal("mute did not win")
			}
			b.Close()
			<-done
			return
		}
	}
	t.Fatal("concurrent evidence was lost")
}
