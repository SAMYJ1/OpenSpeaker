//go:build linux && oh2p_trial && oh2p_voice

package audio

import (
	"context"
	"crypto/tls"
	"net"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
)

func (g *slotGuard) fastIdentity() bool {
	b := readSlotField("/proc/cmdline")
	return b != "" && slotWithEvidence([]byte(b), func(id string) bool { return g.confirm(id, readSlotField) })
}

func boardLoop(ctx context.Context, out chan<- d.Sample, read sampleFunc) {
	defer close(out)
	tick := time.NewTicker(300 * time.Millisecond)
	defer tick.Stop()
	for {
		at := time.Now()
		// All four queries on each tick. No song metadata or player-context query.
		q, stop := context.WithTimeout(ctx, 430*time.Millisecond)
		r := read(q, 0)
		stop()
		b := voiceSample(at, r)
		b.Board.Profile = true
		b.Board.Shared = true
		select {
		case <-ctx.Done():
			return
		case out <- b:
		default:
			return
		}
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
	}
}
func vetoLoop(ctx context.Context, out chan<- d.Reason, events <-chan indicator) {
	defer close(out)
	for {
		select {
		case <-ctx.Done():
			return
		case event, ok := <-events:
			if !ok {
				return
			}
			var r d.Reason
			switch event {
			case micStop:
				r = d.Muted
			case micChanged:
				r = d.Restored
			case factoryWake:
				r = d.Native
			case voicePolicy:
				r = d.Unknown
			default:
				return
			}
			select {
			case out <- r:
			case <-ctx.Done():
				return
			default:
				return
			}
		}
	}
}

// One already authenticated operator, explicit arm on the Mac for each phase.
// No incoming listener, automatic resume, shell, transfer of names or file paths.
func supervise(ctx context.Context, conn net.Conn, permit grant, g *slotGuard) error {
	if !g.matchedSystem() || !voiceFiles(readStatic) || !localReady(permit) {
		note(recheckFailed)
		return denied
	}
	note(checkingAfterTLS)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	watch, err := markerWatch(ctx, "/tmp/mipns")
	if err != nil {
		note(watchFailed)
		return err
	}
	samples := make(chan d.Sample, 2)
	veto := make(chan d.Reason, 32)
	go vetoLoop(ctx, veto, watch)
	go boardLoop(ctx, samples, sampler(readMarkers, runQueryContext, false))
	// The immutable direct root and the mount identity remain invariant.
	// At every arm recheck them and verify no local inhibit is set.
	guard := func() bool {
		m := readMarkers()
		return permit.active(time.Now()) && localReady(permit) && m.Mute == missing && m.WakeOff == missing && m.SpeechOff == missing && m.Wake != unknown && g.fastIdentity()
	}
	note(voiceLink)
	return d.Run(ctx, conn, d.Sensors{Samples: samples, Edges: veto, Recheck: guard})
}

func voiceLinkOnce(parent context.Context, p grant, cfg *tls.Config, g *slotGuard) error {
	at := time.Now()
	if cfg == nil || !p.valid(at) {
		note(tooLate)
		return denied
	}
	ctx, cancel := context.WithTimeout(parent, min(5*time.Minute, time.Unix(p.Until, 0).Sub(at)))
	defer cancel()
	note(tcpStart)
	dial := net.Dialer{Timeout: 3 * time.Second}
	raw, e := dial.DialContext(ctx, "tcp4", p.Endpoint)
	if e != nil {
		note(networkFailure(e))
		return denied
	}
	defer raw.Close()
	note(tcpOK)
	stop := context.AfterFunc(ctx, func() { _ = raw.Close() })
	defer stop()
	conn := tls.Client(raw, cfg)
	if conn.SetDeadline(time.Now().Add(3*time.Second)) != nil || conn.HandshakeContext(ctx) != nil {
		note(tlsFailed)
		return denied
	}
	defer conn.Close()
	note(tlsOK)
	if conn.ConnectionState().NegotiatedProtocol != d.Protocol || conn.SetDeadline(time.Time{}) != nil {
		return denied
	}
	note(hostReady)
	go func() {
		every := time.NewTicker(100 * time.Millisecond)
		defer every.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-every.C:
				if !p.active(time.Now()) {
					note(expiredInSession)
					cancel()
					return
				}
			}
		}
	}()
	if e := supervise(ctx, conn, p, g); e != nil {
		note(voiceDenied)
		return e
	}
	note(voiceComplete)
	return nil
}

func SupervisedVoice() int {
	if runtime.GOARCH != "arm" || len(os.Args) != 2 || os.Args[1] != "--voice-check-once" {
		return 2
	}
	if _, err := os.Lstat(grantRoot + "/permit.json"); err != nil {
		return 3
	}
	history.save = writeCheckpoint
	note(entered)
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	defer func() {
		if ctx.Err() != nil {
			note(cancelled)
		}
	}()
	g := &slotGuard{inspect: inspectDirectory}
	if !g.matchedSystem() {
		return 4
	}
	if !voiceFiles(readStatic) {
		note(voiceProfileMismatch)
		return 4
	}
	note(voiceVerified)
	p, err := readGrant(grantRoot)
	if err != nil {
		note(badGrant)
		return 4
	}
	note(grantOK)
	if awaitReady(ctx, p, localReady) != nil {
		return 4
	}
	verified, cfg, e := configFor(grantRoot, time.Now(), d.Protocol)
	if e != nil || p != verified {
		note(invalidIdentity)
		return 4
	}
	note(identityOK)
	note(checkingBeforeDial)
	if !g.matchedSystem() || !localReady(p) {
		note(recheckFailed)
		return 4
	}
	if voiceLinkOnce(ctx, p, cfg, g) != nil {
		return 4
	}
	return 0
}
