//go:build darwin

package main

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
