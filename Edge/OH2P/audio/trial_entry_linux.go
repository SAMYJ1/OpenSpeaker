//go:build linux && oh2p_trial

package audio

import (
	"context"
	"io"
	"os"
	"os/signal"
	"runtime"
	"syscall"
	"time"
)

func (g *slotGuard) matchedSystem() bool {
	b, err := os.ReadFile("/proc/cmdline")
	if err != nil || len(b) == 0 {
		note(slotMissing)
		return false
	}
	if !slotWithEvidence(b, func(id string) bool { return g.confirm(id, readSlotField) }) {
		note(slotUnconfirmed)
		return false
	}
	note(slotOK)
	if !checkTrialFiles(readStatic) {
		note(profileMismatch)
		return false
	}
	note(profileOK)
	return true
}
func runTrial(ctx context.Context, dir string, check func() bool, collect func(context.Context, io.Writer) error) error {
	if !check() {
		return denied
	}
	permit, err := readGrant(dir)
	if err != nil {
		note(badGrant)
		return denied
	}
	note(grantOK)
	// Never hold the boot sequence. This check is in the service process,
	// not in the init script. No wall-clock updates and no connection retries.
	if err := awaitReady(ctx, permit, localReady); err != nil {
		return err
	}
	p, cfg, err := config(dir, time.Now())
	if err != nil {
		note(invalidIdentity)
		return denied
	}
	note(identityOK)
	note(checkingBeforeDial)
	if permit != p {
		note(credentialRecheckFailed)
		note(recheckFailed)
		return denied
	}
	if !check() || !localReady(p) {
		note(recheckFailed)
		return denied
	}
	return sendOnce(ctx, p, cfg, collect)
}

// Main runs only the bounded diagnostic build.
func Main() {
	if len(os.Args) != 2 || os.Args[1] != "--status-once" || runtime.GOARCH != "arm" {
		os.Exit(2)
	}
	// A build with no pairing data is dormant, even if invoked manually.
	if _, err := os.Lstat(grantRoot + "/permit.json"); err != nil {
		os.Exit(3)
	}
	history.save = writeCheckpoint
	note(entered)
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	guard := slotGuard{inspect: inspectDirectory}
	check := guard.matchedSystem
	err := runTrial(ctx, grantRoot, check, func(ctx context.Context, w io.Writer) error {
		note(checkingAfterTLS)
		if !check() {
			note(recheckFailed)
			return denied
		}
		edges, e := markerWatch(ctx, "/tmp/mipns")
		if e != nil {
			note(watchFailed)
			return e
		}
		// This preset deliberately excludes full player context and song metadata.
		note(observing)
		return observe(ctx, w, edges, sampler(readMarkers, runQueryContext, false), trialLimit)
	})
	if err != nil {
		if ctx.Err() != nil {
			note(cancelled)
		}
		os.Exit(4)
	}
}
