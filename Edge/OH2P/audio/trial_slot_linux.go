//go:build linux && oh2p_trial

package audio

import (
	"io"
	"os"
	"strings"
)

// Only fixed paths and canonical decimal MTD indices are read.
func readSlotField(name string) string {
	f, err := os.Open(name)
	if err != nil {
		return ""
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, 65537))
	if err != nil || len(data) > 65536 {
		return ""
	}
	return strings.TrimSpace(string(data))
}
