package duplex_test

import (
	d "github.com/SAMYJ1/OpenSpeaker/Edge/OH2P/duplex"
	"testing"
	"time"
)

func TestIndependentStopEvidence(t *testing.T) {
	now := time.Unix(1050, 0)
	off := d.Facts{Mic: 1, Marker: 1, LED: 7, Inhibit: true, Busy: true, ReadMS: 50}
	live := d.Facts{Mic: 0, Marker: 0, LED: 0, ReadMS: 60}
	for _, order := range [][]d.Reason{{d.Native, d.Muted}, {d.Muted, d.Native}} {
		m := d.NewInterlock(now)
		if !m.Locked() {
			t.Fatal("connection must start locked")
		}
		for _, x := range order {
			m.Edge(now, x)
		}
		for i := 0; i <= 17; i++ {
			m.Observe(now.Add(time.Duration(i)*300*time.Millisecond), off)
		}
		v := m.Report(now.Add(5200 * time.Millisecond))
		if !v.Locked || !v.Held || v.Mutes != 1 || v.Native != 1 || v.Releases != 0 || !v.Muted {
			t.Fatalf("lost evidence %+v", v)
		}
		// A neutral reading alone cannot disarm the latch.
		m.Observe(now.Add(5300*time.Millisecond), live)
		if !m.Locked() {
			t.Fatal("no release edge")
		}
		m.Edge(now.Add(5400*time.Millisecond), d.Restored)
		if !m.Locked() {
			t.Fatal("edge is not a confirmed unmute")
		}
		if !m.Observe(now.Add(5500*time.Millisecond), live) || m.Locked() {
			t.Fatal("confirmed release missing")
		}
		v = m.Report(now.Add(5600 * time.Millisecond))
		if !v.Released || v.Releases != 1 || v.Native != 1 || v.Mutes != 1 {
			t.Fatal("epochs collapsed")
		}
	}
}

func TestRefuseUnprovedRelease(t *testing.T) {
	zero := time.Unix(5000, 0)
	quiet := d.Facts{Mic: 0, Marker: 0, LED: 0}
	off := d.Facts{Mic: 1, Marker: 1, LED: 7, Inhibit: true}
	for _, name := range []string{"stale", "fast", "unknown", "disagree", "missing", "stuck"} {
		t.Run(name, func(t *testing.T) {
			m := d.NewInterlock(zero)
			for i := 0; i <= 20; i++ {
				f := off
				if i == 13 {
					switch name {
					case "stale":
						continue
					case "unknown":
						f.Mic = -1
					case "disagree":
						f.Marker = 0
					}
				}
				if name == "stale" && i == 14 {
					continue
				}
				if name == "fast" && i >= 5 {
					break
				}
				m.Observe(zero.Add(time.Duration(i)*300*time.Millisecond), f)
			}
			if name != "missing" {
				m.Edge(zero.Add(6100*time.Millisecond), d.Restored)
			}
			q := quiet
			if name == "stuck" {
				q.Marker = 1
			}
			if m.Observe(zero.Add(6200*time.Millisecond), q) || !m.Locked() {
				t.Fatal("unproved release")
			}
		})
	}
}

func TestStrayReleaseLocksAgain(t *testing.T) {
	now := time.Unix(4000, 0)
	m := d.NewInterlock(now)
	for i := 0; i <= 18; i++ {
		m.Observe(now.Add(time.Duration(i)*300*time.Millisecond), d.Facts{Mic: 1, Marker: 1, LED: 7, Inhibit: true})
	}
	m.Edge(now.Add(5500*time.Millisecond), d.Restored)
	if !m.Observe(now.Add(5700*time.Millisecond), d.Facts{}) {
		t.Fatal("expected release")
	}
	m.Edge(now.Add(5900*time.Millisecond), d.Restored)
	r := m.Report(now.Add(6 * time.Second))
	if !r.Locked || r.Released || r.Held || m.Observe(now.Add(6100*time.Millisecond), d.Facts{}) {
		t.Fatal("duplicate unmute trusted")
	}
}

func TestRecoveryFromDisagreementNeedsFreshHold(t *testing.T) {
	now := time.Unix(9000, 0)
	closed := d.Facts{Mic: 1, Marker: 1, LED: 7, Inhibit: true}
	for _, scenario := range []string{"reclose", "late release", "pending too long"} {
		m := d.NewInterlock(now)
		for i := 0; i <= 17; i++ {
			m.Observe(now.Add(time.Duration(i)*300*time.Millisecond), closed)
		}
		if scenario == "pending too long" {
			m.Edge(now.Add(5200*time.Millisecond), d.Restored)
		}
		wrong := d.Facts{Mic: -1, Marker: 0, LED: 7, Inhibit: true}
		m.Observe(now.Add(5400*time.Millisecond), wrong)
		if scenario == "reclose" {
			m.Observe(now.Add(5700*time.Millisecond), closed)
			r := m.Report(now.Add(5750 * time.Millisecond))
			if r.Held || r.HoldMS != 0 {
				t.Fatalf("unsafe reuse after a changed reading: %+v", r)
			}
			continue
		}
		for i := 19; i <= 24; i++ {
			m.Observe(now.Add(time.Duration(i)*300*time.Millisecond), wrong)
		}
		if scenario == "late release" {
			m.Edge(now.Add(7300*time.Millisecond), d.Restored)
		}
		if m.Observe(now.Add(7500*time.Millisecond), d.Facts{}) || !m.Locked() {
			t.Fatal(scenario)
		}
	}
}

func TestRemovalBetweenSamples(t *testing.T) {
	// A pre-edge board read is discarded. A heartbeat at 640ms can
	// precede the next fresh sample by a few milliseconds.
	t0 := time.Unix(2000, 0)
	closed := d.Facts{Mic: 1, Marker: 1, LED: 7, ReadMS: 50, Inhibit: true}
	fresh := d.Facts{ReadMS: 51}
	for _, edge := range []bool{false, true} {
		g := d.NewInterlock(t0)
		for i := 0; i <= 17; i++ {
			g.Observe(t0.Add(time.Duration(i)*300*time.Millisecond), closed)
		}
		last := t0.Add(5100 * time.Millisecond)
		if edge {
			g.Edge(last.Add(338*time.Millisecond), d.Restored)
		}
		v := g.Report(last.Add(640 * time.Millisecond))
		if !v.Locked || v.Muted || v.Held != edge {
			t.Fatalf("pending removal evidence lost or stale sample trusted %+v", v)
		}
		if g.Observe(last.Add(600*time.Millisecond), fresh) != edge {
			t.Fatal("fresh confirmation mismatch")
		}
		if g.Locked() == edge {
			t.Fatal("locked state")
		}
	}
}
