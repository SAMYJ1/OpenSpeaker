//go:build darwin

package audio

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestImageRefusesLinksSizesAndDigest(t *testing.T) {
	d := t.TempDir()
	file := filepath.Join(d, "copy")
	l := filepath.Join(d, "link")
	if err := os.WriteFile(file, []byte("test"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(file, l); err != nil {
		t.Fatal(err)
	}
	digest := strings.Repeat("0", 64)
	for _, name := range []string{d, file, l, filepath.Join(d, "unknown")} {
		if verifiedFile(name, digest) {
			t.Fatal("wrong input accepted")
		}
	}
	if err := os.Truncate(file, 40<<20); err != nil {
		t.Fatal(err)
	}
	if verifiedFile(file, digest) || verifiedFile(file, "") || verifiedFile(l, digest) {
		t.Fatal("digest or link accepted")
	}
}

func TestUSBProfileDoesNotTrustNamesOrLogMessages(t *testing.T) {
	for _, value := range []string{"", "adbd", "usb uac & adb start: OK!", "uac2"} {
		result := inspectReleaseUSB(func(_ string, _ int64) []byte { return []byte(value) })
		if result.Matched || result.LiveEnumerated || result.ProgramChannelVerified || result.NormalStartup != "unknown" || result.Restart != "unknown" {
			t.Fatalf("an unrecognized script must not identify a mode: %+v", result)
		}
	}
}
