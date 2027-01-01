//go:build linux && oh2p_trial && oh2p_voice && oh2p_renew

package audio

import (
	"context"
	"crypto/sha256"
	"crypto/tls"
	"net"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
)

const inviteListenLimit = 90 * time.Second

// The control loop is separated from the fixed production board source so
// the actual ARM program logic can also be tested with a virtual sound card.
type supervisor struct {
	identity  *enrolment
	profile   func() bool
	stillSame func() bool
	local     func(grant) bool
	read      sampleFunc
	used      issued
}

func (c *supervisor) muted(ctx context.Context) bool {
	if readMarkers().Mute != present {
		return false
	}
	q, cancel := context.WithTimeout(ctx, 430*time.Millisecond)
	defer cancel()
	s := voiceSample(time.Now(), c.read(q, 0))
	return q.Err() == nil && s.Facts.Closed() && readMarkers().Mute == present
}

func (c *supervisor) consent(parent context.Context) bool {
	wait, stop := context.WithTimeout(parent, 4*time.Second)
	defer stop()
	var w consent
	for wait.Err() == nil && readMarkers().Mute == present {
		ok := c.muted(wait)
		if w.observe(readMarkers().Mute, ok) {
			return wait.Err() == nil
		}
		if w.cancelled {
			return false
		}
		select {
		case <-wait.Done():
			return false
		case <-time.After(350 * time.Millisecond):
		}
	}
	return false
}

func (c *supervisor) listen(parent context.Context, host net.IP) error {
	// Silence and a missing file cannot start pairing. Require two independent
	// observations of the marker, vendor microphone report and mute LED.
	ctx, cancel := context.WithTimeout(parent, inviteListenLimit)
	defer cancel()
	if !c.profile() {
		note(recheckFailed)
		return denied
	}
	if !c.consent(ctx) {
		note(renewNotConfirmed)
		return denied
	}
	socket, err := net.ListenUDP("udp4", &net.UDPAddr{IP: host, Port: invitationPort})
	if err != nil {
		note(inviteUnavailable)
		return denied
	}
	defer socket.Close()
	note(renewWait)
	var buffer [1030]byte
	next := time.Time{}
	for ctx.Err() == nil && readMarkers().Mute == present {
		if socket.SetReadDeadline(time.Now().Add(360*time.Millisecond)) != nil {
			return denied
		}
		n, peer, e := socket.ReadFromUDPAddrPort(buffer[:])
		if e != nil {
			if ne, ok := e.(net.Error); ok && ne.Timeout() {
				continue
			}
			return denied
		}
		now := time.Now()
		if n > 1028 || n < 128 || !peer.Addr().Is4() || !peer.Addr().IsPrivate() || string(buffer[:4]) != invitePrefix {
			continue
		}
		if now.Before(next) {
			select {
			case <-ctx.Done():
				return ctx.Err()
			case <-time.After(40 * time.Millisecond):
			}
			continue
		}
		next = now.Add(100 * time.Millisecond)
		p, cfg, accepted := c.identity.accept(buffer[:n], peer.Addr().String(), now)
		if !accepted || !c.local(p) {
			continue
		}
		id := sha256.Sum256(buffer[:n])
		if !c.used.claim(id, now, time.Unix(p.Until, 0)) {
			note(renewAlreadySeen)
			continue
		}
		if !c.muted(ctx) || !c.stillSame() {
			note(recheckFailed)
			return denied
		}
		note(inviteAccepted)
		_ = socket.Close()
		if ctx.Err() != nil {
			return denied
		}
		cancel()
		return c.serve(parent, p, cfg)
	}
	note(renewNoMatch)
	return denied
}

func (c *supervisor) serve(parent context.Context, p grant, cfg *tls.Config) error {
	now := time.Now()
	if cfg == nil || !p.valid(now) || !c.local(p) || !c.stillSame() || readMarkers().Mute != present {
		return denied
	}
	ctx, cancel := context.WithTimeout(parent, min(5*time.Minute, time.Unix(p.Until, 0).Sub(now)))
	defer cancel()
	note(tcpStart)
	dl := net.Dialer{Timeout: 3 * time.Second}
	raw, e := dl.DialContext(ctx, "tcp4", p.Endpoint)
	if e != nil {
		note(networkFailure(e))
		return denied
	}
	defer raw.Close()
	note(tcpOK)
	onCancel := context.AfterFunc(ctx, func() { _ = raw.Close() })
	defer onCancel()
	conn := tls.Client(raw, cfg)
	if conn.SetDeadline(time.Now().Add(3*time.Second)) != nil || conn.HandshakeContext(ctx) != nil {
		note(tlsFailed)
		return denied
	}
	defer conn.Close()
	note(tlsOK)
	if conn.ConnectionState().NegotiatedProtocol != renewalProtocol || conn.SetDeadline(time.Time{}) != nil {
		return denied
	}
	note(checkingAfterTLS)
	if !p.active(time.Now()) || !c.profile() || !c.local(p) || !c.muted(ctx) {
		note(recheckFailed)
		return denied
	}
	events, err := markerWatch(ctx, "/tmp/mipns")
	if err != nil {
		note(watchFailed)
		return err
	}
	// Recheck the initial state after installing the watch to cover the gap.
	if readMarkers().Mute != present {
		return denied
	}
	samples := make(chan d.Sample, 2)
	edges := make(chan d.Reason, 32)
	go vetoLoop(ctx, edges, events)
	go boardLoop(ctx, samples, c.read)
	go func() {
		tick := time.NewTicker(100 * time.Millisecond)
		defer tick.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				if !p.active(time.Now()) {
					note(expiredInSession)
					cancel()
					return
				}
			}
		}
	}()
	recheck := func() bool {
		m := readMarkers()
		return ctx.Err() == nil && p.active(time.Now()) && c.local(p) && m.Mute == missing && m.Wake != unknown && m.WakeOff == missing && m.SpeechOff == missing && c.stillSame()
	}
	note(renewOnline)
	return d.Run(ctx, conn, d.Sensors{Independent: true, Edges: edges, Samples: samples, Recheck: recheck})
}

func (c *supervisor) run(ctx context.Context) error {
	if !c.profile() {
		note(profileMismatch)
		return denied
	}
	note(renewIdle)
	tick := time.NewTicker(350 * time.Millisecond)
	defer tick.Stop()
	w := mutedWindow{}
	for {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
			now := time.Now()
			if !w.poll(now, readMarkers().Mute) {
				continue
			}
			if now.Before(c.identity.root.NotBefore) {
				note(waitClock)
				continue
			}
			if !now.Before(c.identity.root.NotAfter) {
				note(renewInvalid)
				continue
			}
			// End each attempt with no active handles or retained PCM, regardless of
			// handshake, timeout, cancellation or normal completion. No auto-arm.
			if e := c.listen(ctx, nil); e != nil {
				note(renewStopped)
			} else {
				note(renewDone)
			}
			w = mutedWindow{}
			note(renewReturned)
		}
	}
}

func RenewableVoice() int {
	if runtime.GOARCH != "arm" || len(os.Args) != 2 || os.Args[1] != "--owner-pilot" {
		return 2
	}
	if _, err := os.Lstat(grantRoot + "/permit.json"); err != nil {
		return 3
	}
	history.save = writeCheckpoint
	note(entered)
	g := &slotGuard{inspect: inspectDirectory}
	profileOK := func() bool {
		if !g.matchedSystem() {
			return false
		}
		if !voiceFiles(readStatic) {
			note(voiceProfileMismatch)
			return false
		}
		note(voiceVerified)
		return true
	}
	if !profileOK() {
		return 4
	}
	identity, e := loadEnrolment(grantRoot)
	if e != nil {
		note(renewInvalid)
		return 4
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	v := &supervisor{identity: identity, profile: profileOK, stillSame: g.fastIdentity, local: localReady, read: sampler(readMarkers, runQueryContext, false)}
	if v.run(ctx) != nil && ctx.Err() == nil {
		return 4
	}
	return 0
}
