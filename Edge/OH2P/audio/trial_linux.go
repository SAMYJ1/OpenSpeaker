//go:build linux && oh2p_trial

package audio

import (
	"bytes"
	"context"
	"encoding/binary"
	"syscall"
	"time"
)

// Only the four named marker operations are exposed. A rewrite of an old
// player_wakeup file is a new edge even if it exists before AND after a poll.
func markerEvent(mask uint32, name []byte) indicator {
	if mask&(syscall.IN_DELETE_SELF|syscall.IN_MOVE_SELF|syscall.IN_UNMOUNT|syscall.IN_Q_OVERFLOW|syscall.IN_IGNORED) != 0 {
		return gap
	}
	if mask&syscall.IN_ISDIR != 0 {
		return ""
	}
	create := mask&(syscall.IN_CREATE|syscall.IN_MOVED_TO) != 0
	remove := mask&(syscall.IN_DELETE|syscall.IN_MOVED_FROM) != 0
	switch string(name) {
	case "mute":
		if create {
			return micStop
		}
		if remove {
			return micChanged
		}
	case "player_wakeup":
		if mask&(syscall.IN_CLOSE_WRITE|syscall.IN_MOVED_TO) != 0 {
			return factoryWake
		}
	case "close_voice_wakeup":
		if create || remove {
			return voicePolicy
		}
	}
	return ""
}
func processMarkers(data []byte, write func(indicator) bool) bool {
	for len(data) > 0 {
		if len(data) < 16 {
			return false
		}
		mask := binary.LittleEndian.Uint32(data[4:])
		size := binary.LittleEndian.Uint32(data[12:])
		if size > uint32(len(data)-16) || size > 4096 {
			return false
		}
		name := data[16 : 16+size]
		if i := bytes.IndexByte(name, 0); i >= 0 {
			name = name[:i]
		}
		e := markerEvent(mask, name)
		if e == gap || e != "" && !write(e) {
			return false
		}
		data = data[16+size:]
	}
	return true
}
func markerWatch(ctx context.Context, folder string) (<-chan indicator, error) {
	fd, e := syscall.InotifyInit1(syscall.IN_CLOEXEC | syscall.IN_NONBLOCK)
	if e != nil {
		note(watchInitFailed)
		return nil, errObservation
	}
	_, e = syscall.InotifyAddWatch(fd, folder, syscall.IN_ONLYDIR|syscall.IN_DONT_FOLLOW|syscall.IN_CREATE|syscall.IN_DELETE|syscall.IN_CLOSE_WRITE|syscall.IN_MOVED_TO|syscall.IN_MOVED_FROM|syscall.IN_DELETE_SELF|syscall.IN_MOVE_SELF)
	if e != nil {
		note(watchBindFailed)
		syscall.Close(fd)
		return nil, errObservation
	}
	ch := make(chan indicator, 32)
	go func() {
		defer syscall.Close(fd)
		defer close(ch)
		timer := time.NewTicker(20 * time.Millisecond)
		defer timer.Stop()
		var events [8192]byte
		for {
			select {
			case <-ctx.Done():
				return
			case <-timer.C:
				n, err := syscall.Read(fd, events[:])
				if err == syscall.EAGAIN || err == syscall.EINTR {
					continue
				}
				if err != nil || n <= 0 || !processMarkers(events[:n], func(ev indicator) bool {
					select {
					case ch <- ev:
						return true
					default:
						return false
					}
				}) {
					return
				}
			}
		}
	}()
	return ch, nil
}
