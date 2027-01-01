//go:build !linux && oh2p_trial

package audio

import "os"

// A cross-built trial executable has no host-side mode.
// Main runs only the bounded diagnostic build.
func Main() { os.Exit(2) }
