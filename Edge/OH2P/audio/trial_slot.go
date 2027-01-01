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
	// The temporary RAM pivot uses the upper directory as its source label.
	if source == "overlayfs:/tmp/root/root" && dir["lowerdir"] == "/" &&
		dir["upperdir"] == "/tmp/root/root" && dir["workdir"] == "/tmp/root/work" {
		note(tempPivot)
		return true
	}
	prefix, ok := strings.CutPrefix(source, "overlayfs:")
	return ok && (prefix == "/overlay" || prefix == "/tmp/root") && dir["lowerdir"] == "/" &&
		dir["upperdir"] == prefix+"/upper" && dir["workdir"] == prefix+"/work"
}

func (g *slotGuard) confirm(id string, read func(string) string) bool {
	const path = "/proc/self/mountinfo"
	first, ok := g.mountedSystem(read(path), read)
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
	note(tableOK)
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
	note(sysOK)
	after, ok := g.mountedSystem(read(path), read)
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
