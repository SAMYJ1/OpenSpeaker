// OpenSpeaker terminal development build. It never opens a system microphone
// or a network listener. Input must come from an independently validated adapter.
package main

import (
	"context"
	"crypto/tls"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"time"
)

type detector interface{ next([]byte) (byte, error) }

const statusLifetime = 500 * time.Millisecond
const stockQuietFrames = 4 * 50 // each admitted frame covers 20 ms

type stampedCapture struct {
	frame capture
	at    time.Time
}

type terminal struct {
	kws      detector
	dial     func() *link
	sink     func(packet) error
	session  *link
	armed    bool
	hold     int
	wakeOnly bool
}

func (t *terminal) stop() error {
	if t.session != nil {
		link := t.session
		t.session = nil
		link.cancel()
		t.hold = max(t.hold, 16)
		if err := t.sink(packet{kind: clearAudio}); err != nil {
			return err
		}
	}
	t.armed = false
	_, e := t.kws.next(nil)
	return e
}
func (t *terminal) handle(c capture) error {
	return t.handleAt(c, time.Now())
}

func (t *terminal) handleAt(c capture, received time.Time) error {
	if time.Since(received) >= statusLifetime {
		return errors.New("stale local audio discarded")
	}
	if c.state != permitted {
		// Count only freshly permitted frames towards rearming. A full
		// stock-assistant indication also wins when no call exists yet.
		if c.state == permitted&^stockIdle {
			t.hold = stockQuietFrames
		} else {
			t.hold = max(t.hold, 16)
		}
		if t.session != nil || t.armed {
			return t.stop()
		}
		return nil
	}
	if t.hold > 0 {
		t.hold--
		return nil
	}
	t.armed = true
	if t.session == nil || !t.wakeOnly {
		flags, e := t.kws.next(c.pcm)
		if e != nil {
			return e
		}
		if flags&(native|end) != 0 {
			if flags&native != 0 {
				t.hold = stockQuietFrames
			}
			return t.stop()
		}
		if time.Since(received) >= statusLifetime {
			return errors.New("stale keyword result discarded")
		}
		if t.session == nil {
			if flags&wake != 0 {
				// Discard the pre-wake feature history. During a call the Mac
				// checks acoustic exit and stock names after echo removal.
				// Hardware mute and stock-activity flags always win locally.
				if t.wakeOnly {
					if _, err := t.kws.next(nil); err != nil {
						return err
					}
				}
				if time.Since(received) >= statusLifetime {
					return errors.New("stale wake discarded")
				}
				t.session = t.dial()
			}
			return nil // never submit the trigger or earlier audio
		}
	}
	select {
	case <-t.session.ctx.Done():
		return t.stop()
	case t.session.frames <- c.pcm:
		return nil
	default:
		return t.stop() // drop an entire slow session, never retry
	}
}

func serve(ctx context.Context, in io.Reader, out io.Writer, m *microphone, s *spotter, addr string, cfg *tls.Config) error {
	if err := checkAddress(addr); err != nil {
		return err
	}
	packets := make(chan stampedCapture, 1)
	readErr := make(chan error, 1)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	go func() {
		for {
			c, e := m.read(in)
			if e != nil {
				readErr <- e
				return
			}
			select {
			case packets <- stampedCapture{c, time.Now()}:
			case <-ctx.Done():
				return
			}
		}
	}()
	w := &writer{out, 0}
	t := terminal{kws: s, wakeOnly: s.compact, dial: func() *link { return newLink(addr, cfg) }, sink: w.write}
	defer t.stop()
	watchdog := time.NewTimer(statusLifetime)
	defer watchdog.Stop()
	for {
		var down <-chan packet
		var done <-chan error
		if t.session != nil {
			down = t.session.down
			done = t.session.done
		}
		select {
		case <-ctx.Done():
			return nil
		case e := <-readErr:
			if e == io.EOF {
				return nil
			}
			return errors.New("incomplete local frame")
		case c := <-packets:
			watchdog.Reset(time.Until(c.at.Add(statusLifetime)))
			if e := t.handleAt(c.frame, c.at); e != nil {
				return e
			}
		case <-watchdog.C:
			return errors.New("local status expired; audio disabled")
		case p := <-down:
			if t.session != nil && t.session.ctx.Err() == nil {
				if e := t.sink(p); e != nil {
					return e
				}
			}
		case e := <-done:
			if e != nil {
				fmt.Fprintln(os.Stderr, "call disconnected, wait for a fresh wake")
			}
			if e = t.stop(); e != nil {
				return e
			}
		}
	}
}

func runAudioCLI() {
	diagnose := flag.Bool("inspect", false, "local read-only profile; no audio or connection")
	test := flag.Bool("self-test", false, "offline acoustic gate self-test")
	addr := flag.String("peer", "", "paired host private IPv4:port")
	dir := flag.String("keys", "", "directory containing the paired device identity")
	root := flag.String("bundle", ".", "local detector and model directory")
	multi := flag.Bool("s32x4", false, "48 kHz, four-channel S32_LE input from a hardware adapter")
	mic := flag.Int("channel", 0, "zero-based capture channel 0, 1 or 2")
	flag.Parse()
	if *diagnose {
		if err := inspect(); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		return
	}
	if *test {
		if !selfTest() {
			os.Exit(1)
		}
		fmt.Println("EDGE GATE PASS")
		return
	}
	if *dir == "" || checkAddress(*addr) != nil || *mic < 0 || *mic > 2 {
		fmt.Fprintln(os.Stderr, "no valid paired destination; no capture or network")
		os.Exit(2)
	}
	if err := start(*addr, *dir, *root, *multi, *mic); err != nil {
		fmt.Fprintln(os.Stderr, "stopped:", err)
		os.Exit(1)
	}
}
func start(addr, dir, root string, multi bool, mic int) error {
	cfg, e := secureConfig(dir)
	if e != nil {
		return e
	}
	s, e := openSpotter(root)
	if e != nil {
		return e
	}
	defer s.close()
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	return serve(ctx, os.Stdin, os.Stdout, &microphone{multi: multi, channel: mic}, s, addr, cfg)
}

type fakeDetector struct{ flags byte }

func (f *fakeDetector) next(data []byte) (byte, error) {
	if data == nil {
		f.flags = 0
	}
	return f.flags, nil
}
func selfTest() bool {
	d := new(fakeDetector)
	calls := 0
	t := terminal{kws: d, sink: func(packet) error { return nil }, dial: func() *link {
		calls++
		ctx, cancel := context.WithCancel(context.Background())
		return &link{frames: make(chan []byte, 1), ctx: ctx, cancel: cancel}
	}}
	block := capture{permitted, make([]byte, frameBytes)}
	if t.handle(block) != nil || calls != 0 {
		return false
	}
	d.flags = wake
	if t.handle(block) != nil || calls != 1 || len(t.session.frames) != 0 {
		return false
	}
	previous := t.session
	d.flags = 0
	if t.handle(block) != nil || len(previous.frames) != 1 {
		return false
	}
	if t.handle(capture{}) != nil || t.session != nil || previous.ctx.Err() == nil {
		return false
	}
	d.flags = wake
	for i := 0; i < 30; i++ {
		if t.handle(capture{statusFresh | stockIdle | experimentalSlot, nil}) != nil {
			return false
		}
	}
	return calls == 1
}
