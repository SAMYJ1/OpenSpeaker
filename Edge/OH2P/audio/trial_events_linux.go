//go:build linux && oh2p_trial

package audio

import (
	"os"
	"syscall"
)

const memoryLog = "/tmp/openspeaker-boot"

// Only append to the short-lived, root-only RAM file created by the USB
// helper. A missing helper must not prevent a Wi-Fi trial.
func writeCheckpoint(c checkpoint) {
	st, err := os.Lstat(memoryLog)
	if err != nil || !st.IsDir() || st.Mode().Perm()&0077 != 0 {
		return
	}
	dir, ok := st.Sys().(*syscall.Stat_t)
	if !ok || dir.Uid != 0 {
		return
	}
	var fs syscall.Statfs_t
	if syscall.Statfs(memoryLog, &fs) != nil || (uint32(fs.Type) != 0x01021994 && uint32(fs.Type) != 0x858458f6) {
		return
	}
	var t syscall.Sysinfo_t
	if syscall.Sysinfo(&t) != nil || t.Uptime < 0 || t.Uptime > 65535 {
		return
	}
	f, err := os.OpenFile(memoryLog+"/events", os.O_APPEND|os.O_WRONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return
	}
	defer f.Close()
	info, e := f.Stat()
	if e != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() >= 192 || info.Size()%3 != 0 {
		return
	}
	file, ok := info.Sys().(*syscall.Stat_t)
	if !ok || file.Uid != 0 || file.Nlink != 1 {
		return
	}
	_, _ = f.Write([]byte{byte(t.Uptime), byte(t.Uptime >> 8), byte(c)})
}
