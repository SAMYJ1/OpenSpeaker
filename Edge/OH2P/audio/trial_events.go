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
	entered                  checkpoint = 3
	slotChecking             checkpoint = 4
	rootNamed                checkpoint = 5
	rootNumeric              checkpoint = 6
	rootAlias                checkpoint = 7
	rootOmitted              checkpoint = 8
	rootUnsupported          checkpoint = 9
	slotOK                   checkpoint = 10
	slotMissing              checkpoint = 11
	slotUnconfirmed          checkpoint = 12
	slotConflict             checkpoint = 13
	mtdUnconfirmed           checkpoint = 14
	profileMismatch          checkpoint = 15
	profileOK                checkpoint = 16
	badGrant                 checkpoint = 17
	grantOK                  checkpoint = 18
	ubiUnsupported           checkpoint = 19
	waitClock                checkpoint = 20
	tooLate                  checkpoint = 21
	waitDirectory            checkpoint = 22
	waitAddress              checkpoint = 23
	waitSubnet               checkpoint = 24
	readyLocal               checkpoint = 25
	startupTimeout           checkpoint = 26
	timeChanged              checkpoint = 27
	recheckFailed            checkpoint = 28
	listFailed               checkpoint = 29
	invalidIdentity          checkpoint = 30
	identityOK               checkpoint = 31
	tcpStart                 checkpoint = 32
	tcpRefused               checkpoint = 33
	tcpTimeout               checkpoint = 34
	tcpOther                 checkpoint = 35
	tcpOK                    checkpoint = 36
	tlsFailed                checkpoint = 37
	tlsOK                    checkpoint = 38
	missingReady             checkpoint = 39
	hostReady                checkpoint = 40
	watchFailed              checkpoint = 41
	observing                checkpoint = 42
	sessionStopped           checkpoint = 43
	sessionComplete          checkpoint = 44
	expiredInSession         checkpoint = 45
	cancelled                checkpoint = 46
	tcpUnreachable           checkpoint = 47
	clockReady               checkpoint = 48
	invalidBootText          checkpoint = 49
	mountUnavailable         checkpoint = 50
	mountAmbiguous           checkpoint = 51
	mountNotImmutable        checkpoint = 52
	mountDeviceConflict      checkpoint = 53
	tableUnavailable         checkpoint = 54
	tableAmbiguous           checkpoint = 55
	tableWrongSystem         checkpoint = 56
	partitionWrongSize       checkpoint = 57
	sysUnavailable           checkpoint = 58
	sysWrongSystem           checkpoint = 59
	sysWrongDevice           checkpoint = 60
	overlayConfirmed         checkpoint = 61
	directConfirmed          checkpoint = 62
	slotChanged              checkpoint = 63
	mountAudit               checkpoint = 64
	inspectRoot              checkpoint = 65
	inspectROM               checkpoint = 66
	overlayRootSeen          checkpoint = 67
	bootstrapLayer           checkpoint = 68
	tempPivot                checkpoint = 69
	mountedSubtree           checkpoint = 70
	rootfsSeen               checkpoint = 71
	memoryFSSeen             checkpoint = 72
	ubiFSSeen                checkpoint = 73
	extFSSeen                checkpoint = 74
	otherOverlaySeen         checkpoint = 75
	otherFSSeen              checkpoint = 76
	mountWritable            checkpoint = 77
	mountFlagsInvalid        checkpoint = 78
	superWritable            checkpoint = 79
	superFlagsInvalid        checkpoint = 80
	layerUnsupported         checkpoint = 81
	stackAmbiguous           checkpoint = 82
	descriptorUnavailable    checkpoint = 83
	descriptorMountMismatch  checkpoint = 84
	descriptorFSMismatch     checkpoint = 85
	descriptorDeviceMismatch checkpoint = 86
	descriptorNotReadOnly    checkpoint = 87
	descriptorConfirmed      checkpoint = 88
	directoryUnavailable     checkpoint = 89
	squashFSSeen             checkpoint = 90
	mountReadOnly            checkpoint = 91
	superReadOnly            checkpoint = 92
	volumeRoot               checkpoint = 93
	checkingEffective        checkpoint = 94
	mixedUnsupported         checkpoint = 95
	summaryUnavailable       checkpoint = 96
	summaryAmbiguous         checkpoint = 97
	summaryWrongSource       checkpoint = 98
	summaryNotReadOnly       checkpoint = 99
	summaryReadOnly          checkpoint = 100
	descriptorROFlag         checkpoint = 101
	descriptorNoROFlag       checkpoint = 102
	accessWritable           checkpoint = 103
	accessUnconfirmed        checkpoint = 104
	accessReadOnly           checkpoint = 105
	effectiveConfirmed       checkpoint = 106
	mountNumberReady         checkpoint = 107
	mountMajorUnsupported    checkpoint = 108
	mountSourceUnexpected    checkpoint = 109
	tableOK                  checkpoint = 110
	sysOK                    checkpoint = 111
	checkingBeforeDial       checkpoint = 112
	checkingAfterTLS         checkpoint = 113
	releaseMismatch          checkpoint = 114
	targetMismatch           checkpoint = 115
	profileReadFailed        checkpoint = 116
	profileHashMismatch      checkpoint = 117
	statusDirNotDirectory    checkpoint = 118
	permitUnavailable        checkpoint = 119
	permitMalformed          checkpoint = 120
	localPairInvalid         checkpoint = 121
	localPairMismatch        checkpoint = 122
	issuerMissing            checkpoint = 123
	peerPinInvalid           checkpoint = 124
	handshakeTimeout         checkpoint = 125
	certificateFailed        checkpoint = 126
	negotiatedMismatch       checkpoint = 127
	watchInitFailed          checkpoint = 128
	watchBindFailed          checkpoint = 129
	markerStreamLost         checkpoint = 130
	noSamplesSeen            checkpoint = 131
	statusIncomplete         checkpoint = 132
	credentialRecheckFailed  checkpoint = 133
	voiceProfileMismatch     checkpoint = 134
	voiceVerified            checkpoint = 135
	voiceLink                checkpoint = 136
	voiceDenied              checkpoint = 137
	voiceComplete            checkpoint = 138
	renewIdle                checkpoint = 139
	renewInvalid             checkpoint = 140
	inviteUnavailable        checkpoint = 141
	inviteAccepted           checkpoint = 142
	renewOnline              checkpoint = 143
	renewStopped             checkpoint = 144
	renewDone                checkpoint = 145
	renewReturned            checkpoint = 146
	renewNotConfirmed        checkpoint = 147
	renewWait                checkpoint = 148
	renewNoMatch             checkpoint = 149
	renewAlreadySeen         checkpoint = 150
	homePolicyOK             checkpoint = 151
	homePolicyConflict       checkpoint = 152
	homeWaiting              checkpoint = 153
	homeOnline               checkpoint = 154
)

type eventHistory struct {
	mu      sync.Mutex
	seen    [homeOnline + 1]bool
	written int
	save    func(checkpoint)
}

var history eventHistory

func (h *eventHistory) mark(c checkpoint) {
	if c < entered || int(c) >= len(h.seen) {
		return
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	// Codes and history length are independent. The two start events come from C.
	if h.written < 62 && !h.seen[c] && h.save != nil {
		h.written++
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
