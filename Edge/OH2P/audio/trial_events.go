//go:build oh2p_trial

package audio

import (
	"context"
	"errors"
	"net"
	"sync"
	"syscall"
)

// The wire format never carries strings, raw error values, addresses,
// account information, audio activity or even absolute clock time.
type checkpoint uint8

const (
	entered          checkpoint = 3
	slotOK           checkpoint = 10
	slotMissing      checkpoint = 11
	slotUnconfirmed  checkpoint = 12
	slotConflict     checkpoint = 13
	mtdUnconfirmed   checkpoint = 14
	profileMismatch  checkpoint = 15
	profileOK        checkpoint = 16
	badGrant         checkpoint = 17
	grantOK          checkpoint = 18
	waitClock        checkpoint = 20
	tooLate          checkpoint = 21
	waitDirectory    checkpoint = 22
	waitAddress      checkpoint = 23
	waitSubnet       checkpoint = 24
	readyLocal       checkpoint = 25
	startupTimeout   checkpoint = 26
	timeChanged      checkpoint = 27
	recheckFailed    checkpoint = 28
	listFailed       checkpoint = 29
	invalidIdentity  checkpoint = 30
	identityOK       checkpoint = 31
	tcpStart         checkpoint = 32
	tcpRefused       checkpoint = 33
	tcpTimeout       checkpoint = 34
	tcpOther         checkpoint = 35
	tcpOK            checkpoint = 36
	tlsFailed        checkpoint = 37
	tlsOK            checkpoint = 38
	missingReady     checkpoint = 39
	hostReady        checkpoint = 40
	watchFailed      checkpoint = 41
	observing        checkpoint = 42
	sessionStopped   checkpoint = 43
	sessionComplete  checkpoint = 44
	expiredInSession checkpoint = 45
	cancelled        checkpoint = 46
	tcpUnreachable   checkpoint = 47
	clockReady       checkpoint = 48
)

type eventHistory struct {
	mu   sync.Mutex
	seen [64]bool
	save func(checkpoint)
}

var history eventHistory

func (h *eventHistory) mark(c checkpoint) {
	if c < entered || int(c) >= len(h.seen) {
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if !h.seen[c] && h.save != nil {
		h.seen[c] = true
		h.save(c)
	}
}

func note(c checkpoint) { history.mark(c) }

func networkFailure(err error) checkpoint {
	var ne net.Error
	switch {
	case errors.Is(err, context.Canceled):
		return cancelled
	case errors.Is(err, syscall.ECONNREFUSED):
		return tcpRefused
	case errors.Is(err, syscall.ENETUNREACH) || errors.Is(err, syscall.EHOSTUNREACH):
		return tcpUnreachable
	case errors.Is(err, context.DeadlineExceeded) || (errors.As(err, &ne) && ne.Timeout()):
		return tcpTimeout
	default:
		return tcpOther
	}
}
