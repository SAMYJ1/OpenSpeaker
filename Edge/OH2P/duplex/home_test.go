package duplex

import (
	"bytes"
	"testing"
	"time"
)

func homeReady(t *testing.T) (*Gate, time.Time) {
	t.Helper()
	g := &Gate{}
	now := time.Unix(1000, 0)
	for i := 0; i < 18; i++ {
		g.Sample(now, Board{Profile: true, Microphone: true, NativeQuiet: true, Volume: true, Gain: 9000, Shared: true})
		now = now.Add(300 * time.Millisecond)
	}
	if !g.View(now).Ready {
		t.Fatal("not ready")
	}
	return g, now
}

func TestHomeStandbySurvivesTrialTimers(t *testing.T) {
	g, now := homeReady(t)
	e := g.current.Epoch
	if !g.standby(now, e) {
		t.Fatal("automatic standby missing")
	}
	for i := 0; i < 90000; i++ {
		g.Sample(now, Board{true, true, true, true, true, 9000})
		v := g.View(now)
		if v.Why != Waiting || v.Sending || v.Epoch != e || !v.Active {
			t.Fatalf("idle started streaming or timed out at %d", i)
		}
		now = now.Add(300 * time.Millisecond)
	}
	if !g.Trigger(now, e) || !g.View(now).Sending {
		t.Fatal("single local keyword didn't open active turn")
	}
	g.Stop(now, Muted)
	if g.View(now).Active || g.View(now).Sending || g.Trigger(now, e) {
		t.Fatal("stale wake accepted")
	}
}

func TestDiagnosticTimersRetained(t *testing.T) {
	g, now := homeReady(t)
	if !g.Arm(now, g.current.Epoch, Listen) {
		t.Fatal("not armed")
	}
	for i := 0; i < 202; i++ {
		g.Sample(now, Board{true, true, true, true, true, 9000})
		now = now.Add(300 * time.Millisecond)
	}
	if g.View(now).Active {
		t.Fatal("trial duration changed")
	}
}

func TestHomeProfileCanRearmWithoutApproval(t *testing.T) {
	var h room
	if h.enabled {
		t.Fatal("no host profile yet")
	}
	if h.configure(Packet{Kind: 'A', Epoch: 1, Data: []byte{byte(Probe), 0}}) {
		t.Fatal("diagnostic command accepted")
	}
	if !h.configure(Packet{Kind: 'A', Epoch: 1, Data: []byte{byte(Listen), 0}}) || !h.enabled {
		t.Fatal("home profile")
	}
	m, now := homeReady(t)
	h.put(Sample{At: now, Facts: Facts{ReadMS: 45}})
	if !h.canStart(m, now) {
		t.Fatal("fresh board not eligible")
	}
	h.edge(now, Muted)
	m.Stop(now, Muted)
	if h.canStart(m, now) {
		t.Fatal("mute did not close")
	}
	h.edge(now.Add(time.Second), Restored)
	m.Stop(now.Add(time.Second), Restored)
	if h.canStart(m, now.Add(time.Second)) {
		t.Fatal("not quiet yet")
	}
	t0 := now.Add(2 * time.Second)
	for i := 0; i < 17; i++ {
		next := t0.Add(time.Duration(i) * 300 * time.Millisecond)
		h.put(Sample{At: next, Facts: Facts{ReadMS: 40}})
		m.Sample(next, Board{true, true, true, true, true, 9000})
	}
	if !h.canStart(m, t0.Add(5*time.Second)) {
		t.Fatal("fresh standby not resumed")
	}
	if h.canStart(m, t0.Add(7*time.Second)) {
		t.Fatal("old reading")
	}
}
func TestHomeTransportDoesNotHitTrialSequenceLimit(t *testing.T) {
	var stream bytes.Buffer
	w := Encoder{seq: 65535, daily: true}
	r := Decoder{seq: 65535, daily: true}
	for range 4 {
		if w.Write(&stream, Packet{'S', 1, make([]byte, StatusBytes)}) != nil {
			t.Fatal("sequence cutoff")
		}
		if _, e := r.Read(&stream); e != nil {
			t.Fatal(e)
		}
	}
	if (&Encoder{seq: 65536}).Write(&stream, Packet{'S', 1, make([]byte, StatusBytes)}) == nil {
		t.Fatal("trial limit")
	}
}
