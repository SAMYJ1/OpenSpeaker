//go:build oh2p_trial

package main

import (
	"os"

	"github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/audio"
)

// Only the explicit diagnostic build shares a binary. The two modes are
// mutually exclusive. Never start the keyword worker on a status request.
func main() {
	if len(os.Args) > 1 && os.Args[1] == "--status-once" {
		audio.Main()
		return
	}
	runAudioCLI()
}
