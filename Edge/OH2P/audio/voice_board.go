//go:build oh2p_trial && oh2p_voice

package audio

import (
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"math"
	"time"
)

// Consider a stale wake file only as history. A new write is handled as
// its own priority edge. Neither a neutral LED nor 4 s of quiet arms PCM.
func voiceSample(at time.Time, r reading) d.Sample {
	v := d.Sample{At: at, Facts: d.Facts{Mic: r.Mic, Marker: r.Mark, LED: r.Led, Changed: r.Changed, Busy: r.Busy, Inhibit: r.Stop, ReadMS: r.Window}}
	switch {
	case r.Mic == 1 || r.Mark == 1 || r.Led == 7:
		v.Invalid = d.Muted
	case r.Mic != 0 || r.Mark != 0 || r.Wake < 0 || r.Led < 0 || r.Window < 0 || r.Window > 450 || r.Stop || r.Changed:
		v.Invalid = d.Unknown
	case r.Busy || r.Led != 0 || r.TTS == 1 || r.Alarm == 1:
		v.Invalid = d.Native
	case r.Media <= 0 || r.Media > 255 || r.Left != r.Media || r.Right != r.Media:
		v.Invalid = d.Level
	default:
		gain := uint16(32768 * math.Pow(10, (-51+51*float64(r.Media)/255)/20))
		v.Board = d.Board{Microphone: true, NativeQuiet: true, Volume: true, Gain: gain}
	}
	// Verified immutable profile and route are supplied only by the Linux
	// source after the same slot, alias and worker proofs as at admission.
	return v
}
