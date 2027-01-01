//go:build oh2p_trial

package audio

import (
	"context"
	"errors"
	"reflect"
	"syscall"
	"testing"
	"time"
)

func TestBeforeNetworkIsDiagnosable(t *testing.T) {
	var got []checkpoint
	history.save = func(c checkpoint) { got = append(got, c) }
	defer func() { history.save = nil; history.seen = [64]bool{} }()
	g := grant{"10.0.0.9:48527", 1740000000, 1740000900}
	r := readiness{}
	for _, v := range []int64{0, 1, 3, 1740000001, 1740000002, 1740000003, 1740000901} {
		_, _ = r.poll(g, time.Unix(v, 0), func(grant) bool { return true })
	}
	if !reflect.DeepEqual(got, []checkpoint{waitClock, clockReady, readyLocal, tooLate}) {
		t.Fatalf("observations indistinguishable: %v", got)
	}
}
func TestDistinctDialResults(t *testing.T) {
	for err, want := range map[error]checkpoint{context.Canceled: cancelled, context.DeadlineExceeded: tcpTimeout, syscall.ECONNREFUSED: tcpRefused, syscall.ENETUNREACH: tcpUnreachable, errors.New("private data"): tcpOther} {
		if networkFailure(err) != want {
			t.Error("wrong redacted reason")
		}
	}
}
func TestBoundedWaitLog(t *testing.T) {
	var records []checkpoint
	log := eventHistory{save: func(v checkpoint) { records = append(records, v) }}
	for i := 0; i < 320; i++ {
		log.mark(waitClock)
		log.mark(waitAddress)
	}
	log.mark(checkpoint(255))
	if !reflect.DeepEqual(records, []checkpoint{waitClock, waitAddress}) {
		t.Fatal("unbounded trace")
	}
}
