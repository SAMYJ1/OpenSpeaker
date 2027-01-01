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

func matchedSystem() bool {
	b, err := os.ReadFile("/proc/cmdline")
	return err == nil && firstSlot(b) && staticMatch(readStatic)
}
func runTrial(ctx context.Context, dir string, check func() bool, collect func(context.Context, io.Writer) error) error {
	if !check() {
		return denied
	}
	p, cfg, err := config(dir, time.Now())
	if err != nil {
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
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	err := runTrial(ctx, grantRoot, matchedSystem, func(ctx context.Context, w io.Writer) error {
		if !matchedSystem() {
			return denied
		}
		edges, e := markerWatch(ctx, "/tmp/mipns")
		if e != nil {
			return e
		}
		// This preset deliberately excludes full player context and song metadata.
		return observe(ctx, w, edges, sampler(readMarkers, runQueryContext, false), trialLimit)
	})
	if err != nil {
		os.Exit(4)
	}
}
