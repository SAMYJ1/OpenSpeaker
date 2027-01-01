//go:build linux && oh2p_trial

package audio

import (
	"context"
	"os"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

func TestMarkerFilter(t *testing.T) {
	for _, item := range []struct {
		mask     uint32
		name     string
		expected indicator
	}{
		{syscall.IN_CREATE, "mute", micStop}, {syscall.IN_DELETE, "mute", micChanged},
		{syscall.IN_MOVED_TO, "mute", micStop}, {syscall.IN_MOVED_FROM, "mute", micChanged},
		{syscall.IN_CLOSE_WRITE, "player_wakeup", factoryWake}, {syscall.IN_MOVED_TO, "player_wakeup", factoryWake},
		{syscall.IN_CLOSE_WRITE, "unrelated", ""}, {syscall.IN_CLOSE_WRITE, "player_wakeup-2", ""},
		{syscall.IN_MOVE_SELF, "", gap}, {syscall.IN_IGNORED, "", gap}, {syscall.IN_Q_OVERFLOW, "", gap},
	} {
		if markerEvent(item.mask, []byte(item.name)) != item.expected {
			t.Error("wrong event", item.expected)
		}
	}
	if processMarkers([]byte{1}, func(indicator) bool { return true }) {
		t.Fatal("short read")
	}
}
func TestDisabledBeforeAnyObservation(t *testing.T) {
	if runTrial(context.Background(), "/no-pair", func() bool { return false }, nil) == nil {
		t.Fatal("unverified build")
	}
	if runTrial(context.Background(), "/no-pair", func() bool { return true }, nil) == nil {
		t.Fatal("missing pairing")
	}
}

// A short pulse can be entirely between two 500 ms snapshot polls. Exercise
// the kernel watch and two rewrites of a stale marker in a disposable folder.
func TestWatchShortMuteAndRepeatedWake(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
	defer cancel()
	work := t.TempDir()
	dir := filepath.Join(work, "events")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	path := func(n string) string { return filepath.Join(dir, n) }
	write := func(n string) {
		t.Helper()
		if err := os.WriteFile(path(n), []byte("fixture"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	write("player_wakeup")
	ch, err := markerWatch(ctx, dir)
	if err != nil {
		t.Fatal(err)
	}
	want := func(value indicator) {
		t.Helper()
		select {
		case result, ok := <-ch:
			if !ok || value != result {
				t.Errorf("expected %q, got %q", value, result)
			}
		case <-ctx.Done():
			t.Fatal("marker event not observed")
		}
	}
	write("unrelated")
	write("mute")
	if err := os.Remove(path("mute")); err != nil {
		t.Fatal(err)
	}
	want(micStop)
	want(micChanged)
	for i := 0; i < 2; i++ {
		write("player_wakeup")
		want(factoryWake)
	}
	if err := os.Rename(dir, dir+".moved"); err != nil {
		t.Fatal(err)
	}

	select {
	case e, ok := <-ch:
		if ok {
			t.Fatalf("stale observer after directory move: %q", e)
		}
	case <-ctx.Done():
		t.Fatal("lost directory not detected")
	}
}

func TestReadOnlyNamedMTD(t *testing.T) {
	src := map[string]string{
		"/sys/class/mtd/mtd8/name":       "system0",
		"/sys/class/mtd/mtd8/size":       "41943040",
		"/sys/class/block/mtdblock8/dev": "31:8",
		"/proc/mtd":                      "mtd8: 02800000 00020000 \"system0\"\nmtd9: 02800000 00020000 \"system1\"",
		"/proc/self/mountinfo":           "32 1 31:8 / / ro,relatime - squashfs /dev/root ro",
	}
	test := func(v string) bool {
		return slotWithEvidence([]byte(v), func(s string) bool { return numericMTD(s, func(p string) string { return src[p] }) })
	}
	ok := "root=/dev/mtdblock8 ro boot_part=boot0"
	if !test(ok) {
		t.Fatal("three matching sources not recognized")
	}
	for _, v := range []string{"root=/dev/mtdblock9", "root=/dev/mtdblock08", ok + " boot_source=boot1", ok + " androidboot.slot_suffix=_b", ok + " root=system1", "root=/dev/mtdblock../8"} {
		if test(v) {
			t.Fatalf("ambiguous %q", v)
		}
	}
	for field, old := range src {
		delete(src, field)
		if test(ok) {
			t.Fatal("missing field", field)
		}
		src[field] = old
	}
	for field, v := range map[string]string{
		"/sys/class/mtd/mtd8/name":       "system1",
		"/sys/class/mtd/mtd8/size":       "41000000",
		"/sys/class/block/mtdblock8/dev": "31:9",
		"/proc/mtd":                      "mtd8: 02800000 00020000 \"system1\"",
		"/proc/self/mountinfo":           "32 1 31:8 / / rw,relatime - squashfs /dev/root rw",
	} {
		old := src[field]
		src[field] = v
		if test(ok) {
			t.Fatal("conflict", field)
		}
		src[field] = old
	}
}
