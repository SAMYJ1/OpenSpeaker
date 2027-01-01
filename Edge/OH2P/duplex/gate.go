// Package duplex implements the supervised OH2P audio session. It owns no
// device or network access. One event loop owns each Gate.
package duplex

import "time"

type Mode byte

const (
	Off    Mode = iota
	Probe       // local signal measurements only
	Detect      // local recognition only
	Listen      // after a local wake, admit audio in both directions
)

type Reason byte

const (
	Settling Reason = iota
	Ready
	Measuring
	Waiting
	Talking
	Muted
	Restored
	Native
	Unknown
	Route
	Level
	Timeout
	Ended
	AudioFault
	Identity
	Lost
	Silent
	Slow
	Invalid
	Recognized
	Measured
)

type Board struct {
	Profile, Shared, Microphone, NativeQuiet, Volume bool
	Gain                                             uint16
}
type View struct {
	Epoch                  uint32
	Ready, Active, Sending bool
	Mode                   Mode
	Why                    Reason
	Gain                   uint16
}
type Gate struct {
	current            View
	quiet, last, limit time.Time
	muted              bool
}

const (
	StableFor   = 4 * time.Second
	SensorLimit = 625 * time.Millisecond
)

// Stop invalidates all pending callbacks, replies and requests for an epoch.
// In particular the absence of a file is never a mute-cleared event.
func (g *Gate) Stop(now time.Time, why Reason) {
	if why == Muted {
		g.muted = true
	} else if why == Restored {
		g.muted = false
	}
	if g.muted {
		why = Muted
	}
	epoch := g.current.Epoch
	if epoch == 0 || g.current.Active || g.current.Ready || !g.quiet.IsZero() {
		epoch++
	}
	g.current = View{Epoch: epoch, Why: why}
	g.quiet, g.limit = time.Time{}, time.Time{}
}
func (g *Gate) Sample(now time.Time, b Board) {
	g.View(now)
	g.last = now
	switch {
	case g.muted || !b.Microphone:
		g.Stop(now, Muted)
	case !b.Profile:
		g.Stop(now, Identity)
	case !b.NativeQuiet:
		g.Stop(now, Native)
	case !b.Shared:
		g.Stop(now, Route)
	case !b.Volume || b.Gain > 32768:
		g.Stop(now, Level)
	case !g.quiet.IsZero() && g.current.Gain != b.Gain:
		g.Stop(now, Level)
	default:
		if g.current.Epoch == 0 {
			g.current.Epoch = 1
		}
		if g.quiet.IsZero() {
			g.quiet = now
			g.current.Gain = b.Gain
			g.current.Why = Settling
		}
		if !g.current.Active && now.Sub(g.quiet) >= StableFor {
			g.current.Ready = true
			g.current.Why = Ready
		}
	}
}
func (g *Gate) View(now time.Time) View {
	if !g.last.IsZero() && (now.Before(g.last) || now.Sub(g.last) > SensorLimit) {
		g.Stop(now, Unknown)
	}
	if !g.limit.IsZero() && !now.Before(g.limit) {
		g.Stop(now, Timeout)
	}
	return g.current
}

// Arm consumes the current offer. A release never means permission to listen.
func (g *Gate) Arm(now time.Time, ticket uint32, mode Mode) bool {
	v := g.View(now)
	if !v.Ready || ticket == 0 || ticket != v.Epoch || mode < Probe || mode > Listen || (mode == Listen && v.Gain == 0) {
		return false
	}
	g.current.Ready = false
	g.current.Active = true
	g.current.Mode = mode
	g.current.Why = Waiting
	g.limit = now.Add(60 * time.Second)
	if mode == Probe {
		g.current.Why = Measuring
		g.limit = now.Add(8 * time.Second)
	}
	return true
}
func (g *Gate) Trigger(now time.Time, ticket uint32) bool {
	v := g.View(now)
	if !v.Active || ticket == 0 || v.Epoch != ticket || v.Mode != Listen || v.Sending {
		return false
	}
	g.current.Sending = true
	g.current.Why = Talking
	return true
}

// A full board reading is timed at its source. Edge notifications bypass
// the slower query path and preempt both local and network data.
type Sample struct {
	Facts   Facts
	At      time.Time
	Board   Board
	Invalid Reason
}
type Sensors struct {
	Independent bool
	Samples     <-chan Sample
	Edges       <-chan Reason
	Recheck     func() bool
}
