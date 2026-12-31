//go:build linux

package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"strconv"
	"strings"
	"syscall"
)

// All results are allowlisted. Never print raw boot arguments, device identity,
// network settings, paths from the device, arbitrary system info or audio data.
type validation struct {
	Architecture  string            `json:"architecture"`
	TargetOK      bool              `json:"oh2p_32"`
	DeclaredCPU   bool              `json:"arm_cortex_a9_profile"`
	BootHint      string            `json:"boot_hint"`
	Kernel        string            `json:"kernel"`
	AvailKiB      int64             `json:"memory_available_kib"`
	LocationsKiB  map[string]uint64 `json:"mount_available_kib"`
	StorageBytes  map[string]uint64 `json:"reported_region_bytes"`
	CaptureAlias  bool              `json:"shared_capture_declared"`
	CaptureDevice bool              `json:"pcm_00_03_listed"`
	StockPlayer   bool              `json:"playback_program_present"`
	Gate          string            `json:"device_gate"`
}

func readField(path string) string {
	b, e := os.ReadFile(path)
	if e != nil || len(b) > 262144 {
		return ""
	}
	return strings.TrimSpace(string(b))
}
func namedRegion(s string) bool {
	switch s {
	case "boot0", "boot1", "system0", "system1", "data", "userdata", "ubi":
		return true
	}
	return false
}
func numeric(s string) uint64 { i, _ := strconv.ParseUint(strings.TrimSpace(s), 10, 64); return i }
func deviceMetadata(prefix string) validation {
	path := func(name string) string { return filepath.Join(prefix, name) }
	val := func(name string) string { return readField(path(name)) }
	build := val("/etc/openwrt_release")
	info := validation{Architecture: runtime.GOARCH,
		TargetOK: strings.Contains(build, "meson/oh2p_32"), DeclaredCPU: strings.Contains(build, "arm_cortex-a9"),
		BootHint: "unknown", AvailKiB: -1, Gate: "unverified: audio disabled",
		LocationsKiB: map[string]uint64{}, StorageBytes: map[string]uint64{}}
	info.Kernel = regexp.MustCompile(`^[0-9]+[.][0-9]+([.][0-9]+)?`).FindString(val("/proc/sys/kernel/osrelease"))
	if s := regexp.MustCompile(`(?m)^MemAvailable:\s+([0-9]+)`).FindStringSubmatch(val("/proc/meminfo")); len(s) > 1 {
		info.AvailKiB = int64(numeric(s[1]))
	}
	for _, dir := range []string{"/", "/data", "/tmp", "/overlay"} {
		var st syscall.Statfs_t
		if syscall.Statfs(path(dir), &st) == nil {
			info.LocationsKiB[dir] = uint64(st.Bavail) * uint64(st.Bsize) / 1024
		}
	}
	for _, m := range regexp.MustCompile(`(?m)^mtd[0-9]+:\s+([0-9a-fA-F]+)\s+[0-9a-fA-F]+\s+"([a-z0-9]+)"`).FindAllStringSubmatch(val("/proc/mtd"), -1) {
		if namedRegion(m[2]) {
			n, _ := strconv.ParseUint(m[1], 16, 64)
			info.StorageBytes["mtd/"+m[2]] = n
		}
	}
	volumes, _ := filepath.Glob(path("/sys/class/ubi/ubi*_*"))
	for _, v := range volumes {
		name := readField(v + "/name")
		if namedRegion(name) {
			n := numeric(readField(v+"/reserved_ebs")) * numeric(readField(v+"/usable_eb_size"))
			if n > 0 {
				info.StorageBytes["ubi/"+name] = n
			}
		}
	}
	blocks, _ := filepath.Glob(path("/sys/class/block/*"))
	for _, v := range blocks {
		for _, line := range strings.Split(readField(v+"/uevent"), "\n") {
			if !strings.HasPrefix(line, "PARTNAME=") {
				continue
			}
			name := strings.TrimPrefix(line, "PARTNAME=")
			if namedRegion(name) {
				info.StorageBytes["block/"+name] = numeric(readField(v+"/size")) * 512
			}
		}
	}
	hint := regexp.MustCompile(`(?:^|\s)(?:root|ubi[.]mtd|boot_part|boot_source)=[^ \t]*(system[01]|boot[01])(?:\s|$|,)`).FindAllStringSubmatch(val("/proc/cmdline"), -1)
	if len(hint) == 1 {
		info.BootHint = hint[0][1]
	}
	conf := val("/etc/asound.conf")
	info.CaptureAlias = strings.Contains(conf, "pcm.mico_record") && strings.Contains(conf, "dsnoop")
	info.CaptureDevice = strings.Contains(val("/proc/asound/pcm"), "00-03")
	_, err := os.Stat(path("/usr/bin/aplay"))
	info.StockPlayer = err == nil
	return info
}
func inspect() error { return json.NewEncoder(os.Stdout).Encode(deviceMetadata("/")) }
