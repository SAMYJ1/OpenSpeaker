package duplex_test

import (
	"encoding/binary"
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"testing"
	"time"
)

func TestNoReferenceOrZeroCapture(t *testing.T) {
	var m d.Meter
	f := make([]byte, 658)
	f[0] = 'D'
	binary.LittleEndian.PutUint16(f[8:], 16000)
	binary.LittleEndian.PutUint64(f[10:], 1)
	for range 20 {
		if _, e := m.Accept(f, 0, d.Probe, 50*time.Millisecond); e != nil {
			t.Error(e)
		}
	}
	if m.Mask() != 0 {
		t.Fatal("reference signal qualified as microphone")
	}
	f[18] = 3
	if _, e := m.Accept(f, 0, d.Probe, time.Millisecond); e == nil {
		t.Fatal("probe accidentally contained speech")
	}
	f[18] = 0
	binary.LittleEndian.PutUint16(f[4:], 4600)
	for range 70 {
		if _, e := m.Accept(f, 1, d.Probe, time.Millisecond); e != nil {
			t.Fatal(e)
		}
	}
	if m.Mask() != 2 {
		t.Fatalf("probe mask=%d", m.Mask())
	}
	if _, e := m.Accept(f, 3, d.Listen, time.Millisecond); e == nil {
		t.Fatal("channel 4")
	}
	if _, e := m.Accept(f, 1, d.Listen, 250*time.Millisecond); e == nil {
		t.Fatal("backlogged PCM")
	}
	if _, e := m.Accept(f, 1, d.Listen, -time.Second); e == nil {
		t.Fatal("future timestamp")
	}
}
func TestInterruptedMicIsNotAnUtterance(t *testing.T) {
	var m d.Meter
	f := make([]byte, 658)
	f[0] = 'D'
	f[3] = 1
	f[18] = 4
	binary.LittleEndian.PutUint64(f[10:], 1)
	if _, e := m.Accept(f, 0, d.Listen, time.Millisecond); e != nil {
		t.Fatal(e)
	}
	f[3] = 0
	f[18] = 0
	for range 12 {
		if _, e := m.Accept(f, 0, d.Listen, time.Millisecond); e != nil {
			t.Fatal(e)
		}
	}
	if _, e := m.Accept(f, 0, d.Listen, time.Millisecond); e != d.ErrSilent {
		t.Fatal("missing silence cut")
	}
}
