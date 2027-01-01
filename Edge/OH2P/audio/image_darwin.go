//go:build darwin

package audio

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

// The digest is supplied by the owner from a previously verified manifest.
// The profile hashes represent an already inspected set of audio components.
// Do not extrapolate the known channel assignment to a different build.
func verifiedFile(path, expected string) bool {
	size := int64(40 << 20)
	if len(expected) != 64 {
		return false
	}
	if _, err := hex.DecodeString(expected); err != nil {
		return false
	}
	st, e := os.Lstat(path)
	if e != nil || !st.Mode().IsRegular() || st.Size() != size {
		return false
	}
	file, e := os.Open(path)
	if e != nil {
		return false
	}
	defer file.Close()
	actual, e := file.Stat()
	if e != nil || !os.SameFile(st, actual) {
		return false
	}
	digest := sha256.New()
	n, e := io.Copy(digest, io.LimitReader(file, size+1))
	return e == nil && n == size && strings.EqualFold(expected, hex.EncodeToString(digest.Sum(nil)))
}

func checkImage(args []string) bool {
	if len(args) != 3 || args[0] != "--check-system0" {
		return false
	}
	path, e := filepath.Abs(args[1])
	if e != nil || !verifiedFile(path, args[2]) {
		return false
	}
	tool, e := exec.LookPath("unsquashfs")
	if e != nil || !filepath.IsAbs(tool) {
		return false
	}
	load := func(name string, limit int64) []byte {
		// Only the built-in audio and USB profiles choose image member paths.
		ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
		defer cancel()
		cmd := exec.CommandContext(ctx, tool, "-processors", "1", "-strict-errors", "-no-progress", "-cat", path, strings.TrimPrefix(name, "/"))
		cmd.Env = []string{"LANG=C", "PATH=/usr/bin:/bin", "HOME=/var/empty"}
		cmd.Dir = "/"
		reader, err := cmd.StdoutPipe()
		if err != nil || cmd.Start() != nil {
			return nil
		}
		data, err := io.ReadAll(io.LimitReader(reader, limit+1))
		if err != nil || int64(len(data)) > limit {
			cancel()
			_ = reader.Close()
			_ = cmd.Wait()
			return nil
		}
		if cmd.Wait() != nil || ctx.Err() != nil {
			return nil
		}
		return data
	}
	if !staticMatch(load) {
		return false
	}
	usb := inspectReleaseUSB(load)
	if !verifiedFile(path, args[2]) {
		return false
	}
	result := map[string]any{
		"profile": "OH2P 1.62.2", "source": "offline profile match only",
		"usb_boot_profile": usb,
		"matched_files":    len(profile), "live_device_queried": false, "capture_allowed": false,
		"declared_input": "mico_record", "sample_rate": 48000, "format": "S32_LE",
		"microphone_indices": []int{0, 1, 2}, "reference_index": 3, "physical_positions": "unverified",
		"runtime_microphone": "unknown", "runtime_volume": "unknown", "runtime_assistant": "unknown",
	}
	return json.NewEncoder(os.Stdout).Encode(result) == nil
}
