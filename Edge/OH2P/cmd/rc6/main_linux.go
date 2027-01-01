//go:build linux && oh2p_trial && oh2p_voice

// RC6 only. It is separate from the snapshot and numeric-only RC5 entrypoints.
package main

import (
	"github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/audio"
	"os"
)

func main() { os.Exit(audio.SupervisedVoice()) }
