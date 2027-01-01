//go:build oh2p_trial

package audio

// Retain the shared allowlist and digest checks. Report a closed category
// based on the last item they requested, without exporting its path or data.
func checkTrialFiles(read func(string, int64) []byte) bool {
	var reason checkpoint
	ok := staticMatch(func(name string, limit int64) []byte {
		data := read(name, limit)
		switch {
		case name == "/usr/share/mico/version":
			reason = releaseMismatch
		case name == "/etc/openwrt_release":
			reason = targetMismatch
		case len(data) == 0:
			reason = profileReadFailed
		default:
			reason = profileHashMismatch
		}
		return data
	})
	if !ok {
		note(reason)
	}
	return ok
}
