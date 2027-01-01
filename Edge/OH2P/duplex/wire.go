package duplex

import (
	"encoding/binary"
	"errors"
	"io"
)

const (
	Protocol    = "openspeaker-oh2p/6"
	PCM16       = 640
	PCM48       = 1920
	StatusBytes = 32
)

var ErrProtocol = errors.New("invalid RC6 voice packet")

// No text, remote paths, codecs or arbitrary control operations. Each frame
// belongs to a single offer and the sequence never resets within the TLS link.
type Packet struct {
	Kind  byte
	Epoch uint32
	Data  []byte
}
type Encoder struct {
	ToDevice bool
	seq      uint32
	daily    bool
}
type Decoder struct {
	ToDevice bool
	seq      uint32
	daily    bool
}

func size(k byte, toDevice bool) int {
	if toDevice {
		switch k {
		case 'B':
			return 2 + AliasSize
		case 'A':
			return 2
		case 'W':
			return PCM48
		case 'F', 'H', 'X', 'Q':
			return 0
		}
	} else {
		switch k {
		case 'T':
			return StatusBytes + EvidenceBytes
		case 'S':
			return StatusBytes
		case 'P':
			return PCM16
		case 'U':
			return 0
		}
	}
	return -1
}
func valid(p Packet, toDevice bool) bool {
	if len(p.Data) != size(p.Kind, toDevice) || p.Epoch == 0 && p.Kind != 'Q' && p.Kind != 'H' {
		return false
	}
	if p.Kind == 'A' || p.Kind == 'B' {
		mode := Mode(p.Data[0])
		if mode < Probe || mode > Listen || p.Data[1] > 2 {
			return false
		}
		if p.Kind == 'B' {
			return mode != Probe && validAlias(p.Data[2:])
		}
	}
	return true
}
func (d *Decoder) Read(r io.Reader) (Packet, error) {
	var b [11]byte
	if _, err := io.ReadFull(r, b[:]); err != nil {
		return Packet{}, err
	}
	n := int(binary.BigEndian.Uint16(b[9:]))
	if size(b[0], d.ToDevice) != n || (!d.daily && d.seq >= 65536) || d.seq == ^uint32(0) || binary.BigEndian.Uint32(b[1:5]) != d.seq {
		return Packet{}, ErrProtocol
	}
	p := Packet{b[0], binary.BigEndian.Uint32(b[5:9]), make([]byte, n)}
	if _, err := io.ReadFull(r, p.Data); err != nil {
		return Packet{}, err
	}
	if !valid(p, d.ToDevice) {
		return Packet{}, ErrProtocol
	}
	d.seq++
	return p, nil
}
func (e *Encoder) Write(w io.Writer, p Packet) error {
	if (!e.daily && e.seq >= 65536) || e.seq == ^uint32(0) || !valid(p, e.ToDevice) {
		return ErrProtocol
	}
	b := make([]byte, 11+len(p.Data))
	b[0] = p.Kind
	binary.BigEndian.PutUint32(b[1:], e.seq)
	binary.BigEndian.PutUint32(b[5:], p.Epoch)
	binary.BigEndian.PutUint16(b[9:], uint16(len(p.Data)))
	copy(b[11:], p.Data)
	n, err := w.Write(b)
	if err != nil {
		return err
	}
	if n != len(b) {
		return io.ErrShortWrite
	}
	e.seq++
	return nil
}
