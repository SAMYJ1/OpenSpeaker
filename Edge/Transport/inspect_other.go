//go:build !linux

package main

import "errors"

func inspect() error { return errors.New("device inspection is for the Linux audio terminal") }
