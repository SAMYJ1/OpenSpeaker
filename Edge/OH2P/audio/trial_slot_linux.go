//go:build linux && oh2p_trial

package audio

import (
	"io"
	"os"
	"strconv"
	"strings"
)

// No partition number is assumed. Numeric roots are accepted only when
// the running kernel identifies the same read-only system0 in three views.
func liveMTD(id string) bool {
	return numericMTD(id, func(name string) string {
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
	})
}

func numericMTD(id string, read func(string) string) bool {
	num, ok := strings.CutPrefix(id, "/dev/mtdblock")
	if !ok {
		return false
	}
	n, err := strconv.ParseUint(num, 10, 16)
	if err != nil || strconv.FormatUint(n, 10) != num {
		return false
	}
	sys := "/sys/class/mtd/mtd" + num + "/"
	if read(sys+"name") != "system0" || read(sys+"size") != "41943040" {
		return false
	}
	names := 0
	for _, line := range strings.Split(read("/proc/mtd"), "\n") {
		fields := strings.Fields(line)
		if len(fields) == 0 {
			continue
		}
		if fields[0] == "mtd"+num+":" || fields[len(fields)-1] == `"system0"` {
			if len(fields) != 4 || fields[0] != "mtd"+num+":" || fields[3] != `"system0"` {
				return false
			}
			size, e := strconv.ParseUint(fields[1], 16, 64)
			if e != nil || size != 41943040 {
				return false
			}
			names++
		}
	}
	if names != 1 {
		return false
	}
	dev := read("/sys/class/block/mtdblock" + num + "/dev")
	major, minor, ok := strings.Cut(dev, ":")
	if !ok || major != "31" || minor != num {
		return false
	}
	matches := 0
	for _, line := range strings.Split(read("/proc/self/mountinfo"), "\n") {
		pre, post, ok := strings.Cut(line, " - ")
		left, right := strings.Fields(pre), strings.Fields(post)
		if !ok || len(left) < 6 || len(right) < 3 {
			return false
		}
		if left[4] != "/" && left[4] != "/rom" {
			continue
		}
		if left[4] == "/" && right[0] == "overlay" {
			continue
		}
		if left[2] != dev || left[3] != "/" || right[0] != "squashfs" || (right[1] != id && right[1] != "/dev/root") ||
			!strings.Contains(","+left[5]+",", ",ro,") {
			return false
		}
		matches++
	}
	return matches == 1
}
