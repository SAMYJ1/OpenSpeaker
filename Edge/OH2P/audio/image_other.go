//go:build !darwin

package audio

// Keep image inspection out of the Linux device utility.
func checkImage(_ []string) bool { return false }
