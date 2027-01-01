//go:build oh2p_trial

package audio

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestNamedSlotOnly(t *testing.T) {
	for _, cmd := range []string{"root=ubi0:system0 boot_source=boot0", "console=tty0 ubi.mtd=system0,128 root=ubi0:system0", "root=/dev/mtd/by-name/system0 ro"} {
		if !firstSlot([]byte(cmd)) {
			t.Fatalf("expected named test system %q", cmd)
		}
	}
	for _, cmd := range []string{"", "system0", "boot_part=boot0", "root=/dev/mmcblk0p6", "root=ubi0:system1 boot_part=boot0", "boot_part=boot1 root=ubi0:system0", "root=system0 root=system1", "root=system0,system1", "boot_source=unknown root=system0", "ubi.mtd=system0 root=ubi0:userdata", "root=system01", "root=system0 root=system0"} {
		if firstSlot([]byte(cmd)) {
			t.Errorf("ambiguous %q", cmd)
		}
	}
}
func TestShortLocalGrant(t *testing.T) {
	now := time.Unix(1700000000, 0)
	good := grant{"192.168.7.15:48527", now.Unix() - 2, now.Unix() + 500}
	if !good.valid(now) {
		t.Fatal("grant")
	}
	for _, addr := range []string{"127.0.0.1:48527", "0.0.0.0:48527", "8.8.8.8:5000", "10.0.0.1:0", "10.0.0.1:22", "[::1]:2345", "router.local:3000", "224.1.1.1:4000"} {
		g := good
		g.Endpoint = addr
		if g.valid(now) {
			t.Error(addr)
		}
	}
	for _, offset := range []int64{-1, 0, 90, 901} {
		g := good
		g.Until = now.Unix() + offset
		if g.valid(now) {
			t.Fatal("time bound")
		}
	}
	for _, age := range []int64{-2, 901} {
		g := good
		g.Start = now.Unix() - age
		if g.valid(now) {
			t.Fatal("clock")
		}
	}
}
func TestPairingRefusal(t *testing.T) {
	d := t.TempDir()
	if _, cfg, err := config(d, time.Now()); cfg != nil || err == nil {
		t.Fatal("empty pairing")
	}
	p := filepath.Join(d, "permit.json")
	if err := os.WriteFile(p, []byte(`{"endpoint":"10.0.0.1:5555","endpoint":"10.0.0.2:5555"}`), 0600); err != nil {
		t.Fatal(err)
	}
	if _, cfg, err := config(d, time.Now()); cfg != nil || err == nil {
		t.Fatal("malformed permit")
	}
	if err := os.Chmod(p, 0644); err != nil {
		t.Fatal(err)
	}
	if readPrivate(p) != nil {
		t.Fatal("public file read")
	}
	link := filepath.Join(d, "link")
	if err := os.Symlink(p, link); err != nil {
		t.Fatal(err)
	}
	if readPrivate(link) != nil {
		t.Fatal("link read")
	}
}
func TestNoMediaOrMetadata(t *testing.T) {
	f := fixture()
	requests := []query{}
	s := sampler(clearMarkers, func(_ context.Context, q query) []byte {
		requests = append(requests, q)
		return map[query][]byte{microphone: f.mic, lightsStatus: f.led, media: f.volume, softvol: f.mix, playerContext: f.context}[q]
	}, false)
	v := s(context.Background(), 0)
	if v.Left != 160 || v.Media != 160 || v.TTS != -1 || v.Stop || v.Mic != 0 || len(requests) != 4 {
		t.Fatal(v)
	}
	for _, q := range requests {
		if q == playerContext {
			t.Fatal("metadata request")
		}
	}
	data, err := json.Marshal(v)
	if err != nil || strings.Contains(string(data), "SHOULD_NOT") || bytes.Contains(data, []byte("title")) {
		t.Fatal("non-numeric data escaped")
	}
	m := clearMarkers()
	m.Mute = present
	f.last = m
	if !numeric(decode(f), true).Stop {
		t.Fatal("button override")
	}
	if !numeric(decode(readings{}), false).Stop {
		t.Fatal("unknown treated as safe")
	}
}
func TestTraceLimitsAndMarkerGap(t *testing.T) {
	c := make(chan indicator, 3)
	c <- factoryWake
	c <- micStop
	c <- gap
	var b bytes.Buffer
	if observe(context.Background(), &b, c, func(context.Context, int) reading { return reading{} }, time.Second) == nil {
		t.Fatal("missed gap")
	}
	if !strings.Contains(b.String(), "observer_gap") || strings.Contains(b.String(), `"event":"end"`) {
		t.Fatal("gap masked")
	}
	c = make(chan indicator)
	if observe(context.Background(), &b, c, nil, trialLimit+time.Second) == nil {
		t.Fatal("duration")
	}
	w := output{seq: maxRecords, w: io.Discard, start: time.Now()}
	if w.emit(started, nil) == nil {
		t.Fatal("overflow")
	}
}
func TestCancelObservation(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	b := new(bytes.Buffer)
	c := make(chan indicator)
	seen := make(chan bool, 1)
	go func() { <-seen; cancel() }()
	err := observe(ctx, b, c, func(ctx context.Context, _ int) reading {
		seen <- true
		<-ctx.Done()
		return reading{}
	}, time.Second)
	if !errors.Is(err, errObservation) || strings.Contains(b.String(), `"event":"end"`) {
		t.Fatal("unfinished observation accepted")
	}
}
func TestBoundedSuccess(t *testing.T) {
	c := make(chan indicator, 3)
	c <- factoryWake
	c <- micStop
	c <- micChanged
	b := new(bytes.Buffer)
	err := observe(context.Background(), b, c, func(context.Context, int) reading { return reading{Mic: 1, Stop: true} }, 160*time.Millisecond)
	if err != nil {
		t.Fatal(err)
	}
	var last int64
	rows := strings.Split(strings.TrimSpace(b.String()), "\n")
	if len(rows) != 6 {
		t.Fatal(len(rows))
	}
	for i, line := range rows {
		var row traceEvent
		if json.Unmarshal([]byte(line), &row) != nil || row.Seq != i || row.MS < last {
			t.Fatal("sequence")
		}
		last = row.MS
	}
	if !strings.Contains(rows[5], `"event":"end"`) {
		t.Fatal("no end")
	}
}

// Parser-only cases. The real trial also requires mounted system evidence.
func firstSlot(raw []byte) bool {
	return slotWithEvidence(raw, func(id string) bool { return id == "system0" })
}
