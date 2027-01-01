//go:build oh2p_trial && oh2p_voice

package audio

import (
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"testing"
	"time"
)

func TestVoiceBoard(t *testing.T) {
	neutral := reading{Mic: 0, Mark: 0, Wake: 1, Media: 100, Left: 100, Right: 100, Led: 0, Window: 58, TTS: -1, Alarm: -1}
	now := time.Unix(1000, 0)
	s := voiceSample(now, neutral)
	if s.Invalid != d.Settling || !s.Board.Microphone || !s.Board.NativeQuiet || !s.Board.Volume || s.Board.Gain == 0 || s.Board.Gain > 1200 {
		t.Fatal(s)
	}
	for _, k := range []string{"stale", "unknown", "mute", "led", "busy", "changed", "fault", "duck", "zero", "volume", "inhibit"} {
		r := neutral
		switch k {
		case "stale":
			r.Window = 950
		case "unknown":
			r.Mark = -1
		case "mute":
			r.Mic = 1
			r.Mark = 1
			r.Led = 7
			r.Busy = true
			r.Stop = true
		case "led":
			r.Led = 41
		case "busy":
			r.Busy = true
		case "changed":
			r.Changed = true
		case "fault":
			r.Wake = -1
		case "zero":
			r.Left = 0
			r.Right = 0
			r.Media = 0
		case "duck":
			r.Left--
		case "volume":
			r.Media = -1
		case "inhibit":
			r.Stop = true
		}
		if got := voiceSample(now, r); got.Invalid == d.Settling || k == "mute" && got.Invalid != d.Muted {
			t.Fatalf("%s: %+v", k, got)
		}
	}
}
