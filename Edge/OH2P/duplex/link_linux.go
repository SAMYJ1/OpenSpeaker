//go:build linux

package duplex

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"net"
	"time"
)

type link struct {
	room                                      *room
	locks                                     *Interlock
	dirty                                     bool
	g                                         Gate
	names                                     []byte
	meter                                     Meter
	p                                         *Process
	mic, mask, code                           byte
	reason                                    Reason
	peak                                      [3]uint16
	detected                                  [3]bool
	heartbeat, renewed, latest, woke, changed time.Time
	announced                                 bool
	enc                                       Encoder
	conn                                      net.Conn
	last                                      View
	reported                                  time.Time
}

func (l *link) write(kind byte, data []byte) error {
	if err := l.conn.SetWriteDeadline(time.Now().Add(75 * time.Millisecond)); err != nil {
		return err
	}
	return l.enc.Write(l.conn, Packet{kind, l.g.current.Epoch, data})
}
func (l *link) status(now time.Time) error {
	v := l.g.View(now)
	if !v.Active && l.p != nil {
		l.end(now, v.Why)
		v = l.g.View(now)
	}
	if !l.dirty && v == l.last && now.Sub(l.reported) < 300*time.Millisecond {
		return nil
	}
	l.last = v
	l.reported = now
	var data [StatusBytes]byte
	data[0] = byte(v.Mode)
	data[1] = byte(v.Why)
	data[3] = l.mic
	if v.Ready {
		data[2] = 1
	}
	if v.Mode == Probe || l.reason == Measured {
		for i, n := range l.meter.Peak {
			binary.BigEndian.PutUint16(data[4+2*i:], n)
		}
	}
	for i, n := range []uint32{l.meter.Captured, l.meter.Sent, l.meter.Rendered, l.meter.Overlap} {
		binary.BigEndian.PutUint32(data[12+4*i:], n)
	}
	data[28] = byte(l.reason)
	data[29] = l.code
	data[30] = l.mask
	for i, b := range l.detected {
		if b {
			data[31] |= 1 << i
		}
	}
	if l.room != nil {
		// The active microphone is chosen by the owner profile. Only the
		// presence of a local wake can open the stream.
		var out [StatusBytes + EvidenceBytes]byte
		copy(out[:], data[:])
		l.room.appendReport(now, &l.g, out[StatusBytes:])
		l.dirty = false
		return l.write('T', out[:])
	}
	if l.locks != nil {
		var out [StatusBytes + EvidenceBytes]byte
		copy(out[:], data[:])
		l.locks.Report(now).encode(out[StatusBytes:])
		l.dirty = false
		return l.write('T', out[:])
	}
	return l.write('S', data[:])
}
func (l *link) end(now time.Time, why Reason) {
	l.g.Stop(now, why)
	l.changed = now
	if l.p != nil {
		l.code = l.p.Close()
		// Closing our own socket after a normal phase is not a link fault.
		if why != AudioFault && l.code == 14 {
			l.code = 0
		}
		// The local marker watcher can beat the higher-level observer.
		// Keep its positive revocation evidence, never synthesize an unmute.
		if why == AudioFault {
			switch l.code {
			case 20, 23:
				why = Muted
			case 21:
				why = Native
			}
			l.g.Stop(now, why)
		}
		if l.locks != nil && (l.code == 20 || l.code == 23) && !l.locks.Locked() {
			l.locks.revoke()
			l.g.Stop(now, Muted)
			why = Muted
		}
		l.p = nil
		l.announced = false
		l.reason = why
	}
	if why == Muted || why == Native || why == Restored {
		l.reason = why
	}
}
func (l *link) start(ctx context.Context, s Sensors, q Packet) error {
	now := time.Now()
	mode, ch := Mode(q.Data[0]), q.Data[1]
	if (l.locks != nil && l.locks.Locked()) || !l.g.View(now).Ready || q.Epoch != l.g.current.Epoch || l.p != nil {
		return ErrProtocol
	}
	words := q.Data[2:]
	if mode == Listen && !bytes.Equal(l.names, words) {
		return ErrProtocol
	}
	if mode != Probe && l.mask&(1<<ch) == 0 || mode == Listen && !l.detected[ch] {
		return ErrProtocol
	}
	if !s.Recheck() {
		return ErrProtocol
	}
	now = time.Now()
	// Never spin up a helper with an old offer after revalidation.
	if now.Sub(l.heartbeat) > time.Second || !l.g.Arm(now, q.Epoch, mode) {
		return ErrProtocol
	}
	if mode == Probe {
		l.mask = 0
		l.detected = [3]bool{}
		l.peak = [3]uint16{}
	}
	if mode != Listen && !bytes.Equal(l.names, words) {
		l.detected = [3]bool{}
		l.names = bytes.Clone(words)
	}
	l.mic = ch
	l.meter = Meter{}
	l.code = 0
	l.reason = Settling
	p, e := launch(ctx, q.Epoch, mode, ch, l.g.current.Gain, Boost(l.peak[ch]), words)
	if e != nil {
		l.reason = AudioFault
		l.end(now, AudioFault)
		return nil
	}
	l.p = p
	l.renewed = now
	l.latest = now
	return nil
}
func (l *link) edge(now time.Time, why Reason) error {
	if l.room != nil {
		l.room.edge(now, why)
		l.dirty = true
	}
	if l.locks != nil {
		l.locks.Edge(now, why)
		l.dirty = true
		if why == Muted || why == Restored {
			l.end(now, Muted)
			return nil
		}
	}

	switch why {
	case Muted, Restored, Native, Unknown:
		l.end(now, why)
		return nil
	default:
		return ErrProtocol
	}
}
func (l *link) observe(sample Sample) error {
	now := time.Now()
	if sample.At.Before(l.changed) {
		return nil
	}
	if sample.At.IsZero() || sample.At.After(now) || now.Sub(sample.At) > SensorLimit {
		l.end(now, Unknown)
		return nil
	}
	if l.room != nil {
		l.room.put(sample)
		if sample.Facts.Veto() {
			l.end(now, Muted)
			return nil
		}
		if sample.Invalid == Settling && !sample.Facts.Clear() {
			l.end(now, Unknown)
			return nil
		}
		// After a real unmute we may only return to keyword recognition.
		// All previous playback and uplink have already been discarded.
		if l.g.muted && sample.Facts.Clear() && sample.Invalid == Settling {
			l.g.Stop(now, Restored)
			l.reason = Restored
			l.dirty = true
		}
	}
	if l.locks != nil {
		if l.locks.Observe(sample.At, sample.Facts) {
			l.g.Stop(now, Restored)
			l.reason = Restored
			l.dirty = true
		}
		if l.locks.Locked() {
			if l.p != nil || !l.g.muted {
				l.end(now, Muted)
			}
			return nil
		}
		if !sample.Facts.Clear() && sample.Invalid == Settling {
			l.end(now, Unknown)
			return nil
		}
	}
	if sample.Invalid != Settling {
		l.end(now, sample.Invalid)
	} else {
		l.g.Sample(sample.At, sample.Board)
	}
	return nil
}

// A wake event from the acoustic child is distinct from operator readiness.
// Discard the detector frame and any old samples in the shared ring.
func (l *link) decision(now time.Time, flags byte) {
	v := l.g.View(now)
	if !v.Active || l.p == nil {
		return
	}
	switch {
	case flags&8 != 0:
		l.end(now, Native)
	case flags&4 != 0:
		l.end(now, Ended)
	case flags&2 != 0 && v.Mode == Detect:
		l.detected[l.mic] = true
		l.end(now, Recognized)
	case flags&2 != 0 && l.g.Trigger(now, v.Epoch):
		l.woke = now
	}
}
func (l *link) frame(now time.Time) error {
	v := l.g.View(now)
	if !v.Active || l.p == nil {
		return nil
	}
	if now.Sub(l.renewed) >= 16*time.Millisecond {
		if l.p.Renew() != nil {
			l.end(now, AudioFault)
			return nil
		}
		l.renewed = now
	}
	f, age, e := l.p.Frame()
	if e != nil || now.Sub(l.latest) > 1200*time.Millisecond {
		l.end(now, AudioFault)
		return nil
	}
	if len(f) == 0 {
		return nil
	}
	defer clear(f)
	l.latest = now
	pcm, e := l.meter.Accept(f, l.mic, v.Mode, age)
	if e != nil {
		if errors.Is(e, ErrSilent) {
			l.end(now, Silent)
		} else {
			l.end(now, AudioFault)
		}
		return nil
	}
	if v.Mode == Probe {
		if l.meter.Captured >= 180 {
			l.mask = l.meter.Mask()
			copy(l.peak[:], l.meter.Peak[:3])
			if l.mask != 0 {
				l.end(now, Measured)
			} else {
				l.end(now, Silent)
			}
		}
		return nil
	}
	// Once awake the paired Mac handles vocabulary and echo. The stock
	// edge, marker veto, short local lease and level checks never move.
	if !v.Sending {
		if e = l.p.Infer(pcm); e != nil {
			l.end(now, Slow)
		}
		return nil
	}
	if now.Sub(l.woke)-age < 180*time.Millisecond {
		return nil
	}
	if !l.announced {
		if e = l.write('U', nil); e != nil {
			return e
		}
		l.announced = true
		return nil
	}
	if e = l.write('P', pcm); e == nil {
		l.meter.Sent++
	}
	return e
}
func readPeer(ctx context.Context, c net.Conn, ch chan<- Packet, daily bool) {
	defer close(ch)
	var d = Decoder{ToDevice: true, daily: daily}
	for {
		q, e := d.Read(c)
		if e != nil {
			return
		}
		select {
		case <-ctx.Done():
			return
		case ch <- q:
		default:
			return
		}
	}
}

// The caller must establish and pin TLS before entering Run. The link has
// a finite outer permit. A disconnected link never reconnects or rearms.
func Run(parent context.Context, c net.Conn, s Sensors) error {
	return run(parent, c, s, nil)
}

// RunHome keeps authenticated configuration separate from starting an
// utterance. This entry point is linked only by the Home application.
func RunHome(parent context.Context, c net.Conn, s Sensors) error {
	if s.Independent {
		return ErrProtocol
	}
	return run(parent, c, s, &room{origin: time.Now()})
}

func run(parent context.Context, c net.Conn, s Sensors, home *room) error {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	if s.Recheck == nil || s.Samples == nil || s.Edges == nil {
		return ErrProtocol
	}
	now := time.Now()
	l := &link{conn: c, heartbeat: now, room: home}
	l.enc.daily = home != nil
	l.g.Stop(now, Settling)
	if s.Independent {
		l.locks = NewInterlock(now)
		l.g.Stop(now, Muted)
	}
	defer func() { l.end(time.Now(), Lost); _ = c.SetReadDeadline(time.Now()) }()
	if err := l.status(now); err != nil {
		return err
	}
	input := make(chan Packet, 16)
	go readPeer(ctx, c, input, home != nil)
	poll := time.NewTicker(5 * time.Millisecond)
	defer poll.Stop()
	count := 0
	since := time.Now()
	for {
		var decision <-chan byte
		if l.p != nil {
			decision = l.p.Events
		}
		var request Packet
		var flags byte
		var ok bool
		select {
		case <-ctx.Done():
			return ctx.Err()
		case edge, open := <-s.Edges:
			if !open || l.edge(time.Now(), edge) != nil {
				return ErrProtocol
			}
		case sample, open := <-s.Samples:
			if !open || l.observe(sample) != nil {
				return ErrProtocol
			}
		case flags, ok = <-decision:
			if !ok {
				l.end(time.Now(), AudioFault)
			}
		case request, ok = <-input:
			if !ok {
				return ErrProtocol
			}
			if time.Since(since) >= time.Second {
				count = 0
				since = time.Now()
			}
			count++
			if count > 120 {
				return ErrProtocol
			}
		case <-poll.C:
		}
		// Handle all queued local vetoes before considering playback or capture.
		for drain := true; drain; {
			select {
			case <-ctx.Done():
				return ctx.Err()
			case edge, open := <-s.Edges:
				if !open || l.edge(time.Now(), edge) != nil {
					return ErrProtocol
				}
			case sample, open := <-s.Samples:
				if !open || l.observe(sample) != nil {
					return ErrProtocol
				}
			default:
				drain = false
			}
		}
		now = time.Now()
		if now.Sub(l.heartbeat) > time.Second {
			return ErrProtocol
		}
		if flags != 0 {
			l.decision(now, flags)
		}
		v := l.g.View(now)
		switch request.Kind {
		case 'Q':
			return nil
		case 'H':
			l.heartbeat = now
		case 'A', 'B':
			if home != nil {
				if !home.configure(request) {
					return ErrProtocol
				}
				if l.p != nil {
					l.end(now, Ended)
				}
				l.dirty = true
				break
			}
			if e := l.start(ctx, s, request); e != nil {
				return e
			}
		case 'X':
			if request.Epoch == v.Epoch {
				l.end(now, Ended)
			}
		case 'W', 'F':
			if request.Epoch == v.Epoch {
				if l.p == nil || !v.Sending || !l.announced {
					return ErrProtocol
				}
				if l.p.Deliver(request) != nil {
					l.end(now, AudioFault)
				} else if request.Kind == 'W' {
					l.meter.Rendered++
				}
			} else if request.Epoch > v.Epoch {
				return ErrProtocol
			}
		}
		if home != nil && l.p == nil && home.canStart(&l.g, now) {
			l.beginStandby(ctx, s)
		}
		if e := l.frame(time.Now()); e != nil {
			return e
		}
		if e := l.status(time.Now()); e != nil {
			return e
		}
	}
}
