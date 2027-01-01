//go:build oh2p_trial && oh2p_voice

package audio

import "testing"

func TestVoiceProfileNeedsAllPins(t *testing.T) {
	if voiceFiles(func(_ string, _ int64) []byte { return nil }) {
		t.Fatal("no evidence")
	}
	if voiceFiles(func(_ string, _ int64) []byte { return []byte("other firmware") }) {
		t.Fatal("unknown route, worker or ALSA runtime")
	}
}
