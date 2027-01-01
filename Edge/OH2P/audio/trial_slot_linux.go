//go:build linux && oh2p_trial

package audio

import (
	"io"
	"os"
	"strconv"
	"strings"
	"syscall"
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

// Both lookups refer to the same, still-open directory. Refuse symlinks.
// The kernel publishes a 32-bit encoded dev_t to user space on this target.
func inspectDirectory(point string, query bool) (openedMount, checkpoint) {
	if point != "/" && point != "/rom" {
		return openedMount{}, directoryUnavailable
	}
	fd, err := syscall.Open(point, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_CLOEXEC|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return openedMount{}, directoryUnavailable
	}
	defer syscall.Close(fd)
	var st syscall.Stat_t
	var fs syscall.Statfs_t
	if syscall.Fstat(fd, &st) != nil || syscall.Fstatfs(fd, &fs) != nil {
		return openedMount{}, descriptorUnavailable
	}
	id := fdMountID(readSlotField("/proc/self/fdinfo/" + strconv.Itoa(fd)))
	if id == "" || uint64(st.Dev) > 0xffffffff {
		return openedMount{}, descriptorUnavailable
	}
	dev := uint64(st.Dev)
	major := dev >> 8 & 0xfff
	minor := dev&0xff | (dev>>12)&0xfff00
	const statReadOnly = 1
	var access checkpoint
	if query && point == "/" && uint32(fs.Type) == squashMagic {
		// A permission inquiry on the same open directory; no writable file
		// handle, test file, filesystem mutation or path supplied by the host.
		const writePermission = 2
		switch syscall.Faccessat(fd, ".", writePermission, 0) {
		case syscall.EROFS:
			access = accessReadOnly
		case nil:
			access = accessWritable
		default:
			access = accessUnconfirmed
		}
	}
	return openedMount{
		id:       id,
		device:   strconv.FormatUint(major, 10) + ":" + strconv.FormatUint(minor, 10),
		fs:       uint32(fs.Type),
		readOnly: fs.Flags&statReadOnly != 0, access: access,
	}, 0
}
