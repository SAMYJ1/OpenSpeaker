//go:build linux && oh2p_trial && oh2p_voice && oh2p_home

package audio

import (
	"context"
	"crypto/tls"
	"net"
	"net/netip"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"

	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
)

// Discovery supplies only the candidate address of the owner's local
// service. The fixed port, both identities and protocol are selected here.
type homeStation struct {
	identity  *homeIdentity
	profile   func() bool
	stillSame func() bool
	local     func(grant) bool
	read      sampleFunc
}

func (s *homeStation) run(ctx context.Context) error {
	if !s.profile() {
		return denied
	}
	note(identityOK)
	note(homeWaiting)
	for ctx.Err() == nil {
		if e := s.discover(ctx); e != nil {
			note(sessionStopped)
		} else {
			note(sessionComplete)
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(1200 * time.Millisecond):
		}
	}
	return ctx.Err()
}
func (s *homeStation) discover(ctx context.Context) error {
	sock, e := net.ListenUDP("udp4", &net.UDPAddr{Port: homeDiscovery})
	if e != nil {
		return e
	}
	defer sock.Close()
	closeOnCancel := context.AfterFunc(ctx, func() { _ = sock.Close() })
	defer closeOnCancel()
	var buf [21]byte
	for ctx.Err() == nil {
		n, peer, err := sock.ReadFromUDPAddrPort(buf[:])
		if err != nil {
			return err
		}
		if !s.identity.matches(buf[:n], peer.Addr().String(), time.Now()) {
			continue
		}
		target := grant{Endpoint: netip.AddrPortFrom(peer.Addr(), homePort).String()}
		if !s.local(target) {
			continue
		}
		_ = sock.Close()
		return s.connect(ctx, target)
	}
	return ctx.Err()
}
func (s *homeStation) connect(parent context.Context, target grant) error {
	if !s.stillSame() || !s.local(target) {
		note(recheckFailed)
		return denied
	}
	note(readyLocal)
	note(tcpStart)
	ctx, stop := context.WithCancel(parent)
	defer stop()
	dial := net.Dialer{Timeout: 3 * time.Second, KeepAlive: 15 * time.Second}
	raw, e := dial.DialContext(ctx, "tcp4", target.Endpoint)
	if e != nil {
		note(networkFailure(e))
		return e
	}
	defer raw.Close()
	note(tcpOK)
	cancelClose := context.AfterFunc(ctx, func() { _ = raw.Close() })
	defer cancelClose()
	conn := tls.Client(raw, s.identity.config)
	if raw.SetDeadline(time.Now().Add(4*time.Second)) != nil || conn.HandshakeContext(ctx) != nil {
		note(tlsFailed)
		return denied
	}
	defer conn.Close()
	if conn.ConnectionState().NegotiatedProtocol != homeALPN || raw.SetDeadline(time.Time{}) != nil {
		return denied
	}
	note(tlsOK)
	if !s.stillSame() || !s.local(target) {
		note(recheckFailed)
		return denied
	}
	events, e := markerWatch(ctx, "/tmp/mipns")
	if e != nil {
		note(watchFailed)
		return e
	}
	samples := make(chan d.Sample, 2)
	veto := make(chan d.Reason, 32)
	go vetoLoop(ctx, veto, events)
	go boardLoop(ctx, samples, s.read)
	recheck := func() bool {
		m := readMarkers()
		return ctx.Err() == nil && m.Mute == missing && m.Wake != unknown && m.WakeOff == missing && m.SpeechOff == missing && s.stillSame() && s.local(target)
	}
	note(homeOnline)
	return d.RunHome(ctx, conn, d.Sensors{Edges: veto, Samples: samples, Recheck: recheck})
}

func HomeVoice() int {
	if runtime.GOARCH != "arm" || len(os.Args) != 2 || os.Args[1] != "--home" {
		return 2
	}
	if _, err := os.Lstat(grantRoot + "/permit.json"); err != nil {
		return 3
	}
	history.save = writeCheckpoint
	note(entered)
	g := &slotGuard{inspect: inspectDirectory}
	id, e := openHome(grantRoot)
	if e != nil {
		note(invalidIdentity)
		return 4
	}
	s := homeStation{identity: id, profile: func() bool {
		if !g.matchedSystem() {
			return false
		}
		if !voiceFiles(readStatic) {
			note(voiceProfileMismatch)
			return false
		}
		note(voiceVerified)
		if !maintenanceOnly(readStatic) {
			note(homePolicyConflict)
			return false
		}
		note(homePolicyOK)
		return true
	}, stillSame: g.fastIdentity, local: localReady, read: sampler(readMarkers, runQueryContext, false)}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	if s.run(ctx) != nil && ctx.Err() == nil {
		return 4
	}
	return 0
}
