package duplex

import "time"

// The daily listener waits for a local keyword until the owner turns it
// off, the network drops or a board signal interrupts the current epoch.
// A new lease never replays the last conversation.
func (g *Gate) standby(now time.Time, epoch uint32) bool {
	if !g.Arm(now, epoch, Listen) {
		return false
	}
	g.limit = time.Time{}
	return true
}

// room is owned by the same event loop as the audio handles. The profile
// carries only the chosen microphone and optional compiled wake tokens.
type room struct {
	enabled      bool
	mic          byte
	words        []byte
	origin, last time.Time
	report       Report
}

func (h *room) configure(p Packet) bool {
	if (p.Kind != 'A' && p.Kind != 'B') || !valid(p, true) || p.Data[0] != byte(Listen) {
		return false
	}
	h.mic = p.Data[1]
	h.words = append([]byte(nil), p.Data[2:]...)
	h.enabled = true
	return true
}
func (h *room) timeMS(t time.Time) uint32 {
	return uint32(min(int64(1<<32-1), max(0, t.Sub(h.origin).Milliseconds())))
}
func (h *room) edge(t time.Time, r Reason) {
	x := &h.report
	switch r {
	case Muted:
		x.Mutes++
		x.OnAt = h.timeMS(t)
	case Restored:
		x.Releases++
		x.OffAt = h.timeMS(t)
	case Native:
		x.Native++
		x.NativeAt = h.timeMS(t)
	}
}
func (h *room) put(s Sample) {
	h.last = s.At
	h.report.Facts = s.Facts
	h.report.Samples++
}
func (h *room) canStart(g *Gate, t time.Time) bool {
	return h.enabled && !h.last.IsZero() && !h.last.After(t) && t.Sub(h.last) <= SensorLimit && h.report.Clear() && !g.muted && g.View(t).Ready
}
func (h *room) appendReport(t time.Time, gate *Gate, out []byte) {
	r := h.report
	r.At = h.timeMS(t)
	r.Age = 65535
	if !h.last.IsZero() {
		r.Age = uint32(min(65535, max(0, t.Sub(h.last).Milliseconds())))
	} else {
		r.Facts = Facts{Mic: -1, Marker: -1, LED: -1, ReadMS: -1}
	}
	r.Locked = gate.muted || r.Veto()
	r.Muted = r.Closed() && r.Age <= uint32(SensorLimit.Milliseconds())
	r.Released = !r.Locked && r.Clear() && r.Age <= uint32(SensorLimit.Milliseconds())
	r.encode(out)
	out[0] = 8
}
