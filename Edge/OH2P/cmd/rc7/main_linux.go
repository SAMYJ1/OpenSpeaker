//go:build linux && oh2p_trial && oh2p_voice && oh2p_renew

package main

import (
	"github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/audio"
	"os"
)

func main() { os.Exit(audio.RenewableVoice()) }
