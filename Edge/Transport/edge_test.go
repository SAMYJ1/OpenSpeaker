package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"testing"
)

func TestAudioOnlyOrderedProtocol(t *testing.T) {
	var b bytes.Buffer
	w := &writer{Writer: &b}
	data := bytes.Repeat([]byte{44}, 640)
	if err := w.write(packet{input, data}); err != nil {
		t.Fatal(err)
	}
	encoded := append([]byte(nil), b.Bytes()...)
	b.Write(encoded)
	r := reader{Reader: &b}
	p, err := r.read()
	if err != nil || !bytes.Equal(data, p.data) {
		t.Fatal(err)
	}
	if _, err = r.read(); err == nil {
		t.Fatal("accepted replay")
	}
	for _, bad := range []packet{{'!', nil}, {input, data[1:]}, {output, make([]byte, 9999)}, {ready, []byte("foo")}} {
		if w.write(bad) == nil {
			t.Fatal("bad kind or length")
		}
	}
}
func TestNoDefaultNetwork(t *testing.T) {
	for _, s := range []string{"", "example.com:1", "203.0.113.1:3", "0.0.0.0:444", "127.0.0.1:0"} {
		if checkAddress(s) == nil {
			t.Fatal("unapproved endpoint")
		}
	}
	for _, s := range []string{"127.0.0.1:2200", "10.0.2.30:443", "192.168.2.2:4211"} {
		if checkAddress(s) != nil {
			t.Fatal(s)
		}
	}
}

func TestGuardAndNoReplay(t *testing.T) {
	if !selfTest() {
		t.Fatal("gate")
	}
	for _, st := range []byte{0, 1, 3, 7, 14, 13, 11, 255} {
		d := &fakeDetector{}
		frames := make(chan []byte, 1)
		ctx, cancel := context.WithCancel(context.Background())
		term := terminal{kws: d, session: &link{frames: frames, ctx: ctx, cancel: cancel}, sink: func(packet) error { return nil }}
		if err := term.handle(capture{st, make([]byte, 640)}); err != nil || term.session != nil || ctx.Err() == nil || len(frames) > 0 {
			t.Errorf("unreliable status %d admitted", st)
		}
		cancel()
	}
}
func TestNativeAndEndOverrideWake(t *testing.T) {
	for _, f := range []byte{wake | native, wake | end, native, end} {
		d := &fakeDetector{f}
		term := terminal{kws: d, dial: func() *link { t.Fatal("dial while ending"); return nil }}
		if err := term.handle(capture{permitted, make([]byte, 640)}); err != nil || term.session != nil {
			t.Fatal("unsafe wake")
		}
	}
}
func TestNoForwardingOnBackpressure(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	term := terminal{kws: &fakeDetector{}, session: &link{ctx: ctx, cancel: cancel, frames: make(chan []byte)}, sink: func(packet) error { return nil }}
	if err := term.handle(capture{permitted, make([]byte, 640)}); err != nil || term.session != nil || ctx.Err() == nil {
		t.Fatal("stale buffer retained")
	}
}
func TestFourChannelAndMuteReset(t *testing.T) {
	samples := make([]byte, 1+960*4*4)
	samples[0] = permitted
	for i := 0; i < 960; i++ {
		binary.LittleEndian.PutUint32(samples[i*16+1:], uint32(3000<<16))
		binary.LittleEndian.PutUint32(samples[i*16+13:], uint32(17300<<16))
	}
	m := microphone{multi: true}
	frame, e := m.read(bytes.NewReader(samples))
	v := int16(binary.LittleEndian.Uint16(frame.pcm[300:]))
	if e != nil || len(frame.pcm) != frameBytes || v < 2700 || v > 3300 {
		t.Fatal("mic input not clean", e, v)
	}
	samples[0] = statusFresh | stockIdle | experimentalSlot
	frame, e = m.read(bytes.NewReader(samples))
	if e != nil || len(frame.pcm) > 0 || m.tail != [14]float64{} {
		t.Fatal("mute failed")
	}
	m.channel = 3
	samples[0] = permitted
	if _, e = m.read(bytes.NewReader(samples)); e == nil {
		t.Fatal("reference channel accepted")
	}
}
