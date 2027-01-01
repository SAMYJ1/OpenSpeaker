//go:build oh2p_trial

package audio

import (
	"slices"
	"testing"
)

// Linux 4.9 can report a writable attachment and a read-only superblock,
// omit ST_RDONLY in fstatfs, and report effective ro in /proc/self/mounts.
const mixedRoot = "32 1 31:8 / / rw,nosuid,nodev,noexec,relatime - squashfs /dev/root ro"
const effectiveRoot = "/dev/root / squashfs ro,nosuid,nodev,noexec,relatime 0 0"

func observedFixture() map[string]string {
	data := slotFixture()
	data[mountPath] = mixedRoot
	data["/proc/self/mounts"] = effectiveRoot
	return data
}

func TestRC4EffectiveReadOnly(t *testing.T) {
	data := observedFixture()
	var codes []checkpoint
	history = eventHistory{save: func(c checkpoint) { codes = append(codes, c) }}
	defer func() { history = eventHistory{} }()
	g := slotGuard{inspect: func(point string, query bool) (openedMount, checkpoint) {
		if point != "/" || !query {
			t.Fatal("unexpected directory")
		}
		return openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: false, access: accessReadOnly}, 0
	}}
	ok := slotWithEvidence([]byte("ro"), func(id string) bool { return g.confirm(id, func(k string) string { return data[k] }) })
	if !ok || !slices.Contains(codes, mountWritable) || !slices.Contains(codes, effectiveConfirmed) || !slices.Contains(codes, descriptorNoROFlag) || slices.Contains(codes, descriptorNotReadOnly) {
		t.Fatalf("effective read-only root did not pass the whole slot check: %v", codes)
	}
}

func TestMixedProofMustFailClosed(t *testing.T) {
	for name, summary := range map[string]string{
		"empty": "", "no-root": "/dev/root /rom squashfs ro 0 0",
		"duplicate":            effectiveRoot + "\n" + effectiveRoot,
		"another-source":       "/dev/mtdblock9 / squashfs ro 0 0",
		"another-type":         "/dev/root / ext4 ro 0 0",
		"another-flag":         "/dev/root / squashfs rw 0 0",
		"conflicting-flags":    "/dev/root / squashfs ro,rw 0 0",
		"no-mode":              "/dev/root / squashfs nosuid 0 0",
		"duplicate-mode":       "/dev/root / squashfs ro,ro 0 0",
		"bad-header":           "short\n" + effectiveRoot,
		"incomplete":           effectiveRoot + "\nbroken",
		"binary":               effectiveRoot + "\nempty /tmp tmpfs rw,\x00 0 0",
		"overlay-also-present": effectiveRoot + "\n/dev/mtdblock9 /rom squashfs ro 0 0",
	} {
		t.Run(name, func(t *testing.T) {
			data := observedFixture()
			data["/proc/self/mounts"] = summary
			g := mixedGuard(accessReadOnly, false)
			if g.confirm("", func(k string) string { return data[k] }) {
				t.Error("ambiguous summary admitted")
			}
		})
	}
}
func mixedGuard(access checkpoint, bit bool) slotGuard {
	return slotGuard{inspect: func(point string, query bool) (openedMount, checkpoint) {
		if point != "/" || !query {
			return openedMount{}, descriptorUnavailable
		}
		return openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: bit, access: access}, 0
	}}
}
func TestMixedEvidenceMatrix(t *testing.T) {
	// Cross-product of actual filesystem responses, both forms of the directory
	// flag, and the summary. Only EROFS establishes an independent read-only result.
	for _, bit := range []bool{true, false} {
		for _, access := range []checkpoint{0, accessReadOnly, accessWritable, accessUnconfirmed, 255} {
			for _, summary := range []string{effectiveRoot, "", "/dev/root / squashfs rw 0 0"} {
				data := observedFixture()
				data["/proc/self/mounts"] = summary
				g := mixedGuard(access, bit)
				got := g.confirm("", func(k string) string { return data[k] })
				want := summary == effectiveRoot && access == accessReadOnly
				if got != want {
					t.Errorf("flag %v, check %v, summary %q: accepted %v", bit, access, summary, got)
				}
			}
		}
	}
}
func TestMixedGuardDoesNotReplaceOtherChecks(t *testing.T) {
	for key, change := range map[string]string{
		"/proc/mtd":                      "mtd8: 02800000 00020000 \"system1\"",
		"/sys/class/mtd/mtd8/name":       "system1",
		"/sys/class/mtd/mtd8/size":       "41943041",
		"/sys/class/block/mtdblock8/dev": "31:7",
	} {
		src := observedFixture()
		src[key] = change
		g := mixedGuard(accessReadOnly, false)
		if g.confirm("", func(k string) string { return src[k] }) {
			t.Errorf("%s disagreement ignored", key)
		}
	}
	for _, layout := range []string{
		"32 1 31:8 / / rw - squashfs /dev/root rw",
		"32 1 31:8 / / ro - squashfs /dev/root rw",
		"32 1 31:8 /part / rw - squashfs /dev/root ro",
		"32 1 31:8 / / rw - tmpfs /dev/root ro",
		"32 1 31:8 / / rw,ro - squashfs /dev/root ro",
		"32 1 31:8 / / rw - squashfs /dev/root ro,rw",
		"1 1 0:2 / / rw - rootfs rootfs rw\n" + mixedRoot,
		overlayRoot + "\n32 41 31:8 / /rom rw - squashfs /dev/root ro",
	} {
		src := observedFixture()
		src[mountPath] = layout
		g := mixedGuard(accessReadOnly, false)
		if g.confirm("", func(k string) string { return src[k] }) {
			t.Error("wrong layout admitted")
		}
	}
	for _, hint := range []string{"root=system1", "root=/dev/mtdblock7", "boot_part=boot1", "root=/dev/root root=system0"} {
		g := mixedGuard(accessReadOnly, false)
		data := observedFixture()
		if slotWithEvidence([]byte(hint), func(s string) bool { return g.confirm(s, func(k string) string { return data[k] }) }) {
			t.Errorf("conflicting boot fields admitted")
		}
	}
}
func TestMixedProofRepeated(t *testing.T) {
	data := observedFixture()
	g := mixedGuard(accessReadOnly, false)
	times := 0
	read := func(k string) string {
		if k == "/proc/self/mounts" {
			times++
			if times == 2 {
				return ""
			}
		}
		return data[k]
	}
	if g.confirm("", read) || times != 2 {
		t.Fatalf("lost second summary check (%d reads)", times)
	}
	g = mixedGuard(accessReadOnly, false)
	stable := func(k string) string { return data[k] }
	if !g.confirm("", stable) {
		t.Fatal("initial evidence")
	}
	g.inspect = mixedGuard(accessReadOnly, true).inspect
	if g.confirm("", stable) {
		t.Fatal("changed directory flags")
	}
	g = mixedGuard(accessReadOnly, false)
	if !g.confirm("", stable) {
		t.Fatal("initial evidence")
	}
	data[mountPath] = slotFixture()[mountPath]
	g.inspect = fixtureGuard(false).inspect
	if g.confirm("", stable) {
		t.Fatal("attachment changed under a pinned ID")
	}
}

func TestStep87RequiresSpecificProof(t *testing.T) {
	for _, tc := range []struct {
		summary      string
		access, want checkpoint
	}{
		{"", accessReadOnly, summaryUnavailable},
		{"malformed", accessReadOnly, summaryAmbiguous},
		{"/dev/mtdblock9 / squashfs ro 0 0", accessReadOnly, summaryWrongSource},
		{"/dev/root / squashfs rw 0 0", accessReadOnly, summaryNotReadOnly},
		{effectiveRoot, accessWritable, accessWritable},
		{effectiveRoot, accessUnconfirmed, accessUnconfirmed},
		{effectiveRoot, 0, accessUnconfirmed},
	} {
		data := observedFixture()
		data["/proc/self/mounts"] = tc.summary
		g := mixedGuard(tc.access, false)
		var got []checkpoint
		history = eventHistory{save: func(c checkpoint) { got = append(got, c) }}
		ok := g.confirm("", func(k string) string { return data[k] })
		history = eventHistory{}
		if ok || !slices.Contains(got, tc.want) || !slices.Contains(got, descriptorNotReadOnly) || !slices.Contains(got, mountNotImmutable) || slices.Contains(got, effectiveConfirmed) || slices.Contains(got, tableOK) || slices.Contains(got, tcpStart) {
			t.Errorf("invalid mixed result; wanted %d then 87 and 52, got %v", tc.want, got)
		}
	}
}

func TestReadOnlyMixedRecheckAlsoBeforeObservation(t *testing.T) {
	src := observedFixture()
	g := mixedGuard(accessReadOnly, false)
	counted := 0
	read := func(k string) string {
		if k == "/proc/self/mounts" {
			counted++
		}
		return src[k]
	}
	for i := 0; i < 3; i++ {
		if !g.confirm("/dev/root", read) {
			t.Fatal("stable root denied")
		}
	}
	if counted != 6 {
		t.Errorf("expected 6 fresh reads, got %d", counted)
	}
	src["/proc/self/mounts"] = "/dev/root / squashfs rw 0 0"
	if g.confirm("/dev/root", read) {
		t.Error("old decision reused")
	}
}

func TestConventionalReadOnlyStillRequiresDirectoryFlag(t *testing.T) {
	src := slotFixture()
	src["/proc/self/mounts"] = effectiveRoot
	var got []checkpoint
	history = eventHistory{save: func(c checkpoint) { got = append(got, c) }}
	defer func() { history = eventHistory{} }()
	g := slotGuard{inspect: func(point string, query bool) (openedMount, checkpoint) {
		if point != "/" || query {
			t.Fatal("unexpected mixed-flag check")
		}
		return openedMount{id: "32", device: "31:8", fs: squashMagic, readOnly: false, access: accessReadOnly}, 0
	}}
	if g.confirm("", func(k string) string { return src[k] }) || !slices.Contains(got, descriptorNotReadOnly) || slices.Contains(got, checkingEffective) {
		t.Fatalf("conventional path lost guard: %v", got)
	}
}
