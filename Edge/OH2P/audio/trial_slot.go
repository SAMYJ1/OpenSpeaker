//go:build oh2p_trial

package audio

import (
	"strconv"
	"strings"
)

func rejectSlot(c checkpoint) bool {
	note(c)
	return false
}

// No selector is authoritative by itself. Parse all recognized fields before
// invoking the independent, read-only check, even if the first field matches.
func slotWithEvidence(raw []byte, confirm func(string) bool) bool {
	note(slotChecking)
	if confirm == nil || len(raw) == 0 || len(raw) > 16384 || strings.TrimSpace(string(raw)) == "" || strings.IndexByte(string(raw), 0) >= 0 {
		return rejectSlot(invalidBootText)
	}
	seen := map[string]bool{}
	root := ""
	named := false
	for _, field := range strings.Fields(string(raw)) {
		key, v, hasValue := strings.Cut(field, "=")
		// Never let quotes hide a selector from the conflict check.
		cleanKey := strings.Trim(key, "\"'")
		switch cleanKey {
		case "root", "ubi.mtd", "boot_part", "boot_source", "androidboot.slot_suffix", "androidboot.slot":
		default:
			continue
		}
		if !hasValue || key != cleanKey || v == "" {
			return rejectSlot(invalidBootText)
		}
		if seen[key] {
			note(slotConflict)
			return false
		}
		seen[key] = true
		switch key {
		case "boot_part", "boot_source":
			if v != "boot0" && v != "system0" {
				note(slotConflict)
				return false
			}
		case "androidboot.slot", "androidboot.slot_suffix":
			note(slotConflict)
			return false
		case "ubi.mtd":
			name, offset, hasOffset := strings.Cut(v, ",")
			if hasOffset && !decimal(offset, 32) {
				return rejectSlot(ubiUnsupported)
			}
			if name != "system0" {
				if name == "system1" {
					return rejectSlot(slotConflict)
				}
				return rejectSlot(ubiUnsupported)
			}
			named = true
		case "root":
			switch v {
			case "system0", "/dev/mtd/by-name/system0", "/dev/block/by-name/system0", "ubi0:system0":
				root = "system0"
				named = true
			case "system1", "/dev/mtd/by-name/system1", "/dev/block/by-name/system1", "ubi0:system1":
				note(slotConflict)
				return false
			case "/dev/root":
				root = v
			default:
				if !strings.HasPrefix(v, "/dev/mtdblock") {
					return rejectSlot(rootUnsupported)
				}
				if !indexOK(strings.TrimPrefix(v, "/dev/mtdblock")) {
					note(mtdUnconfirmed)
					return false
				}
				root = v
			}
		}
	}
	if root == "" && named {
		root = "system0"
	}
	switch root {
	case "system0":
		note(rootNamed)
	case "/dev/root":
		note(rootAlias)
	case "":
		note(rootOmitted)
	default:
		note(rootNumeric)
	}
	if !confirm(root) {
		if strings.HasPrefix(root, "/dev/mtdblock") {
			note(mtdUnconfirmed)
		}
		return false
	}
	return true
}

func indexOK(s string) bool { return decimal(s, 16) }
func decimal(s string, bits int) bool {
	n, err := strconv.ParseUint(s, 10, bits)
	return err == nil && strconv.FormatUint(n, 10) == s
}

func readOnly(options string) bool {
	found := false
	for _, opt := range strings.Split(options, ",") {
		switch opt {
		case "ro":
			if found {
				return false
			}
			found = true
		case "rw", "":
			return false
		}
	}
	return found
}

// OpenWrt fstools may mount the overlay first (lowerdir=/) and then
// pivot the old read-only root to /rom. Do not accept a different lower
// layer, a list of layers, or an unrelated writable directory.
func overlayLayout(source, options string) bool {
	dir := map[string]string{}
	for _, option := range strings.Split(options, ",") {
		k, v, ok := strings.Cut(option, "=")
		switch k {
		case "lowerdir", "upperdir", "workdir":
			if !ok || v == "" || dir[k] != "" {
				return false
			}
			dir[k] = v
		}
	}
	if dir["lowerdir"] == "/rom" {
		return true
	}
	prefix, ok := strings.CutPrefix(source, "overlayfs:")
	return ok && (prefix == "/overlay" || prefix == "/tmp/root") && dir["lowerdir"] == "/" &&
		dir["upperdir"] == prefix+"/upper" && dir["workdir"] == prefix+"/work"
}

type mountIdentity struct {
	number, rootID, romID string
}

// One per diagnostic run. The very first identity is pinned until the process
// exits, including the checks immediately before dialing and observation.
type slotGuard struct{ first mountIdentity }

// Link the actual mount to the kernel block major/minor. For overlay,
// /rom must be a unique direct child of the overlay root.
func mountedSystem(raw string) (mountIdentity, bool) {
	if raw == "" {
		note(mountUnavailable)
		return mountIdentity{}, false
	}
	root, rom, romParent := "", "", ""
	overlay := false
	num := ""
	for _, line := range strings.Split(raw, "\n") {
		a, b, ok := strings.Cut(line, " - ")
		left, right := strings.Fields(a), strings.Fields(b)
		if !ok || len(left) < 6 || len(right) != 3 || !decimal(left[0], 32) || !decimal(left[1], 32) || left[0] == "0" {
			return mountIdentity{}, rejectSlot(mountAmbiguous)
		}
		switch left[4] {
		case "/":
			if root != "" {
				return mountIdentity{}, rejectSlot(mountAmbiguous)
			}
			root = left[0]
			if right[0] == "overlay" {
				overlay = true
				if left[3] != "/" || !overlayLayout(right[1], right[2]) {
					return mountIdentity{}, rejectSlot(mountAmbiguous)
				}
				continue
			}
		case "/rom":
			if rom != "" {
				return mountIdentity{}, rejectSlot(mountAmbiguous)
			}
			rom, romParent = left[0], left[1]
		default:
			continue
		}
		if num != "" {
			return mountIdentity{}, rejectSlot(mountAmbiguous)
		}
		if left[3] != "/" || right[0] != "squashfs" || !readOnly(left[5]) || !readOnly(right[2]) {
			return mountIdentity{}, rejectSlot(mountNotImmutable)
		}
		minor, found := strings.CutPrefix(left[2], "31:")
		if !found || !indexOK(minor) || (right[1] != "/dev/root" && right[1] != "/dev/mtdblock"+minor) {
			return mountIdentity{}, rejectSlot(mountDeviceConflict)
		}
		num = minor
	}
	if root == "" || num == "" || overlay != (rom != "") || (overlay && (romParent != root || rom == root)) {
		return mountIdentity{}, rejectSlot(mountAmbiguous)
	}
	if overlay {
		note(overlayConfirmed)
	} else {
		note(directConfirmed)
	}
	return mountIdentity{num, root, rom}, true
}

func (g *slotGuard) confirm(id string, read func(string) string) bool {
	const path = "/proc/self/mountinfo"
	first, ok := mountedSystem(read(path))
	num := first.number
	if !ok {
		return false
	}
	if id != "" && id != "/dev/root" && id != "system0" && id != "/dev/mtdblock"+num {
		return rejectSlot(mountDeviceConflict)
	}
	if !tableConfirms(num, read("/proc/mtd")) {
		return false
	}
	sys := "/sys/class/mtd/mtd" + num + "/"
	name, size, dev := read(sys+"name"), read(sys+"size"), read("/sys/class/block/mtdblock"+num+"/dev")
	switch {
	case name == "" || size == "" || dev == "":
		return rejectSlot(sysUnavailable)
	case name != "system0":
		return rejectSlot(sysWrongSystem)
	case size != "41943040":
		return rejectSlot(partitionWrongSize)
	case dev != "31:"+num:
		return rejectSlot(sysWrongDevice)
	}
	after, ok := mountedSystem(read(path))
	if !ok || after != first || (g.first.number != "" && g.first != first) {
		return rejectSlot(slotChanged)
	}
	g.first = first
	return true
}

// A second record or an incomplete line invalidates the whole table. Other
// partitions can have spaces in the name (including an MTD test device).
func tableConfirms(num, raw string) bool {
	if raw == "" {
		return rejectSlot(tableUnavailable)
	}
	selected := ""
	used := map[string]bool{}
	for i, line := range strings.Split(raw, "\n") {
		if i == 0 && strings.Join(strings.Fields(line), " ") == "dev: size erasesize name" {
			continue
		}
		prefix, name, ok := strings.Cut(line, "\"")
		fields := strings.Fields(prefix)
		if !ok || len(fields) != 3 || !strings.HasSuffix(name, "\"") || strings.Count(name, "\"") != 1 {
			return rejectSlot(tableAmbiguous)
		}
		id, colon := strings.CutSuffix(fields[0], ":")
		id, mtd := strings.CutPrefix(id, "mtd")
		size, sErr := strconv.ParseUint(fields[1], 16, 64)
		erase, eErr := strconv.ParseUint(fields[2], 16, 64)
		if !colon || !mtd || !indexOK(id) || used[id] || sErr != nil || eErr != nil || erase == 0 {
			return rejectSlot(tableAmbiguous)
		}
		used[id] = true
		if name != `system0"` {
			continue
		}
		if size != 41943040 {
			return rejectSlot(partitionWrongSize)
		}
		if selected != "" {
			return rejectSlot(tableAmbiguous)
		}
		selected = id
	}
	if selected != num {
		return rejectSlot(tableWrongSystem)
	}
	return true
}
