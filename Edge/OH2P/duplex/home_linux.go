//go:build linux

package duplex

import (
	"context"
	"time"
)

func (l *link) beginStandby(ctx context.Context, sensors Sensors) {
	if !sensors.Recheck() {
		l.end(time.Now(), Identity)
		return
	}
	now := time.Now()
	epoch := l.g.current.Epoch
	if now.Sub(l.heartbeat) > time.Second || !l.room.canStart(&l.g, now) || !l.g.standby(now, epoch) {
		return
	}
	l.mic = l.room.mic
	l.code = 0
	l.meter = Meter{}
	l.reason = Settling
	l.announced = false
	// The OH2P array is very quiet. This is only for the on-board keyword
	// model; the audio returned to the host keeps the original sample levels.
	p, e := launch(ctx, epoch, Listen, l.mic, l.g.current.Gain, 16, l.room.words)
	if e != nil {
		l.reason = AudioFault
		l.end(time.Now(), AudioFault)
		return
	}
	l.p = p
	l.renewed = now
	l.latest = now
	l.dirty = true
}
