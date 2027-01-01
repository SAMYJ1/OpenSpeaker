//go:build !oh2p_trial

// Default diagnostic. No PCM, network connection, background service or writes.
package audio

import (
	"encoding/json"
	"fmt"
	"os"
	"runtime"
)

// Main runs the standard one-shot snapshot CLI.
func Main() {
	if len(os.Args) > 1 && os.Args[1] == "--check-system0" {
		if !checkImage(os.Args[1:]) {
			fmt.Fprintln(os.Stderr, "No match. On macOS supply a previously verified 40 MiB system0 file, its full SHA-256, and unsquashfs in PATH.")
			os.Exit(3)
		}
		return
	}
	if len(os.Args) != 2 || (os.Args[1] != "--local-snapshot" && os.Args[1] != "--local-snapshot-with-context") {
		fmt.Fprintln(os.Stderr, "No query made. OH2P 1.62.2 only. See README for opt-in snapshot modes.")
		os.Exit(2)
	}
	if runtime.GOOS != "linux" || runtime.GOARCH != "arm" {
		fmt.Fprintln(os.Stderr, "Requires an authorized OH2P Linux ARM runtime. No query made.")
		os.Exit(2)
	}
	s, ok := readOnce(func() bool { return staticMatch(readStatic) }, readMarkers, runQuery, os.Args[1] == "--local-snapshot-with-context")
	if !ok {
		fmt.Fprintln(os.Stderr, "Profile unavailable or not the expected OH2P 1.62.2 build. No service queried.")
		os.Exit(3)
	}
	if err := json.NewEncoder(os.Stdout).Encode(s); err != nil {
		os.Exit(4)
	}
}
