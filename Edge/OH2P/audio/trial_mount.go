//go:build oh2p_trial

package audio

import "strings"

// Only categories enter the USB timeline. Neither mount sources nor options
// can become messages. Check all four conditions even on an early failure.
// Return the attachment mode for further proof, not a verdict. A read-only
// superblock is mandatory for both modes.
func layerMode(point, root, kind, mountOpts, superOpts string) checkpoint {
	if point == "/rom" {
		note(inspectROM)
	} else {
		note(inspectRoot)
	}
	if root == "/" {
		note(volumeRoot)
	} else {
		note(mountedSubtree)
	}
	switch kind {
	case "squashfs":
		note(squashFSSeen)
	case "rootfs":
		note(rootfsSeen)
	case "tmpfs", "ramfs":
		note(memoryFSSeen)
	case "ubifs":
		note(ubiFSSeen)
	case "ext2", "ext3", "ext4":
		note(extFSSeen)
	case "overlay", "overlayfs":
		note(otherOverlaySeen)
	default:
		note(otherFSSeen)
	}
	mount := accessMode(mountOpts, mountReadOnly, mountWritable, mountFlagsInvalid)
	super := accessMode(superOpts, superReadOnly, superWritable, superFlagsInvalid)
	note(mount)
	note(super)
	if root != "/" || kind != "squashfs" || super != superReadOnly || mount == mountFlagsInvalid {
		return 0
	}
	return mount
}

func accessMode(options string, ro, rw, unknown checkpoint) checkpoint {
	var mode checkpoint
	for _, opt := range strings.Split(options, ",") {
		switch opt {
		case "":
			return unknown
		case "ro", "rw":
			if mode != 0 {
				return unknown
			}
			if opt == "ro" {
				mode = ro
			} else {
				mode = rw
			}
		}
	}
	if mode == 0 {
		return unknown
	}
	return mode
}

// Only these fixed mount points can be opened. mountinfo supplies facts to
// compare, never a path to open. Both endpoints are independently inspected
// for an overlay with /rom as its immutable parent filesystem.
type openedMount struct {
	id, device string
	fs         uint32
	readOnly   bool
	access     checkpoint
}

const (
	squashMagic  uint32 = 0x73717368
	overlayMagic uint32 = 0x794c7630
)

type mountIdentity struct {
	number, rootID, romID, bootID, rootDevice, source string
	attachment                                        checkpoint
	directoryRO                                       bool
}
type slotGuard struct {
	first   mountIdentity
	inspect func(string, bool) (openedMount, checkpoint)
}

type mountRow struct {
	id, parent, dev, root, point, flags, kind, source, super string
}

func systemRows(raw string) (root, rom mountRow, bootID string, ok bool) {
	if raw == "" {
		note(mountUnavailable)
		return
	}
	ids := map[string]bool{}
	var roots []mountRow
	for _, line := range strings.Split(raw, "\n") {
		a, b, sep := strings.Cut(line, " - ")
		l, r := strings.Fields(a), strings.Fields(b)
		if !sep || len(l) < 6 || len(r) != 3 || !decimal(l[0], 32) || !decimal(l[1], 32) || l[0] == "0" || ids[l[0]] {
			note(mountAmbiguous)
			return
		}
		ids[l[0]] = true
		if l[4] != "/" && l[4] != "/rom" {
			continue
		}
		row := mountRow{l[0], l[1], l[2], l[3], l[4], l[5], r[0], r[1], r[2]}
		if row.point == "/rom" {
			if rom.id != "" {
				note(mountAmbiguous)
				return
			}
			rom = row
		} else {
			roots = append(roots, row)
		}
	}
	switch len(roots) {
	case 0:
		note(mountAmbiguous)
		return
	case 1:
		root = roots[0]
	case 2:
		// Recognize only a non-MTD kernel bootstrap parent directly covered
		// by the visible root. Never discard a second persistent filesystem.
		parent, top := roots[0], roots[1]
		if parent.parent == top.id {
			parent, top = top, parent
		}
		minor, mem := strings.CutPrefix(parent.dev, "0:")
		if parent.kind != "rootfs" || parent.source != "rootfs" || parent.root != "/" || !mem || !decimal(minor, 20) ||
			(parent.parent != parent.id && ids[parent.parent]) || top.parent != parent.id {
			note(stackAmbiguous)
			note(mountAmbiguous)
			return
		}
		note(bootstrapLayer)
		bootID = parent.id
		root = top
	default:
		note(stackAmbiguous)
		note(mountAmbiguous)
		return
	}
	return root, rom, bootID, true
}

// A mount table entry is insufficient unless a read-only directory handle
// resolves to the same mount ID, device and expected kernel filesystem.
func (g *slotGuard) corroborate(row mountRow, kind uint32, query bool) (openedMount, bool) {
	if g.inspect == nil {
		return openedMount{}, rejectSlot(descriptorUnavailable)
	}
	d, err := g.inspect(row.point, query)
	if err != 0 {
		return openedMount{}, rejectSlot(err)
	}
	if d.id == "" || d.id != row.id {
		return openedMount{}, rejectSlot(descriptorMountMismatch)
	}
	if d.fs != kind {
		return openedMount{}, rejectSlot(descriptorFSMismatch)
	}
	if d.device == "" || d.device != row.dev {
		return openedMount{}, rejectSlot(descriptorDeviceMismatch)
	}
	return d, true
}

func (g *slotGuard) mountedSystem(raw string, read func(string) string) (mountIdentity, bool) {
	note(mountAudit)
	root, rom, bootID, ok := systemRows(raw)
	if !ok {
		return mountIdentity{}, false
	}
	base := root
	overlay := root.kind == "overlay"
	if overlay {
		note(overlayRootSeen)
		if root.root != "/" || !overlayLayout(root.source, root.super) {
			note(layerUnsupported)
			return mountIdentity{}, rejectSlot(mountAmbiguous)
		}
		if rom.id == "" || rom.parent != root.id {
			return mountIdentity{}, rejectSlot(mountAmbiguous)
		}
		base = rom
	}
	mode := layerMode(base.point, base.root, base.kind, base.flags, base.super)
	if mode == 0 {
		return mountIdentity{}, rejectSlot(mountNotImmutable)
	}
	if !overlay && rom.id != "" {
		return mountIdentity{}, rejectSlot(mountAmbiguous)
	}
	mixed := mode == mountWritable
	if mixed {
		note(checkingEffective)
		// Limit the additional proof to the observed, unstacked direct root.
		if overlay || bootID != "" || base.point != "/" {
			note(mixedUnsupported)
			return mountIdentity{}, rejectSlot(mountNotImmutable)
		}
	}
	minor, found := strings.CutPrefix(base.dev, "31:")
	if !found || !indexOK(minor) {
		note(mountMajorUnsupported)
		return mountIdentity{}, rejectSlot(mountDeviceConflict)
	}
	if base.source != "/dev/root" && base.source != "/dev/mtdblock"+minor {
		note(mountSourceUnexpected)
		return mountIdentity{}, rejectSlot(mountDeviceConflict)
	}
	note(mountNumberReady)
	if overlay {
		if _, ok := g.corroborate(root, overlayMagic, false); !ok {
			return mountIdentity{}, false
		}
	}
	d, ok := g.corroborate(base, squashMagic, mixed)
	if !ok {
		return mountIdentity{}, false
	}
	if d.readOnly {
		note(descriptorROFlag)
	} else {
		note(descriptorNoROFlag)
	}
	if mixed {
		if !effectiveRootOnly(base, d, read("/proc/self/mounts")) {
			if !d.readOnly {
				note(descriptorNotReadOnly)
			}
			return mountIdentity{}, rejectSlot(mountNotImmutable)
		}
	} else if mode != mountReadOnly || !d.readOnly {
		return mountIdentity{}, rejectSlot(descriptorNotReadOnly)
	}
	note(descriptorConfirmed)
	if overlay {
		note(overlayConfirmed)
	} else {
		note(directConfirmed)
	}
	return mountIdentity{number: minor, rootID: root.id, romID: rom.id, bootID: bootID, rootDevice: root.dev, source: base.source, attachment: mode, directoryRO: d.readOnly}, true
}

// /proc/self/fdinfo is consumed in-process. Only a comparison result is
// exported, never the ID, the point, filesystem name or raw options.
func fdMountID(text string) string {
	id := ""
	for _, line := range strings.Split(text, "\n") {
		v, ok := strings.CutPrefix(line, "mnt_id:")
		if !ok {
			continue
		}
		v = strings.TrimSpace(v)
		if id != "" || !decimal(v, 32) || v == "0" {
			return ""
		}
		id = v
	}
	return id
}
