//go:build oh2p_trial

package audio

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"
)

// Exercise real authenticated-session entry points without opening a listener.
func TestPrivateFilesHaveDistinctFailures(t *testing.T) {
	dir := t.TempDir()
	if e := os.Chmod(dir, 0700); e != nil {
		t.Fatal(e)
	}
	for _, tc := range []struct {
		label, body string
		want        int
	}{
		{"absent", "", 119}, {"incorrect structure", "{}", 120},
		{"no device credentials", `{"endpoint":"10.0.0.2:48527","not_before":1700000000,"not_after":1700000900}`, 121},
	} {
		t.Run(tc.label, func(t *testing.T) {
			if tc.body != "" {
				if e := os.WriteFile(filepath.Join(dir, "permit.json"), []byte(tc.body), 0600); e != nil {
					t.Fatal(e)
				}
			}
			var got []int
			history = eventHistory{save: func(c checkpoint) { got = append(got, int(c)) }}
			defer func() { history = eventHistory{} }()
			_, cfg, err := config(dir, time.Unix(1700000002, 0))
			if cfg != nil || err == nil || !slices.Contains(got, tc.want) || slices.Contains(got, 32) {
				t.Errorf("failed to isolate cause %d, got %v", tc.want, got)
			}
		})
	}
}
