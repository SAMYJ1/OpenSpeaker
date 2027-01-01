package main

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"
	"time"
)

type countDetector struct{ samples, resets int }

func (d *countDetector) next(frame []byte) (byte, error) {
	if frame == nil {
		d.resets++
		return 0, nil
	}
	d.samples++
	if d.samples > 1 {
		return 0, errors.New("model should be idle during streaming")
	}
	return wake, nil
}

func TestCompactStreamsAndReleasesImmediately(t *testing.T) {
	for _, status := range []byte{0, permitted &^ stockIdle, permitted &^ unmuted, permitted &^ experimentalSlot, permitted &^ statusFresh} {
		ctx, cancel := context.WithCancel(context.Background())
		defer cancel()
		d := new(countDetector)
		frames := make(chan []byte, 100)
		flush := 0
		term := terminal{kws: d, wakeOnly: true, dial: func() *link { return &link{ctx: ctx, cancel: cancel, frames: frames} }, sink: func(p packet) error {
			if p.kind == clearAudio {
				flush++
			}
			return nil
		}}
		c := capture{permitted, make([]byte, frameBytes)}
		if err := term.handle(c); err != nil || len(frames) != 0 || d.resets != 1 {
			t.Fatal("trigger not isolated", err)
		}
		for i := 0; i < 99; i++ {
			if err := term.handle(c); err != nil {
				t.Fatal(err)
			}
		}
		if d.samples != 1 || len(frames) != 99 || term.session == nil {
			t.Fatal("keyword processing on media path")
		}
		if err := term.handle(capture{status, c.pcm}); err != nil || term.session != nil || ctx.Err() == nil || len(frames) != 99 || flush != 1 {
			t.Fatal("failed to yield", status, err)
		}
	}
}

func TestCompactWorkerSelection(t *testing.T) {
	dir := t.TempDir()
	if err := os.Mkdir(filepath.Join(dir, "bin"), 0700); err != nil {
		t.Fatal(err)
	}
	bin := filepath.Join(dir, "bin", "spot-lite")
	if err := os.WriteFile(bin, []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := spotterArgs(dir); err == nil {
		t.Fatal("unsafe fallback")
	}
	if err := os.Chmod(bin, 0700); err != nil {
		t.Fatal(err)
	}
	args, err := spotterArgs(dir)
	if err != nil || len(args) != 2 || args[0] != bin || args[1] != filepath.Join(dir, "kws", "profile.bin") {
		t.Fatal("unexpected arguments", err)
	}
}

func TestStaleWakeCannotDialOrForward(t *testing.T) {
	d := new(countDetector)
	term := terminal{kws: d, wakeOnly: true, dial: func() *link { t.Fatal("stale trigger opened session"); return nil }}
	if err := term.handleAt(capture{permitted, make([]byte, frameBytes)}, time.Now().Add(-time.Second)); err == nil {
		t.Fatal("old capture accepted")
	}
	if d.samples != 0 || term.session != nil {
		t.Fatal("stale input reached model")
	}
}

func TestStockEvenAtIdleRequiresFreshWake(t *testing.T) {
	for _, hardware := range []bool{true, false} {
		calls := 0
		d := &fakeDetector{wake | native}
		term := terminal{kws: d, dial: func() *link {
			calls++
			ctx, cancel := context.WithCancel(context.Background())
			return &link{ctx: ctx, cancel: cancel}
		}, sink: func(packet) error { return nil }}
		c := capture{permitted, make([]byte, frameBytes)}
		first := c
		if hardware {
			first.state = permitted &^ stockIdle
		}
		if err := term.handle(first); err != nil || calls != 0 {
			t.Fatal("stock preemption", err)
		}
		for i := 0; i < stockQuietFrames; i++ {
			d.flags = wake
			if err := term.handle(c); err != nil || calls != 0 {
				t.Fatal("early custom wake", i, err)
			}
		}
		d.flags = 0
		if err := term.handle(c); err != nil || calls != 0 {
			t.Fatal("remembered a blocked wake")
		}
		d.flags = wake
		if err := term.handle(c); err != nil || calls != 1 {
			t.Fatal("fresh wake failed", err)
		}
		if err := term.stop(); err != nil {
			t.Fatal(err)
		}
	}
}
