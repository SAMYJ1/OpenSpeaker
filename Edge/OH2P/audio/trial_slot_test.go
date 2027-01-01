//go:build oh2p_trial

package audio

import (
	"reflect"
	"slices"
	"strings"
	"testing"
)

func TestRC2ReportedSlotGap(t *testing.T) {
	// Synthetic root layout based on the existing read-only MTD fixture.
	// The real unit returned 01 02 03 12 without exposing its command line.
	data := slotFixture()
	original := []int{1, 2, 3, 12}
	for _, tc := range []struct{ name, cmd string }{
		{"numeric_control", "root=/dev/mtdblock8 ro boot_part=boot0"},
		{"root_alias", "root=/dev/root ro boot_part=boot0"},
		{"no_named_root", "ro boot_part=boot0"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			codes := []int{1, 2, 3}
			history = eventHistory{save: func(c checkpoint) { codes = append(codes, int(c)) }}
			defer func() { history = eventHistory{} }()
			confirmed := slotWithEvidence([]byte(tc.cmd), func(id string) bool {
				return numericMTD(id, func(name string) string { return data[name] })
			})
			if confirmed {
				note(slotOK)
			} else {
				note(slotUnconfirmed)
			}
			if !confirmed || reflect.DeepEqual(original, codes) {
				t.Errorf("before version + LAN, observed steps %v; expected confirmed read-only system0", codes)
			}
		})
	}
}

func slotFixture() map[string]string {
	return map[string]string{
		"/sys/class/mtd/mtd8/name":       "system0",
		"/sys/class/mtd/mtd8/size":       "41943040",
		"/sys/class/block/mtdblock8/dev": "31:8",
		"/proc/mtd":                      "mtd8: 02800000 00020000 \"system0\"\nmtd9: 02800000 00020000 \"system1\"",
		"/proc/self/mountinfo":           "32 1 31:8 / / ro,relatime - squashfs /dev/root ro",
	}
}

const mountPath = "/proc/self/mountinfo"
const overlayRoot = "41 1 0:35 / / rw - overlay overlayfs:/overlay rw,lowerdir=/rom,upperdir=/overlay/upper,workdir=/overlay/work"
const romMount = "32 41 31:8 / /rom ro,relatime - squashfs /dev/mtdblock8 ro"

func confirmedFixture(cmd string, src map[string]string) bool {
	return slotWithEvidence([]byte(cmd), func(id string) bool {
		g := fixtureGuard(strings.Contains(src[mountPath], " - overlay "))
		return g.confirm(id, func(name string) string { return src[name] })
	})
}
func TestMountRequiresSingleReadonlyOrigin(t *testing.T) {
	good := slotFixture()[mountPath]
	for _, layout := range []string{good, romMount + "\n" + overlayRoot, overlayRoot + "\n" + romMount} {
		src := slotFixture()
		src[mountPath] = layout
		if !confirmedFixture("ro", src) {
			t.Fatal("consistent immutable mount rejected")
		}
	}
	for name, value := range map[string]string{
		"no-root": romMount, "empty": "", "overlay-only": overlayRoot,
		"duplicate": good + "\n" + good, "two-roots": overlayRoot + "\n" + good,
		"rom-alongside-direct": romMount + "\n" + good, "subdirectory": "32 1 31:8 /other / ro - squashfs /dev/root ro",
		"mutable":                  "32 1 31:8 / / rw - squashfs /dev/root ro",
		"superblock-mutable":       "32 1 31:8 / / ro - squashfs /dev/root rw",
		"other-filesystem":         "32 1 31:8 / / ro - ext4 /dev/root ro",
		"other-device":             "32 1 31:9 / / ro - squashfs /dev/root ro",
		"source-minor-conflict":    "32 1 31:8 / / ro - squashfs /dev/mtdblock9 ro",
		"not-mtd":                  "32 1 8:8 / / ro - squashfs /dev/root ro",
		"overlay-other-lower":      romMount + "\n41 1 0:35 / / rw - overlay overlay rw,lowerdir=/data",
		"overlay-two-lowers":       romMount + "\n" + overlayRoot + ",lowerdir=/data",
		"overlay-unrelated-parent": good + "\n" + overlayRoot + "\n" + romMount,
		"invalid-mount-id":         "abc 1 31:8 / / ro - squashfs /dev/root ro",
		"inconsistent-flags":       "32 1 31:8 / / ro,rw - squashfs /dev/root ro",
		"duplicate-option":         "32 1 31:8 / / ro,ro - squashfs /dev/root ro",
		"invalid-separator":        good + " - other",
	} {
		t.Run(name, func(t *testing.T) {
			for _, cmd := range []string{"ro", "root=/dev/root ro", "root=system0", "root=/dev/mtdblock8"} {
				src := slotFixture()
				src[mountPath] = value
				if confirmedFixture(cmd, src) {
					t.Fatalf("ambiguous or conflicting mount accepted for %q", cmd)
				}
			}
		})
	}
}

func TestPartitionSourcesMustAgree(t *testing.T) {
	for path := range slotFixture() {
		src := slotFixture()
		delete(src, path)
		if confirmedFixture("ro", src) {
			t.Errorf("missing %s", path)
		}
	}
	base := slotFixture()["/proc/mtd"]
	for _, tc := range []struct{ k, v string }{
		{"/sys/class/mtd/mtd8/name", "system1"},
		{"/sys/class/mtd/mtd8/size", "41943041"},
		{"/sys/class/block/mtdblock8/dev", "31:9"},
		{"/proc/mtd", base + "\nmtd4: 02800000 00020000 \"system0\""},
		{"/proc/mtd", base + "\nmtd8: 02800000 00020000 \"system1\""},
		{"/proc/mtd", base + "\nmtd8: 02800000 00020000 \"system0\" extra"},
		{"/proc/mtd", base + "\nmtd10: 02800000 00020000 \"system0\" extra"},
		{"/proc/mtd", "mtd8: 02000000 00020000 \"system0\""},
		{"/proc/mtd", "mtd8: 02800000 00000000 \"system0\""},
		{"/proc/mtd", "mtd8: 02800000 XXXXXXXX \"system0\""},
		{"/proc/mtd", "mtd8: 02800000 00020000 \"system1\""},
		{"/proc/mtd", base + "\nmtd08: 02800000 00020000 \"system1\""},
		{"/proc/mtd", base + "\nmtd11:"},
	} {
		src := slotFixture()
		src[tc.k] = tc.v
		for _, c := range []string{"root=/dev/root", "ro", "root=system0", "root=/dev/mtdblock8"} {
			if confirmedFixture(c, src) {
				t.Errorf("unsafe acceptance, %s=%q", tc.k, tc.v)
				break
			}
		}
	}
}

func TestExplicitConflictsNeverFallBack(t *testing.T) {
	src := slotFixture()
	for _, arg := range []string{
		"", "    ", "boot_part", "root=", "root=system1", "root=/dev/block/by-name/system1",
		"root=/dev/root boot_source=boot1", "boot_source=unknown", "boot_part=1",
		"root=system0 root=/dev/root", "root=system0 androidboot.slot_suffix=_a",
		"boot_part=boot0 boot_part=boot0", "root=system0 root=system0", "root=/dev/mtdblock9",
		"root=ubi0:userdata", "root=/data", "root=/dev/mtdblock08", "root=/dev/mtdblock../8",
		"root=/dev/root ubi.mtd=7", "root=system0 ubi.mtd=system1", "ubi.mtd=system0,invalid",
		"root=/dev/root\x00", "root=system0 -- root=system1", "ro \"boot_part=boot1\"",
	} {
		if confirmedFixture(arg, src) {
			t.Fatalf("unsupported input passed %q", arg)
		}
	}
	if slotWithEvidence([]byte("root=system0"), nil) {
		t.Error("must have live corroboration")
	}
}

func TestOpenWrtPivot(t *testing.T) {
	src := slotFixture()
	for _, rw := range []string{"/overlay", "/tmp/root"} {
		start := "41 1 0:35 / / rw - overlay overlayfs:" + rw + " rw,lowerdir=/,upperdir=" + rw + "/upper,workdir=" + rw + "/work"
		src[mountPath] = start + "\n" + romMount
		if !confirmedFixture("root=/dev/root ro", src) {
			t.Errorf("unambiguous pivot rejected")
		}
		for _, v := range []string{
			start, start + "\n32 56 31:8 / /rom ro - squashfs /dev/root ro",
			start + ",lowerdir=/rom\n" + romMount,
			start + ",upperdir=/something/upper\n" + romMount,
			"41 1 0:35 / / rw - overlay overlayfs:/overlay rw,lowerdir=/,upperdir=/data/upper,workdir=/overlay/work\n" + romMount,
			"41 1 0:35 / / rw - overlay overlayfs:/overlay rw,lowerdir=/\n" + romMount,
		} {
			src[mountPath] = v
			if confirmedFixture("ro", src) {
				t.Error("ambiguous pivot accepted")
			}
		}
	}
}

func TestUSBSlotDiagnostics(t *testing.T) {
	for _, tc := range []struct {
		arg, key, value string
		code            int
		allowed         bool
	}{
		{"root=/dev/root", "", "", 7, true}, {"ro", "", "", 8, true}, {"root=system0", "", "", 5, true},
		{"root=/dev/mtdblock8", "", "", 6, true}, {"root=other", "", "", 9, false},
		{"ubi.mtd=7", "", "", 19, false}, {"root=system1", "", "", 13, false},
		{"root=", "", "", 49, false}, {"ro", mountPath, "", 50, false}, {"ro", mountPath, romMount, 51, false},
		{"ro", mountPath, "32 1 31:8 / / rw - squashfs /dev/root rw", 52, false},
		{"root=/dev/mtdblock9", "", "", 53, false}, {"ro", "/proc/mtd", "", 54, false},
		{"ro", "/proc/mtd", "mtd8:", 55, false},
		{"ro", "/proc/mtd", "mtd8: 02800000 00020000 \"system1\"", 56, false},
		{"ro", "/proc/mtd", "mtd8: 02000000 00020000 \"system0\"", 57, false},
		{"ro", "/sys/class/mtd/mtd8/name", "", 58, false},
		{"ro", "/sys/class/mtd/mtd8/name", "system1", 59, false},
		{"ro", "/sys/class/block/mtdblock8/dev", "31:9", 60, false},
		{"ro", mountPath, romMount + "\n" + overlayRoot, 61, true}, {"ro", "", "", 62, true},
	} {
		src := slotFixture()
		if tc.key != "" {
			src[tc.key] = tc.value
		}
		codes := []int{}
		history = eventHistory{save: func(c checkpoint) { codes = append(codes, int(c)) }}
		pass := confirmedFixture(tc.arg, src)
		history = eventHistory{}
		if pass != tc.allowed || !slices.Contains(codes, tc.code) || len(codes) == 0 || codes[0] != 4 {
			t.Errorf("want reason %d, allowed %v; got %v, allowed %v", tc.code, tc.allowed, codes, pass)
		}
	}
}

// The kernel can populate other mounts during early boot. Only the identity of
// the filesystem used as the immutable system must remain stable.
func TestLiveMountReplacedDuringProof(t *testing.T) {
	src := slotFixture()
	checked := 0
	read := func(name string) string {
		if name == mountPath {
			checked++
			if checked > 1 {
				return "83 1 31:8 / / ro - squashfs /dev/root ro"
			}
		}
		return src[name]
	}
	var got []checkpoint
	history = eventHistory{save: func(c checkpoint) { got = append(got, c) }}
	defer func() { history = eventHistory{} }()
	if numericMTD("/dev/root", read) || !slices.Contains(got, slotChanged) {
		t.Fatalf("missing change rejection, steps %v", got)
	}
}

func numericMTD(id string, read func(string) string) bool {
	guard := fixtureGuard(false)
	return guard.confirm(id, read)
}

func TestIdentityAcrossRechecks(t *testing.T) {
	src := slotFixture()
	g := fixtureGuard(false)
	read := func(k string) string { return src[k] }
	if !g.confirm("/dev/root", read) {
		t.Fatal("valid initial state")
	}
	src[mountPath] += "\n99 32 0:33 / /tmp rw - tmpfs tmpfs rw"
	if !g.confirm("/dev/root", read) {
		t.Fatal("unrelated mount")
	}
	src[mountPath] = "84 1 31:8 / / ro - squashfs /dev/root ro"
	if g.confirm("/dev/root", read) || g.confirm("/dev/root", read) {
		t.Fatal("changed identity")
	}
}
