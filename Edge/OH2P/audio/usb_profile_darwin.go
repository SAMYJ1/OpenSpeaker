//go:build darwin

package audio

import (
	"crypto/sha256"
	"fmt"
)

// These scripts belong to the stock OH2P release profile. Only use the
// interpretation below after staticMatch has verified the release channel.
// The image contains adbd and the audio-only path shares a generic log
// message with another configuration. Neither proves ADB is running.
var usbScripts = []struct{ path, digest string }{
	{"/etc/init.d/adbd", "d8d0b683d388aff6f0fa1a3c2bd9f0213ffa0e7d03896efb535d1bd32a0f8dfc"},
	{"/bin/setusbconfig", "0cc0ec678ba19fde8391aa5e99047d5ac7877ce7b0cc9470360d93951fb5ae23"},
	{"/etc/init.d/usb", "764fdede9a72ed3176d30270998c57107d9b16e9286e8d0d2f72742871ff5a1a"},
}

type usbProfile struct {
	NormalStartup          string `json:"normal_startup"`
	Restart                string `json:"usb_service_restart"`
	Matched                bool   `json:"startup_scripts_matched"`
	LiveEnumerated         bool   `json:"live_enumerated"`
	ProgramChannelVerified bool   `json:"program_channel_verified"`
}

func inspectReleaseUSB(load func(string, int64) []byte) usbProfile {
	result := usbProfile{NormalStartup: "unknown", Restart: "unknown"}
	for _, s := range usbScripts {
		b := load(s.path, 65536)
		if len(b) == 0 || fmt.Sprintf("%x", sha256.Sum256(b)) != s.digest {
			return result
		}
	}
	result.Matched = true
	result.NormalStartup = "uac2_audio_only"
	result.Restart = "uac2_audio_only"
	return result
}
