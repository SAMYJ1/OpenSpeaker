//go:build !darwin

package main

// Keep image inspection out of the Linux device utility.
func checkImage(_ []string) bool { return false }
