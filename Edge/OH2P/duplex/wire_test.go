package duplex_test

import (
	"bytes"
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"testing"
)

func TestVoiceLinkContract(t *testing.T) {
	// H, sequence=0, offer 3, empty payload. The same bytes must never arm.
	b := []byte{'H', 0, 0, 0, 0, 0, 0, 0, 3, 0, 0}
	var buf bytes.Buffer
	enc := d.Encoder{ToDevice: true}
	if enc.Write(&buf, d.Packet{Kind: 'H', Epoch: 3}) != nil || !bytes.Equal(b, buf.Bytes()) {
		t.Fatal("heartbeat shape")
	}
	dec := d.Decoder{ToDevice: true}
	if p, e := dec.Read(&buf); e != nil || p.Kind != 'H' || p.Epoch != 3 {
		t.Fatal("heartbeat read", e)
	}
	if _, e := dec.Read(bytes.NewReader(b)); e == nil {
		t.Fatal("accepted duplicate")
	}
	for _, item := range []d.Packet{{Kind: 'P', Data: make([]byte, 640)}, {Kind: 'W', Data: make([]byte, 1921)}, {Kind: 'W'}, {Kind: 'A', Data: []byte{0, 1}}, {Kind: '!'}} {
		if enc.Write(&buf, item) == nil {
			t.Fatal("wrong direction or format", item.Kind)
		}
	}
}

func TestTemporaryNamesCannotReplaceReservedTriggers(t *testing.T) {
	trial := func(mode byte, ids ...byte) bool {
		var w bytes.Buffer
		f := make([]byte, 263)
		f[0] = mode
		f[2] = 1
		f[3] = byte(len(ids))
		for i, id := range ids {
			f[4+i*2] = id
		}
		e := d.Encoder{ToDevice: true}
		return e.Write(&w, d.Packet{Kind: 'B', Epoch: 3, Data: f}) == nil
	}
	if !trial(2, 15, 36, 28, 25) || trial(1, 16, 23) || trial(2, 179, 124) || trial(2, 179, 124, 184, 140, 213, 179, 159) || trial(3, 14, 127, 108, 139, 215, 80, 160, 88, 150, 37) || trial(2, 1, 1) || trial(2, 4) {
		t.Fatal("untrusted name handling")
	}
}
