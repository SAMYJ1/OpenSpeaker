package main

import (
	"encoding/binary"
	"errors"
	"io"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
)

// Only the host-specific adapter may supply these flags. Missing evidence
// never implies that the physical microphone is unmuted.
const (
	statusFresh = 1 << iota
	unmuted
	stockIdle
	experimentalSlot
	permitted = statusFresh | unmuted | stockIdle | experimentalSlot
)
const (
	wake   = 2
	end    = 4
	native = 8
)

type capture struct {
	state byte
	pcm   []byte
}
type microphone struct {
	multi   bool
	channel int
	tail    [14]float64
}

var fir = [...]float64{.0017, -.0042, -.0144, -.0154, .0287, .1286, .2332, .2836, .2332, .1286, .0287, -.0154, -.0144, -.0042, .0017}

func (m *microphone) read(r io.Reader) (capture, error) {
	n := frameBytes
	if m.multi {
		n = 960 * 4 * 4
	}
	block := make([]byte, n+1)
	if _, err := io.ReadFull(r, block); err != nil {
		return capture{}, err
	}
	if block[0] != permitted {
		m.tail = [14]float64{}
		return capture{state: block[0]}, nil
	}
	if !m.multi {
		return capture{permitted, block[1:]}, nil
	}
	if m.channel < 0 || m.channel > 2 {
		return capture{}, errors.New("channel 4 is reserved for playback reference")
	}
	var buf [974]float64
	copy(buf[:], m.tail[:])
	for i := 0; i < 960; i++ {
		v := int32(binary.LittleEndian.Uint32(block[1+i*16+m.channel*4:]))
		buf[i+14] = float64(v) / 65536.
	}
	copy(m.tail[:], buf[960:])
	pcm := make([]byte, frameBytes)
	for i := 0; i < 320; i++ {
		var sum float64
		for j, k := range fir {
			sum += buf[i*3+j] * k
		}
		v := math.Max(-32768, math.Min(32767, math.Round(sum)))
		binary.LittleEndian.PutUint16(pcm[i*2:], uint16(int16(v)))
	}
	return capture{permitted, pcm}, nil
}

type spotter struct {
	proc    *exec.Cmd
	w       io.WriteCloser
	r       io.ReadCloser
	compact bool
}

func spotterArgs(path string) ([]string, error) {
	// The compact worker is self-contained. Never retry a broken compact
	// bundle with a different model or the legacy dynamic loader.
	compact := filepath.Join(path, "bin", "spot-lite")
	if info, err := os.Lstat(compact); err == nil {
		if !info.Mode().IsRegular() || info.Mode().Perm()&0111 == 0 {
			return nil, errors.New("invalid compact keyword worker")
		}
		return []string{compact, filepath.Join(path, "kws", "profile.bin")}, nil
	} else if !os.IsNotExist(err) {
		return nil, err
	}
	args := []string{filepath.Join(path, "bin", "spot"), filepath.Join(path, "kws"), filepath.Join(path, "kws", "keywords.txt")}
	if runtime.GOOS == "linux" && runtime.GOARCH == "arm" {
		lib := filepath.Join(path, "lib")
		args = append([]string{filepath.Join(lib, "ld-linux-armhf.so.3"), "--library-path", lib}, args...)
	}
	return args, nil
}
func openSpotter(bundle string) (*spotter, error) {
	path, err := filepath.Abs(bundle)
	if err != nil {
		return nil, err
	}
	args, err := spotterArgs(path)
	if err != nil {
		return nil, err
	}
	cmd := exec.Command(args[0], args[1:]...)
	cmd.Dir = path
	cmd.Stderr = os.Stderr
	cmd.Env = []string{"PATH=/usr/bin:/bin", "LANG=C"}
	w, e := cmd.StdinPipe()
	if e != nil {
		return nil, e
	}
	r, e := cmd.StdoutPipe()
	if e != nil {
		w.Close()
		return nil, e
	}
	if e = cmd.Start(); e != nil {
		w.Close()
		r.Close()
		return nil, e
	}
	s := &spotter{proc: cmd, w: w, r: r, compact: filepath.Base(args[0]) == "spot-lite"}
	var result [1]byte
	if _, e = io.ReadFull(r, result[:]); e != nil || result[0] != 0x41 {
		s.close()
		return nil, errors.New("wake model did not initialize")
	}
	return s, nil
}
func (s *spotter) next(pcm []byte) (byte, error) {
	var block [frameBytes + 1]byte
	n := 1
	if pcm != nil {
		if len(pcm) != frameBytes {
			return 0, errors.New("invalid input")
		}
		block[0] = 1
		copy(block[1:], pcm)
		n += frameBytes
	}
	if _, e := s.w.Write(block[:n]); e != nil {
		return 0, e
	}
	var response [1]byte
	_, e := io.ReadFull(s.r, response[:])
	return response[0], e
}
func (s *spotter) close() {
	s.w.Close()
	s.r.Close()
	s.proc.Wait()
}
