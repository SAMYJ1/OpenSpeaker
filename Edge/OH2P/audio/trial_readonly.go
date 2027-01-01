//go:build oh2p_trial

package audio

import "strings"

// On Linux 4.9, mountinfo exposes the attachment and superblock flags
// separately. The per-directory ST_RDONLY bit may reflect only the former.
// Neither a missing flag nor a generic denial of permissions establishes
// that a filesystem is immutable.
func effectiveRootOnly(row mountRow, fd openedMount, mounts string) bool {
	if row.point != "/" || row.root != "/" || row.kind != "squashfs" || fd.fs != squashMagic ||
		accessMode(row.flags, mountReadOnly, mountWritable, mountFlagsInvalid) != mountWritable ||
		accessMode(row.super, superReadOnly, superWritable, superFlagsInvalid) != superReadOnly {
		return rejectSlot(mixedUnsupported)
	}
	summary := readOnlySummary(row.source, mounts)
	note(summary)
	result := fd.access
	if result != accessReadOnly && result != accessWritable {
		result = accessUnconfirmed
	}
	note(result)
	if summary != summaryReadOnly || result != accessReadOnly {
		return false
	}
	note(effectiveConfirmed)
	return true
}

// Match a single record, not a substring or an unrelated read-only volume.
// The source already passed the MTD device and mount identity checks.
func readOnlySummary(source, raw string) checkpoint {
	if raw == "" || len(raw) > 65536 {
		return summaryUnavailable
	}
	if strings.IndexByte(raw, 0) >= 0 {
		return summaryAmbiguous
	}
	found := false
	for _, line := range strings.Split(raw, "\n") {
		fields := strings.Fields(line)
		if len(fields) != 6 || fields[4] != "0" || fields[5] != "0" {
			return summaryAmbiguous
		}
		if fields[1] == "/rom" {
			return summaryAmbiguous
		}
		if fields[1] != "/" {
			continue
		}
		if found {
			return summaryAmbiguous
		}
		found = true
		if fields[0] != source || fields[2] != "squashfs" {
			return summaryWrongSource
		}
		if accessMode(fields[3], mountReadOnly, mountWritable, mountFlagsInvalid) != mountReadOnly {
			return summaryNotReadOnly
		}
	}
	if !found {
		return summaryUnavailable
	}
	return summaryReadOnly
}
