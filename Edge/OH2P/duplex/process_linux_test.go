//go:build linux

package duplex_test

import (
	"context"
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"os"
	"testing"
	"time"
)

func TestLocalSampler(t *testing.T) {
	if os.Getenv("OS_TEST_LOOPBACK") != "yes" {
		t.Skip("uses a dedicated snd-aloop guest")
	}
	data, e := os.ReadFile("/proc/asound/card0/id")
	if e != nil || string(data) != "Loopback\n" {
		t.Fatal("guest only")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
	defer cancel()
	for _, mode := range []d.Mode{d.Probe, d.Detect} {
		p, e := d.Launch(ctx, 1, mode, 1, 5000, 1)
		if e != nil {
			t.Fatal(e)
		}
		var m d.Meter
		for m.Captured < 40 {
			if p.Renew() != nil {
				t.Fatal("grant expired")
			}
			f, age, e := p.Frame()
			if e != nil {
				t.Fatal(e)
			}
			if len(f) == 0 {
				time.Sleep(4 * time.Millisecond)
				continue
			}
			pcm, e := m.Accept(f, 1, mode, age)
			if e != nil {
				t.Fatal(e)
			}
			if mode == d.Detect && len(pcm) != 640 || mode == d.Probe && len(pcm) > 0 {
				t.Fatal("probe scope")
			}
			if mode == d.Detect {
				if err := p.Infer(pcm); err != nil {
					t.Fatal(err)
				}
			}
		}
		t.Log("meter", m.Peak, m.Captured)
		if m.Peak[0] == 0 || m.Peak[3] <= m.Peak[0] {
			t.Fatal("channel order")
		}
		p.Close()
	}
}
