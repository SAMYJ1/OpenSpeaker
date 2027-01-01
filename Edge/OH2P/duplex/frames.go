package duplex

import (
	"encoding/binary"
	"errors"
	"time"
)

const (
	Measurement = 18 + PCM16
	MaxFrameAge = 80 * time.Millisecond
)

var ErrSilent = errors.New("selected microphone has no signal")

type Meter struct {
	Peak                              [4]uint16
	Captured, Sent, Rendered, Overlap uint32
	voiced                            [3]uint32
	zeros                             uint32
}

// The probe contains only four peak measurements, never raw microphone bytes.
// Values are 16-bit magnitudes including abs(-32768). A sustained absence
// of samples closes the link even when the mute bit still reports open.
func (m *Meter) Accept(f []byte, mic byte, mode Mode, age time.Duration) ([]byte, error) {
	if len(f) != Measurement || f[0] != 'D' || f[1] > 1 || mic >= 3 || mode < Probe || mode > Listen || age < 0 || age > MaxFrameAge || binary.LittleEndian.Uint64(f[10:]) == 0 {
		return nil, ErrProtocol
	}
	pcm := f[18:]
	if mode == Probe {
		for _, b := range pcm {
			if b != 0 {
				return nil, ErrProtocol
			}
		}
	}
	for i := range 4 {
		level := binary.LittleEndian.Uint16(f[2+2*i:])
		if level > 32768 {
			return nil, ErrProtocol
		}
		m.Peak[i] = max(m.Peak[i], level)
		if i < 3 && level > 8 {
			m.voiced[i]++
		}
		if mode != Probe && i == int(mic) {
			if level == 0 {
				m.zeros++
			} else {
				m.zeros = 0
			}
			if (m.Peak[i] > 0 && m.zeros >= 13) || m.zeros >= 75 {
				return nil, ErrSilent
			}
		}
	}
	m.Captured++
	if f[1] != 0 {
		m.Overlap++
	}
	if mode == Probe {
		return nil, nil
	}
	return pcm, nil
}
func (m *Meter) Mask() byte {
	var mask byte
	for i, n := range m.voiced {
		if m.Captured >= 60 && n >= 5 && m.Peak[i] >= 32 {
			mask |= 1 << i
		}
	}
	return mask
}

// The local wake detector can use limited boost on quiet arrays. Transmitted
// samples are never amplified. Do not normalize from the playback reference.
func Boost(peak uint16) int {
	if peak < 32 {
		return 1
	}
	return max(1, min(16, 6000/int(peak)))
}
func KeywordInput(p []byte, gain int) []byte {
	if len(p) != PCM16 || gain < 1 || gain > 16 {
		return nil
	}
	out := make([]byte, PCM16+1)
	out[0] = 1
	for i := 0; i < PCM16; i += 2 {
		v := int(int16(binary.LittleEndian.Uint16(p[i:]))) * gain
		binary.LittleEndian.PutUint16(out[i+1:], uint16(max(-32768, min(32767, v))))
	}
	return out
}
