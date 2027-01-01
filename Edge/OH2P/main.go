// Standalone, opt-in OH2P diagnostic. No PCM device, raw key stream,
// network endpoint, background process, boot changes or writable controls.
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/exec"
	"regexp"
	"runtime"
	"strings"
	"time"
)

const graphPath = "/usr/share/mipns/vpm/json_segment/flexkws.json5"

// Build-independent strings alone do not establish the active slot. Only
// accept this observed build and audio profile. Never infer permission to
// record, even after a match. Hash only firmware files, never user settings.
var profile = []struct{ path, digest string }{
	{"/etc/asound.conf", "7b0d65eaf423f95176696632746bfe2ab9d88e811002222ff14a128fc763f82c"},
	{graphPath, "de690a59dbe1e3d3638d57a65e668446f38349b42e89ed040d65c4df247ed9aa"},
	{"/etc/init.d/pns", "e44f98915f7166ee0fc117bcb56a87767b9ddaddd60667cfb17fa90337cab17d"},
	{"/bin/wakeup.sh", "726a324415f035bab98afb03aab895c8375ed4af708e1e9bf06ca1a642582eac"},
	{"/bin/ubus", "c76182e5371f08dd85adc84b6443b76ab481528d6f5cb21b4b27b06f906c7cfe"},
	{"/usr/bin/amixer", "b45b777d5b6a79d2bc3f2824d805da70fb088ad795921764db47d7de86034125"},
	{"/usr/bin/mico-helper", "6aaa92b2c20eb07dd892c5d5a4017012c225258ca7f64f8efe94ae2120e05e84"},
	{"/usr/lib/libmico-common.so", "cff82ab1d290aa33811c06cbc18dcbeaf37b87ed4998757cd3c90c388b6c4b03"},
	{"/usr/bin/mipns-xiaomi", "9213a9871d49bc3abc6cb0ff05d3ba9738e5951a570ead283c19ccbd2bfc724b"},
	{"/usr/bin/pns_ubus_helper", "f392ba5579c3c83d7b79e2b1565deaa0b7dcd72025c1c1dc3e05d0f5ff43ed3d"},
	{"/usr/bin/mediaplayer", "7e4661b99cd1d2a71817afa7fe0b4235c9727d9c3cd589c78c84fdbdf9f133ff"},
	{"/usr/sbin/ledd", "75397eacecd52ab074c1be6614ced039e97d4596e381e2e64289db5f784a2b56"},
	{"/bin/touchpad", "f5fab99dff0f5ee573ee39b5a186adfc35e758f2e459604d813826ed9ed7663a"},
}

type query int

const (
	microphone query = iota
	lightsStatus
	media
	softvol
	playerContext
)

func argv(q query) []string {
	switch q {
	case microphone:
		return []string{"/bin/ubus", "-t", "1", "-S", "call", "microphone", "status", "{}"}
	case lightsStatus:
		return []string{"/bin/ubus", "-t", "1", "-S", "call", "led", "status", "{}"}
	case media:
		return []string{"/bin/ubus", "-t", "1", "-S", "call", "mediaplayer", "get_media_volume", "{}"}
	case playerContext:
		return []string{"/bin/ubus", "-t", "1", "-S", "call", "mediaplayer", "player_get_context", "{}"}
	case softvol:
		return []string{"/usr/bin/amixer", "-c", "0", "cget", "name=mysoftvol"}
	default:
		return nil
	}
}

func runQuery(q query) []byte {
	args := argv(q)
	if len(args) == 0 {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 1500*time.Millisecond)
	defer cancel()
	c := exec.CommandContext(ctx, args[0], args[1:]...)
	c.Env = []string{"PATH=/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL=C", "HOME=/var/empty"}
	c.Dir = "/"
	r, err := c.StdoutPipe()
	if err != nil || c.Start() != nil {
		return nil
	}
	data, err := io.ReadAll(io.LimitReader(r, maxReply+1))
	if err != nil || len(data) > maxReply {
		cancel()
		_ = r.Close()
		_ = c.Wait()
		return nil
	}
	if c.Wait() != nil || ctx.Err() != nil {
		return nil
	}
	return data
}
func readMarkers() markers {
	var get = func(parent, name string) presence {
		folder, err := os.Stat(parent)
		if err != nil || !folder.IsDir() {
			return unknown
		}
		st, e := os.Lstat(parent + "/" + name)
		if os.IsNotExist(e) {
			return missing
		}
		if e != nil || !st.Mode().IsRegular() {
			return unknown
		}
		return present
	}
	return markers{get("/tmp/mipns", "mute"), get("/tmp/mipns", "player_wakeup"), get("/tmp/mipns", "close_voice_wakeup"), get("/data/mipns", "disable_voice_support")}
}

func readStatic(name string, limit int64) []byte {
	st, e := os.Lstat(name)
	if e != nil || !st.Mode().IsRegular() || st.Size() <= 0 || st.Size() > limit {
		return nil
	}
	f, err := os.Open(name)
	if err != nil {
		return nil
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(data)) != st.Size() {
		return nil
	}
	return data
}

func versionOK(data []byte) bool {
	if len(data) == 0 || len(data) > 16384 || bytes.IndexByte(data, 0) >= 0 {
		return false
	}
	keys := map[string]string{"HARDWARE": "OH2P", "ROM": "1.62.2", "CHANNEL": "release"}
	for _, line := range strings.Split(string(data), "\n") {
		fields := strings.Fields(strings.TrimSpace(line))
		if len(fields) < 2 || fields[0] != "option" {
			continue
		}
		key := fields[1]
		switch key {
		case "ROM", "HARDWARE", "CHANNEL":
			wanted, ok := keys[key]
			if !ok || len(fields) != 3 || fields[2] != "'"+wanted+"'" {
				return false
			}
			delete(keys, key)
		}
	}
	return len(keys) == 0
}

func staticMatch(read func(string, int64) []byte) bool {
	if !versionOK(read("/usr/share/mico/version", 16384)) {
		return false
	}
	build := read("/etc/openwrt_release", 16384)
	if !regexp.MustCompile(`(?m)^DISTRIB_TARGET='meson/oh2p_32'\s*$`).Match(build) {
		return false
	}
	for _, f := range profile {
		data := read(f.path, 1048576)
		if len(data) == 0 || fmt.Sprintf("%x", sha256.Sum256(data)) != f.digest {
			return false
		}
	}
	return true
}

func readOnce(matches func() bool, files func() markers, ask func(query) []byte, withContext bool) (snapshot, bool) {
	if !matches() {
		return snapshot{}, false
	}
	start := time.Now()
	x := readings{first: files()}
	x.mic = ask(microphone)
	x.led = ask(lightsStatus)
	x.volume = ask(media)
	x.mix = ask(softvol)
	// Optional: a stock firmware may internally log the full context.
	if withContext {
		x.context = ask(playerContext)
	}
	x.last = files()
	s := decode(x)
	s.Elapsed = time.Since(start).Milliseconds()
	return s, true
}

func main() {
	if len(os.Args) > 1 && os.Args[1] == "--check-system0" {
		if !checkImage(os.Args[1:]) {
			fmt.Fprintln(os.Stderr, "No match. On macOS supply a previously verified 40 MiB system0 file, its full SHA-256, and unsquashfs in PATH.")
			os.Exit(3)
		}
		return
	}
	if len(os.Args) != 2 || (os.Args[1] != "--local-snapshot" && os.Args[1] != "--local-snapshot-with-context") {
		fmt.Fprintln(os.Stderr, "No query made. OH2P 1.62.2 only. See README for opt-in snapshot modes.")
		os.Exit(2)
	}
	if runtime.GOOS != "linux" || runtime.GOARCH != "arm" {
		fmt.Fprintln(os.Stderr, "Requires an authorized OH2P Linux ARM runtime. No query made.")
		os.Exit(2)
	}
	s, ok := readOnce(func() bool { return staticMatch(readStatic) }, readMarkers, runQuery, os.Args[1] == "--local-snapshot-with-context")
	if !ok {
		fmt.Fprintln(os.Stderr, "Profile unavailable or not the expected OH2P 1.62.2 build. No service queried.")
		os.Exit(3)
	}
	if err := json.NewEncoder(os.Stdout).Encode(s); err != nil {
		os.Exit(4)
	}
}
