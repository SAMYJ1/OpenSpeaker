package duplex_test

import (
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"testing"
	"time"
)

func clean() d.Board {
	return d.Board{Profile: true, Shared: true, Microphone: true, NativeQuiet: true, Gain: 1024, Volume: true}
}
func settle(g *d.Gate, t time.Time) time.Time {
	for i := 0; i <= 10; i++ {
		g.Sample(t, clean())
		t = t.Add(450 * time.Millisecond)
	}
	return t
}
func TestWakeRequiresFreshLocalArm(t *testing.T) {
	var g d.Gate
	now := time.Unix(1000, 0)
	if g.Arm(now, 0, d.Listen) {
		t.Fatal("cold start")
	}
	now = settle(&g, now)
	arm := g.View(now)
	if !arm.Ready || arm.Sending || arm.Active || arm.Epoch == 0 {
		t.Fatal(arm)
	}
	if !g.Arm(now, arm.Epoch, d.Listen) || g.View(now).Sending {
		t.Fatal("waiting for a local wake must not send PCM")
	}
	if !g.Trigger(now, arm.Epoch) || !g.View(now).Sending {
		t.Fatal("fresh wake")
	}
	g.Stop(now, d.Muted)
	if g.View(now).Sending || g.View(now).Active {
		t.Fatal("mute must synchronously revoke both directions")
	}
	now = settle(&g, now)
	if g.View(now).Ready || g.Arm(now, arm.Epoch, d.Listen) {
		t.Fatal("uncleared mute must outlive quiet readings")
	}
	g.Stop(now, d.Restored)
	now = settle(&g, now)
	fresh := g.View(now)
	if !fresh.Ready || fresh.Active || fresh.Epoch == arm.Epoch || g.Arm(now, arm.Epoch, d.Listen) || g.Trigger(now, arm.Epoch) {
		t.Fatal("no restart after unmute or replay", fresh)
	}
	if !g.Arm(now, fresh.Epoch, d.Listen) || g.View(now).Sending {
		t.Fatal("operator must rearm and wake again")
	}
}
func TestPriorityAndPrivacy(t *testing.T) {
	changes := []d.Board{clean(), clean(), clean(), clean(), clean(), clean()}
	changes[0].Profile = false
	changes[1].Shared = false
	changes[2].Volume = false
	changes[3].NativeQuiet = false
	changes[4].Microphone = false
	changes[5].Gain++
	for _, bad := range changes {
		var g d.Gate
		tm := settle(&g, time.Unix(123, 0))
		tag := g.View(tm).Epoch
		if !g.Arm(tm, tag, d.Listen) || !g.Trigger(tm, tag) {
			t.Fatal("lost arm")
		}
		g.Sample(tm, bad)
		if g.View(tm).Active || g.View(tm).Sending || g.Trigger(tm, tag) {
			t.Fatalf("kept sending on %+v", bad)
		}
	}
	for _, m := range []d.Mode{d.Probe, d.Detect, d.Listen} {
		var g d.Gate
		now := settle(&g, time.Unix(123, 0))
		tag := g.View(now).Epoch
		if !g.Arm(now, tag, m) || g.Trigger(now, tag) != (m == d.Listen) {
			t.Fatal(m)
		}
		if g.View(now.Add(time.Second)).Active {
			t.Fatal("status lease expired")
		}
	}
}
func TestNativeInterruptInvalidatesStaleOffer(t *testing.T) {
	var g d.Gate
	n := settle(&g, time.Unix(123, 0))
	ticket := g.View(n).Epoch
	g.Stop(n, d.Native)
	n = settle(&g, n)
	if !g.View(n).Ready || g.Arm(n, ticket, d.Listen) {
		t.Fatal("no automatic restart after a native wake")
	}
}
func TestZeroOutputAndUnobservedEpochNeverAdmitVoice(t *testing.T) {
	var g d.Gate
	b := clean()
	b.Gain = 0
	tm := time.Unix(123, 0)
	for i := 0; i < 13; i++ {
		g.Sample(tm, b)
		tm = tm.Add(400 * time.Millisecond)
	}
	if g.Arm(tm, g.View(tm).Epoch, d.Listen) {
		t.Fatal("no duplex when silent, must be able to hear the reply")
	}
}
