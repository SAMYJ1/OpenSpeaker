//go:build linux

package duplex

import (
	"context"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"os/exec"
	"syscall"
	"time"
	"unsafe"
)

const home = "/opt/openspeaker"

var errChild = errors.New("audio helper unavailable")

// One fresh pair of children per arm. Only the PCM process owns the ALSA
// handles. A stalled model cannot block the fast lease timer or the marker watch.
type Process struct {
	ctx               context.Context
	cancel            context.CancelFunc
	fd                int
	pulse             [17]byte
	gain              int
	control, detector *exec.Cmd
	work              chan []byte
	Events            chan byte
	done, modelReady  chan struct{}
	started           time.Time
	closed            bool
}

func mono() uint64 {
	var ts syscall.Timespec
	_, _, e := syscall.Syscall(syscall.SYS_CLOCK_GETTIME, 1, uintptr(unsafe.Pointer(&ts)), 0)
	if e != 0 || ts.Sec < 0 || ts.Nsec < 0 {
		return 0
	}
	return uint64(ts.Sec)*1000000000 + uint64(ts.Nsec)
}
func child(ctx context.Context, name, arg string) *exec.Cmd {
	c := exec.CommandContext(ctx, home+"/bin/"+name, arg)
	c.Dir = home
	c.Env = []string{"PATH=/usr/bin:/bin", "LANG=C", "HOME=/var/empty", "ALSA_CONFIG_PATH=" + home + "/route.conf"}
	c.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGKILL}
	return c
}
func Launch(parent context.Context, epoch uint32, mode Mode, mic byte, level uint16, gain int) (*Process, error) {
	return launch(parent, epoch, mode, mic, level, gain, nil)
}
func launch(parent context.Context, epoch uint32, mode Mode, mic byte, level uint16, gain int, names []byte) (*Process, error) {
	if len(names) != 0 && (mode == Probe || !validAlias(names)) {
		return nil, ErrProtocol
	}
	if epoch == 0 || mode < Probe || mode > Listen || mic >= 3 || level > 32768 || gain < 1 || gain > 16 {
		return nil, ErrProtocol
	}
	pair, e := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_SEQPACKET|syscall.SOCK_CLOEXEC, 0)
	if e != nil {
		return nil, errChild
	}
	other := os.NewFile(uintptr(pair[1]), "pcm")
	defer other.Close()
	ctx, cancel := context.WithCancel(parent)
	p := &Process{ctx: ctx, cancel: cancel, fd: pair[0], gain: gain, Events: make(chan byte, 2)}
	p.pulse[0] = 'L'
	binary.LittleEndian.PutUint32(p.pulse[9:], epoch)
	binary.LittleEndian.PutUint16(p.pulse[13:], level)
	p.pulse[15] = byte(mode)
	p.pulse[16] = mic
	if mode != Probe {
		if err := p.spot(names); err != nil {
			p.Close()
			return nil, err
		}
	}
	p.control = child(ctx, "pcm", "--supervised")
	p.control.ExtraFiles = []*os.File{other}
	if p.control.Start() != nil || p.Renew() != nil {
		p.Close()
		return nil, errChild
	}
	return p, nil
}
func (p *Process) spot(names []byte) error {
	model := home + "/kws/profile.bin"
	if len(names) != 0 {
		model = "--aliases"
	}
	cmd := child(p.ctx, "spot-lite", model)
	p.detector = cmd
	w, e := cmd.StdinPipe()
	if e != nil {
		return e
	}
	r, e := cmd.StdoutPipe()
	if e != nil {
		w.Close()
		return e
	}
	if cmd.Start() != nil {
		w.Close()
		r.Close()
		return errChild
	}
	p.work = make(chan []byte, 14)
	p.done = make(chan struct{})
	p.modelReady = make(chan struct{})
	p.started = time.Now()
	go func() {
		defer close(p.done)
		defer w.Close()
		defer r.Close()
		defer close(p.Events)
		if len(names) != 0 {
			if n, e := w.Write(names); e != nil || n != AliasSize {
				return
			}
		}
		var reply [1]byte
		if _, err := io.ReadFull(r, reply[:]); err != nil || reply[0] != 65 {
			return
		}
		close(p.modelReady)
		for {
			select {
			case <-p.ctx.Done():
				return
			case frame := <-p.work:
				n, e := w.Write(frame)
				clear(frame)
				if e != nil || n != PCM16+1 {
					return
				}
				if _, e := io.ReadFull(r, reply[:]); e != nil || reply[0]&^14 != 0 {
					return
				}
				if reply[0] != 0 {
					select {
					case p.Events <- reply[0]:
					case <-p.ctx.Done():
						return
					}
				}
			}
		}
	}()
	return nil
}
func (p *Process) Infer(pcm []byte) error {
	// Drop warm-up frames instead of queuing old utterances.
	if p.closed || p.work == nil {
		return errChild
	}
	select {
	case <-p.modelReady:
	default:
		if time.Since(p.started) > 3*time.Second {
			return errChild
		}
		return nil
	}
	b := KeywordInput(pcm, p.gain)
	if p.closed || p.work == nil || b == nil {
		return ErrProtocol
	}
	select {
	case p.work <- b:
		return nil
	default:
		clear(b)
		return errChild
	}
}
func (p *Process) send(b []byte) error {
	if p.closed || p.ctx.Err() != nil {
		return errChild
	}
	return syscall.Sendto(p.fd, b, syscall.MSG_DONTWAIT|syscall.MSG_NOSIGNAL, nil)
}
func (p *Process) Renew() error {
	t := mono()
	if t == 0 {
		return errChild
	}
	binary.LittleEndian.PutUint64(p.pulse[1:], t)
	return p.send(p.pulse[:])
}
func (p *Process) Deliver(f Packet) error {
	if p.pulse[15] != byte(Listen) || f.Epoch != binary.LittleEndian.Uint32(p.pulse[9:]) || (f.Kind != 'W' && f.Kind != 'F') || !valid(f, true) {
		return ErrProtocol
	}
	return p.send(append([]byte{f.Kind}, f.Data...))
}
func (p *Process) Frame() ([]byte, time.Duration, error) {
	if p.closed {
		return nil, 0, errChild
	}
	var f [Measurement]byte
	n, _, e := syscall.Recvfrom(p.fd, f[:], syscall.MSG_DONTWAIT|syscall.MSG_TRUNC)
	if e == syscall.EAGAIN {
		return nil, 0, nil
	}
	if e != nil || n != len(f) {
		return nil, 0, errChild
	}
	tick := binary.LittleEndian.Uint64(f[10:])
	now := mono()
	if now < tick || tick == 0 {
		return nil, 0, ErrProtocol
	}
	return f[:], time.Duration(now - tick), nil
}
func (p *Process) Close() byte {
	if p == nil || p.closed {
		return 0
	}
	p.closed = true
	// Closing the socket tells the child to drop its own ALSA handles.
	syscall.Close(p.fd)
	code := byte(0)
	if p.control != nil && p.control.Process != nil {
		done := make(chan struct{})
		go func() { _ = p.control.Wait(); close(done) }()
		select {
		case <-done:
		case <-time.After(35 * time.Millisecond):
			p.cancel()
			<-done
		}
		if state := p.control.ProcessState; state != nil && state.ExitCode() >= 11 && state.ExitCode() <= 22 {
			code = byte(state.ExitCode())
		}
	}
	p.cancel()
	if p.done != nil {
		<-p.done
		for len(p.work) > 0 {
			clear(<-p.work)
		}
	}
	if p.detector != nil && p.detector.Process != nil {
		_ = p.detector.Wait()
	}
	return code
}
