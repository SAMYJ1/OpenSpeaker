package duplex

import (
	"encoding/binary"
	"time"
)

// RC7 sends these numeric observations inside the authenticated connection.
// No room audio, arbitrary strings or general device events are included.
const EvidenceBytes = 48
const ConsentHold = 5 * time.Second

type Facts struct {
	Mic, Marker, LED       int
	ReadMS                 int64
	Changed, Busy, Inhibit bool
}

func (f Facts) Known() bool {
	return f.Mic >= 0 && f.Mic <= 1 && f.Marker >= 0 && f.Marker <= 1 && f.LED >= 0 && f.LED <= 999 && !f.Changed && f.ReadMS >= 0 && f.ReadMS <= 450
}
func (f Facts) Veto() bool { return f.Mic == 1 || f.Marker == 1 || f.LED == 7 }
func (f Facts) Closed() bool {
	return f.Known() && f.Mic == 1 && f.Marker == 1 && f.LED == 7 && f.Inhibit
}
func (f Facts) Clear() bool {
	return f.Known() && f.Mic == 0 && f.Marker == 0 && f.LED == 0 && !f.Busy && !f.Inhibit
}

type Report struct {
	Facts
	Locked, Held, Muted, Released          bool
	Samples, Mutes, Releases, Native       uint32
	OnAt, OffAt, NativeAt, At, HoldMS, Age uint32
}
type Interlock struct {
	state                Report
	start, since, last   time.Time
	releasePending       bool
	confirmed, releaseAt time.Time
}

func NewInterlock(t time.Time) *Interlock {
	return &Interlock{start: t, state: Report{Locked: true, Facts: Facts{Mic: -1, Marker: -1, LED: -1, ReadMS: -1}}}
}
func (m *Interlock) Locked() bool            { return m.state.Locked }
func (m *Interlock) ms(now time.Time) uint32 { return uint32(max(0, now.Sub(m.start).Milliseconds())) }
func (m *Interlock) revoke() {
	m.state.Locked = true
	m.state.Held = false
	m.state.HoldMS = 0
	m.state.Released = false
	m.confirmed = time.Time{}
	m.releaseAt = time.Time{}
	m.releasePending = false
	m.since = time.Time{}
}
func (m *Interlock) Edge(now time.Time, r Reason) {
	switch r {
	case Native:
		m.state.Native++
		m.state.NativeAt = m.ms(now)
	case Muted:
		m.state.Mutes++
		m.state.OnAt = m.ms(now)
		m.revoke()
	case Restored:
		if !m.state.Locked || m.releasePending {
			m.revoke()
		}
		m.state.Releases++
		m.state.OffAt = m.ms(now)
		m.releasePending = m.state.Held && m.state.Locked && !now.Before(m.confirmed) && now.Sub(m.confirmed) <= SensorLimit
		if !m.releasePending {
			m.revoke()
		} else {
			m.releaseAt = now
		}
		m.state.Locked = true
		m.since = time.Time{}
	}
}

// Observe returns true only for a new verified release. A separate quiet
// interval, explicit operator arm, and local wake are still required.
func (m *Interlock) Observe(now time.Time, f Facts) bool {
	if !m.last.IsZero() && (!now.After(m.last) || now.Sub(m.last) > SensorLimit) {
		if m.Locked() {
			m.revoke()
		}
		m.since = time.Time{}
	}
	m.last = now
	m.state.Samples++
	m.state.Facts = f
	if f.Veto() && !m.Locked() {
		m.revoke()
	}
	if m.Locked() && m.state.Held {
		// A removal may reach the observer just before or after a poll.
		// Neither a delayed removal nor a later clear can reuse old proof.
		if (m.releasePending && now.Sub(m.releaseAt) > 1500*time.Millisecond) ||
			(!m.releasePending && now.Sub(m.confirmed) > SensorLimit) ||
			(f.Closed() && m.since.IsZero()) {
			m.revoke()
		}
	}
	if f.Closed() {
		m.releasePending = false
		if m.since.IsZero() {
			m.since = now
		}
		m.state.HoldMS = uint32(min(now.Sub(m.since).Milliseconds(), ConsentHold.Milliseconds()))
		if now.Sub(m.since) >= ConsentHold {
			m.state.Held = true
			m.confirmed = now
		}
		return false
	}
	m.since = time.Time{}
	if !m.state.Held {
		m.state.HoldMS = 0
	}
	if m.releasePending && f.Clear() {
		m.state.Locked = false
		m.state.Released = true
		m.releasePending = false
		return true
	}
	return false
}
func (m *Interlock) Report(now time.Time) Report {
	r := m.state
	r.At = m.ms(now)
	r.Age = 65535
	if !m.last.IsZero() {
		r.Age = uint32(min(max(now.Sub(m.last).Milliseconds(), 0), int64(65535)))
	}
	// Held describes a completed interval, Muted describes a fresh reading.
	// A just-observed removal can outlive the old sample while we await
	// the first post-edge read. Keep the veto until Observe receives it.
	pending := m.releasePending && !now.Before(m.releaseAt) && now.Sub(m.releaseAt) <= SensorLimit
	if r.Locked && !pending && r.Age > uint32(SensorLimit.Milliseconds()) {
		r.Held = false
		r.HoldMS = 0
	}
	r.Muted = r.Closed() && r.Age <= uint32(SensorLimit.Milliseconds())
	return r
}
func (r Report) encode(p []byte) {
	p[0] = 7
	p[1] = byte(r.Mic)
	p[2] = byte(r.Marker)
	for i, flag := range []bool{r.Changed, r.Busy, r.Inhibit, r.Locked, r.Held, r.Muted, r.Released} {
		if flag {
			p[3] |= byte(1 << i)
		}
	}
	binary.BigEndian.PutUint16(p[4:], uint16(r.LED))
	binary.BigEndian.PutUint16(p[6:], uint16(min(int64(65535), r.ReadMS)))
	for i, v := range []uint32{r.Samples, r.Mutes, r.Releases, r.Native, r.OnAt, r.OffAt, r.NativeAt, r.At, r.HoldMS, r.Age} {
		binary.BigEndian.PutUint32(p[8+i*4:], v)
	}
}
