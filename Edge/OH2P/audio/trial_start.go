//go:build oh2p_trial

package audio

import (
	"context"
	"net"
	"net/netip"
	"os"
	"time"
)

const startupLimit = 3 * time.Minute

// A private interface must be up on the same IPv4 subnet as the specified
// receiver. Do not probe any hosts, send DNS requests or read SSIDs.
func sameLAN(endpoint string, addrs []net.Addr) bool {
	addr, err := netip.ParseAddrPort(endpoint)
	if err != nil || !addr.Addr().Is4() || !addr.Addr().IsPrivate() {
		return false
	}
	ip := net.IP(addr.Addr().AsSlice())
	for _, v := range addrs {
		prefix, ok := v.(*net.IPNet)
		if !ok || prefix.IP.To4() == nil || !prefix.IP.IsPrivate() || prefix.IP.Equal(ip) {
			continue
		}
		bits, total := prefix.Mask.Size()
		if total != 32 || bits < 1 || bits > 30 || !prefix.Contains(ip) {
			continue
		}
		network := prefix.IP.Mask(prefix.Mask).To4()
		if network == nil || ip.Equal(network) {
			continue
		}
		broadcast := make(net.IP, 4)
		for i := range broadcast {
			broadcast[i] = network[i] | ^prefix.Mask[i]
		}
		if !ip.Equal(broadcast) {
			return true
		}
	}
	return false
}

func localReady(p grant) bool {
	st, err := os.Lstat("/tmp/mipns")
	if err != nil || !st.IsDir() {
		if err == nil {
			note(statusDirNotDirectory)
		}
		note(waitDirectory)
		return false
	}
	interfaces, err := net.Interfaces()
	if err != nil {
		note(listFailed)
		return false
	}
	hasV4 := false
	for _, v := range interfaces {
		if v.Flags&net.FlagUp == 0 || v.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, err := v.Addrs()
		if err != nil {
			continue
		}
		for _, addr := range addrs {
			if n, ok := addr.(*net.IPNet); ok && n.IP.To4() != nil && n.IP.IsPrivate() {
				hasV4 = true
			}
		}
		if sameLAN(p.Endpoint, addrs) {
			return true
		}
	}
	if hasV4 {
		note(waitSubnet)
	} else {
		note(waitAddress)
	}
	return false
}

// A bad initial RTC may only wait for the normal system clock service. Once
// a valid time has been seen, moving back outside the permit ends the run.
type readiness struct {
	validClock bool
	readyOnce  bool
}

func (r *readiness) poll(p grant, now time.Time, available func(grant) bool) (bool, error) {
	if !p.wellFormed() {
		note(badGrant)
		return false, denied
	}
	if now.Unix() >= p.Until-admissionMargin {
		note(tooLate)
		return false, denied
	}
	if now.Unix() < p.Start {
		if r.validClock {
			note(timeChanged)
			return false, denied
		}
		note(waitClock)
		return false, nil
	}
	note(clockReady)
	r.validClock = true
	if !available(p) {
		r.readyOnce = false
		return false, nil
	}
	ok := r.readyOnce
	if ok {
		note(readyLocal)
	}
	r.readyOnce = true
	return ok, nil
}

func awaitReady(parent context.Context, p grant, available func(grant) bool) error {
	ctx, cancel := context.WithTimeout(parent, startupLimit)
	defer cancel()
	defer func() {
		if ctx.Err() == context.DeadlineExceeded {
			note(startupTimeout)
		}
	}()
	poll := time.NewTicker(time.Second)
	defer poll.Stop()
	var r readiness
	for {
		if ctx.Err() != nil {
			return denied
		}
		ok, err := r.poll(p, time.Now(), available)
		if err != nil {
			return err
		}
		if ok && ctx.Err() == nil {
			return nil
		}
		select {
		case <-ctx.Done():
			return denied
		case <-poll.C:
		}
	}
}
