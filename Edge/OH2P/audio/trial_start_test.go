//go:build oh2p_trial

package audio

import (
	"context"
	"net"
	"testing"
	"time"
)

func TestColdStartWindow(t *testing.T) {
	g := grant{"192.168.8.4:48527", 1700000000, 1700000900}
	base := time.Unix(g.Start, 0)
	var r readiness
	checks := 0
	for _, c := range []struct {
		sec            int
		up, want, fail bool
	}{
		{-1700000000, true, false, false}, {-1, true, false, false},
		{0, false, false, false}, {1, true, false, false}, {2, false, false, false}, {3, true, false, false}, {4, true, true, false},
		{-1, true, false, true},
	} {
		ok, err := r.poll(g, base.Add(time.Duration(c.sec)*time.Second), func(grant) bool { checks++; return c.up })
		if ok != c.want || (err != nil) != c.fail {
			t.Fatalf("unexpected readiness at %d: %v %v", c.sec, ok, err)
		}
	}
	if checks != 5 {
		t.Fatalf("queried network before clock readiness: %d", checks)
	}
	if !g.valid(base.Add(789*time.Second)) || g.valid(base.Add(790*time.Second)) || g.active(base.Add(900*time.Second)) {
		t.Fatal("deadline")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if awaitReady(ctx, g, func(grant) bool { t.Fatal("cancelled"); return true }) == nil {
		t.Fatal("cancel ignored")
	}
}

func TestNoRouteUntilSameLAN(t *testing.T) {
	p := "192.168.8.4:48527"
	addr := func(ip string) net.Addr { return &net.IPNet{IP: net.ParseIP(ip), Mask: net.CIDRMask(24, 32)} }
	for _, ip := range []string{"127.0.0.1", "169.254.2.3", "192.168.7.25", "192.168.8.4", "::1"} {
		if sameLAN(p, []net.Addr{addr(ip)}) {
			t.Errorf("not on intended link: %s", ip)
		}
	}
	lan := []net.Addr{addr("192.168.8.17")}
	if !sameLAN(p, lan) {
		t.Fatal("trusted local address rejected")
	}
	for _, bad := range []string{"192.168.8.0:48527", "192.168.8.255:48527", "example.com:48527", "224.0.0.1:48527"} {
		if sameLAN(bad, lan) {
			t.Error("bad endpoint", bad)
		}
	}
}

func TestNoClockTimeout(t *testing.T) {
	g := grant{"192.168.8.4:48527", time.Now().Unix() + 60, time.Now().Unix() + 600}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Millisecond)
	defer cancel()
	if awaitReady(ctx, g, func(grant) bool { t.Fatal("consulted network"); return true }) == nil || ctx.Err() == nil {
		t.Fatal("unbounded startup")
	}
}
