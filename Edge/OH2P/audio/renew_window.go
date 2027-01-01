//go:build oh2p_trial && oh2p_voice && oh2p_renew

package audio

import "time"

// No open LAN socket during ordinary idle. Startup in an already muted
// state, a lost directory and a stale sample cannot open the discovery window.
type mutedWindow struct{ first, last time.Time }

func (w *mutedWindow) poll(now time.Time, status presence) bool {
	if !w.last.IsZero() && (now.Before(w.last) || now.Sub(w.last) > 1500*time.Millisecond) {
		w.first = time.Time{}
	}
	w.last = now
	if status == missing {
		if w.first.IsZero() {
			w.first = now
		}
		return false
	}
	ok := status == present && !w.first.IsZero() && now.Sub(w.first) >= 1500*time.Millisecond
	w.first = time.Time{}
	return ok
}

// A fresh server leaf is required on every attempt, even after a transport
// failure. Only retain public fingerprints in volatile memory.
type issued struct{ seen map[[32]byte]time.Time }

func (u *issued) claim(id [32]byte, now, end time.Time) bool {
	if u.seen == nil {
		u.seen = make(map[[32]byte]time.Time)
	}
	for k, v := range u.seen {
		if !v.After(now) {
			delete(u.seen, k)
		}
	}
	if _, ok := u.seen[id]; ok || len(u.seen) >= 128 || !end.After(now) || end.Sub(now) > 900*time.Second {
		return false
	}
	u.seen[id] = end
	return true
}

// Components may report a button change on different ticks. A new attempt
// must see two consecutive complete readings during this same mute interval.
type consent struct{ last, cancelled bool }

func (c *consent) observe(flag presence, confirmed bool) bool {
	c.cancelled = c.cancelled || flag != present
	ok := !c.cancelled && c.last && confirmed
	c.last = confirmed
	return ok
}
