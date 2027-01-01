//go:build oh2p_trial

package audio

import (
	"fmt"
	"slices"
	"testing"
)

// These are simulated layouts. Do not assume that a real code 52 tells
// us which condition failed, or make a writable mount eligible.
func TestRC3MountFailureDetails(t *testing.T) {
	cases := []struct{ name, layout string }{
		{"internal-path", "32 1 31:8 /part / ro - squashfs /dev/root ro"},
		{"other-type", "32 1 31:8 / / ro - ext4 /dev/root ro"},
		{"mount-rw", "32 1 31:8 / / rw - squashfs /dev/root ro"},
		{"superblock-rw", "32 1 31:8 / / ro - squashfs /dev/root rw"},
		{"rom-type", overlayRoot + "\n32 41 31:8 / /rom ro - ext4 /dev/root ro"},
		{"initial-rootfs", "1 1 0:2 / / rw - rootfs rootfs rw,size=1024k"},
	}
	got := map[string]string{}
	for _, tc := range cases {
		data := slotFixture()
		data[mountPath] = tc.layout
		events := []int{1, 2, 3}
		history = eventHistory{save: func(c checkpoint) { events = append(events, int(c)) }}
		pass := confirmedFixture("ro", data)
		if !pass {
			note(slotUnconfirmed)
		}
		history = eventHistory{}
		if pass {
			t.Errorf("%s must stop before network", tc.name)
		}
		key := fmt.Sprint(events)
		t.Logf("%s %s", tc.name, key)
		if prior := got[key]; prior != "" {
			t.Errorf("indistinguishable: %s and %s", prior, tc.name)
		}
		got[key] = tc.name
	}
}

func TestTemporaryPivotLayout(t *testing.T) {
	const rw = "41 1 0:35 / / rw - overlay overlayfs:/tmp/root/root rw,lowerdir=/,upperdir=/tmp/root/root,workdir=/tmp/root/work"
	for _, tc := range []struct {
		layout string
		want   bool
	}{
		{rw + "\n" + romMount, true}, {romMount + "\n" + rw, true},
		{rw, false}, {rw + "\n32 41 31:8 / /rom rw - squashfs /dev/root ro", false},
		{rw + ",lowerdir=/rom\n" + romMount, false},
		{rw + "/old\n" + romMount, false},
		{"41 1 0:35 / / rw - overlay overlayfs:/tmp/root/root rw,lowerdir=/,upperdir=/wrong,workdir=/tmp/root/work\n" + romMount, false},
	} {
		s := slotFixture()
		s[mountPath] = tc.layout
		if got := confirmedFixture("ro", s); got != tc.want {
			t.Errorf("temporary overlay: want %v, got %v", tc.want, got)
		}
	}
}

func TestBootLayerHasExactlyOneVisibleSystem(t *testing.T) {
	const seed = "1 1 0:2 / / rw,nosuid - rootfs rootfs rw"
	const top = "32 1 31:8 / / ro - squashfs /dev/mtdblock8 ro"
	for _, tc := range []struct {
		layout string
		want   bool
	}{
		{seed + "\n" + top, true}, {top + "\n" + seed, true},
		{seed + "\n" + overlayRoot + "\n" + romMount, true},
		{seed, false}, {seed + "\n" + seed + "\n" + top, false},
		{"1 1 31:9 / / rw - rootfs rootfs rw\n" + top, false},
		{"1 1 0:2 / / rw - tmpfs tmpfs rw\n" + top, false},
		{"1 1 31:9 / / ro - squashfs /dev/mtdblock9 ro\n" + top, false},
		{seed + "\n32 19 31:8 / / ro - squashfs /dev/root ro", false},
		{seed + "\n32 1 31:8 / / rw - squashfs /dev/root ro", false},
		{seed + "\n32 1 31:8 / / ro - squashfs /dev/root rw", false},
		{seed + "\n32 1 31:9 / / ro - squashfs /dev/mtdblock9 ro", false},
		{seed + "\n" + top + "\n32 1 0:5 / /proc rw - proc proc rw", false},
	} {
		s := slotFixture()
		s[mountPath] = tc.layout
		if ok := confirmedFixture("ro", s); ok != tc.want {
			t.Errorf("stack: want %v, got %v", tc.want, ok)
		}
		if confirmedFixture("root=system1", s) {
			t.Fatal("conflicting selector must stop")
		}
	}
}

func fixtureGuard(overlay bool) slotGuard {
	return slotGuard{inspect: func(point string, _ bool) (openedMount, checkpoint) {
		if point == "/" && overlay {
			return openedMount{id: "41", device: "0:35", fs: overlayMagic, readOnly: false}, 0
		}
		if (point == "/rom") != overlay {
			return openedMount{}, directoryUnavailable
		}
		return openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: true}, 0
	}}
}

func TestDirectoryCorroboration(t *testing.T) {
	good := openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: true}
	for _, tc := range []struct {
		fd              openedMount
		errno, expected checkpoint
	}{
		{good, 0, descriptorConfirmed},
		{openedMount{}, directoryUnavailable, directoryUnavailable},
		{openedMount{}, descriptorUnavailable, descriptorUnavailable},
		{openedMount{id: "5", device: "31:8", fs: squashMagic, readOnly: true}, 0, descriptorMountMismatch},
		{openedMount{id: "32", device: "31:9", fs: squashMagic, readOnly: true}, 0, descriptorDeviceMismatch},
		{openedMount{id: "32", device: "31:8", fs: 0x01021994, readOnly: true}, 0, descriptorFSMismatch},
		{openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: false}, 0, descriptorNotReadOnly},
	} {
		src := slotFixture()
		g := slotGuard{inspect: func(q string, _ bool) (openedMount, checkpoint) {
			if q != "/" {
				t.Fatal("unexpected directory")
			}
			return tc.fd, tc.errno
		}}
		var codes []checkpoint
		history = eventHistory{save: func(c checkpoint) { codes = append(codes, c) }}
		pass := g.confirm("/dev/root", func(p string) string { return src[p] })
		history = eventHistory{}
		if pass != (tc.expected == descriptorConfirmed) || !slices.Contains(codes, tc.expected) {
			t.Errorf("evidence reason %d, actual %v", tc.expected, codes)
		}
	}
	src := slotFixture()
	if new(slotGuard).confirm("system0", func(p string) string { return src[p] }) {
		t.Fatal("missing descriptor evidence")
	}
}
func TestMountIDIsUnique(t *testing.T) {
	if fdMountID("pos:\t0\nflags:\t0\nmnt_id:\t158") != "158" {
		t.Fatal("missing kernel ID")
	}
	for _, s := range []string{"", "mnt_id: 0", "mnt_id: -1", "mnt_id: +3", "mnt_id: 03", "mnt_id: 32 1", "mnt_id: 1\nmnt_id: 1", "mnt_id: 1\nmnt_id: 2", "mnt_id: 1\nmnt_id:", "mnt_id: 9999999999999999999999", "pos: 1"} {
		if fdMountID(s) != "" {
			t.Fatalf("invalid ID accepted")
		}
	}
}
func TestHistoryCapacityAndHighCodes(t *testing.T) {
	var got []checkpoint
	h := eventHistory{save: func(c checkpoint) { got = append(got, c) }}
	h.mark(255)
	h.mark(0)
	h.mark(1)
	h.mark(2)
	h.mark(93)
	h.mark(93)
	for i := 3; i < 255; i++ {
		h.mark(checkpoint(i))
	}
	if len(got) != 62 || got[0] != 93 || got[1] != 3 {
		t.Fatalf("unsafe record count or duplicate: %v", got)
	}
}
