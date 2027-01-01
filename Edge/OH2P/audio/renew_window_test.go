//go:build oh2p_trial && oh2p_voice && oh2p_renew

package audio

import (
	"testing"
	"time"
)

func TestDiscoveryNeedsAFreshPhysicalTransition(t *testing.T) {
	t0 := time.Unix(150000, 0)
	var w mutedWindow
	step := func(i int, m presence) bool { return w.poll(t0.Add(time.Duration(i)*time.Second), m) }
	if step(0, present) || step(3, present) || step(5, unknown) {
		t.Fatal("power on while muted")
	}
	if step(6, missing) || step(7, present) || step(8, missing) || step(9, missing) {
		t.Fatal("brief press")
	}
	if !step(10, present) || step(12, present) || step(30, present) {
		t.Fatal("exactly one invitation period")
	}
	if step(31, missing) || step(32, unknown) || step(33, present) {
		t.Fatal("lost observation cannot authorize")
	}
	if step(34, missing) || step(35, missing) || !step(36, present) {
		t.Fatal("new approval after interlock reset")
	}
}
func TestWindowTimeBounds(t *testing.T) {
	var used issued
	t0 := time.Unix(150000, 0)
	var ref [32]byte
	ref[1] = 61
	if !used.claim(ref, t0, t0.Add(2*time.Minute)) || used.claim(ref, t0.Add(time.Second), t0.Add(2*time.Minute)) {
		t.Fatal("reused consent")
	}
	ref[1] = 62
	if !used.claim(ref, t0.Add(3*time.Second), t0.Add(2*time.Minute)) {
		t.Fatal("fresh consent rejected")
	}
}

func TestConsentWaitsForConsistentIndicators(t *testing.T) {
	for _, x := range []struct {
		name string
		seq  []int
		want bool
	}{
		{"vendor late", []int{0, 0, 1, 1}, true},
		{"first sample incomplete", []int{0, 1}, false},
		{"blink", []int{1, 0, 1}, false},
		{"input missing", []int{1, -1, 1, 1}, false},
		{"no confirmation", []int{0, 0, 0}, false},
	} {
		var w consent
		ok := false
		for _, v := range x.seq {
			p := present
			if v < 0 {
				p = missing
			}
			ok = w.observe(p, v == 1)
			if w.cancelled || ok {
				break
			}
		}
		if ok != x.want {
			t.Fatal(x.name)
		}
	}
}
