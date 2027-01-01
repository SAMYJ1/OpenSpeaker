//go:build oh2p_trial

// Bounded status observation only. No microphone, raw key events, file
// export, commands from the peer, or authority to resume audio.
package audio

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"time"
)

const (
	trialLimit   = 90 * time.Second
	maxRecords   = 640
	interval     = 500 * time.Millisecond
	diagProtocol = "openspeaker-status/1"
)

var errObservation = errors.New("observation stopped")

type indicator string

const (
	started     indicator = "begin"
	readout     indicator = "sample"
	micStop     indicator = "mute_set"
	micChanged  indicator = "mute_cleared"
	factoryWake indicator = "wake_write"
	voicePolicy indicator = "voice_change"
	gap         indicator = "observer_gap"
	complete    indicator = "end"
)

type reading struct {
	Mic     int   `json:"mic_muted"`
	Mark    int   `json:"mute_file"`
	Wake    int   `json:"wake_file"`
	Led     int   `json:"led"`
	Media   int   `json:"media"`
	Left    int   `json:"left"`
	Right   int   `json:"right"`
	TTS     int   `json:"tts"`
	Alarm   int   `json:"alarm"`
	Window  int64 `json:"window_ms"`
	Busy    bool  `json:"busy_hint"`
	Stop    bool  `json:"inhibit"`
	Changed bool  `json:"changed"`
}

type traceEvent struct {
	Seq    int       `json:"seq"`
	MS     int64     `json:"ms"`
	Kind   indicator `json:"event"`
	Values *reading  `json:"values,omitempty"`
}

func level(p *int, top int) int {
	if p == nil || *p < 0 || *p > top {
		return -1
	}
	return *p
}
func mark(f presence) int {
	switch f {
	case present:
		return 1
	case missing:
		return 0
	}
	return -1
}
func numeric(s snapshot, changed bool) reading {
	values := reading{
		Mic: level(s.MicReport, 1), Mark: mark(s.Flags.Mute), Wake: mark(s.Flags.Wake),
		Led: level(s.CurrentLED, 999), Media: level(s.Media, 255), Left: -1, Right: -1,
		TTS: level(s.TTS, 1), Alarm: level(s.Alarm, 1), Window: s.Elapsed,
		Busy: s.Native == "busy_hint", Stop: s.Mic != "reported_on_only", Changed: changed,
	}
	if s.Mixer != nil {
		values.Left = level(&s.Mixer.Left, 255)
		values.Right = level(&s.Mixer.Right, 255)
	}
	if s.Flags.WakeOff != missing || s.Flags.SpeechOff != missing || values.Mark != 0 || values.Mic != 0 || changed {
		values.Stop = true
	}
	return values
}

type sampleFunc func(context.Context, int) reading

func sampler(files func() markers, ask func(context.Context, query) []byte, withContext bool) sampleFunc {
	return func(ctx context.Context, idx int) reading {
		start := time.Now()
		x := readings{first: files()}
		x.mic = ask(ctx, microphone)
		x.led = ask(ctx, lightsStatus)
		if idx%4 == 0 {
			x.volume = ask(ctx, media)
			x.mix = ask(ctx, softvol)
		}
		// Player context may cause the stock player to log metadata. Always opt in separately.
		if withContext && idx%2 == 0 {
			x.context = ask(ctx, playerContext)
		}
		x.last = files()
		s := decode(x)
		s.Elapsed = time.Since(start).Milliseconds()
		return numeric(s, x.first != x.last)
	}
}

type output struct {
	seq   int
	start time.Time
	w     io.Writer
}

func (o *output) emit(kind indicator, data *reading) error {
	if o.seq >= maxRecords {
		return errObservation
	}
	row := traceEvent{o.seq, time.Since(o.start).Milliseconds(), kind, data}
	b, e := json.Marshal(row)
	if e != nil || len(b) > 400 {
		return errObservation
	}
	b = append(b, '\n')
	n, e := o.w.Write(b)
	if e != nil || n != len(b) {
		return errObservation
	}
	o.seq++
	return nil
}

// Polling is solely for diagnostics. The marker observer remains responsive
// while a slow vendor query runs. Keep a single request in flight, no backlog.
func observe(parent context.Context, w io.Writer, edges <-chan indicator, sample sampleFunc, duration time.Duration) error {
	if duration <= 0 || duration > trialLimit || sample == nil || edges == nil {
		return errObservation
	}
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	o := output{start: time.Now(), w: w}
	if err := o.emit(started, nil); err != nil {
		return err
	}
	deadline := time.NewTimer(duration)
	defer deadline.Stop()
	poll := time.NewTicker(interval)
	defer poll.Stop()
	samples := make(chan reading, 1)
	inFlight := false
	count := 0
	received := 0
	queryNow := func() {
		if inFlight {
			return
		}
		inFlight = true
		go func(i int) {
			result := sample(ctx, i)
			select {
			case samples <- result:
			case <-ctx.Done():
			}
		}(count)
		count++
	}
	queryNow()
	for {
		select {
		case <-ctx.Done():
			return errObservation
		case <-deadline.C:
			cancel()
			if received == 0 {
				note(noSamplesSeen)
				return errObservation
			}
			return o.emit(complete, nil)
		case <-poll.C:
			queryNow()
		case event, ok := <-edges:
			if !ok || (event != micStop && event != micChanged && event != factoryWake && event != voicePolicy) {
				note(markerStreamLost)
				_ = o.emit(gap, nil)
				return errObservation
			}
			if err := o.emit(event, nil); err != nil {
				return err
			}
		case r := <-samples:
			if r.Mic < 0 || r.Mark < 0 || r.Led < 0 {
				note(statusIncomplete)
			}
			received++
			inFlight = false
			if err := o.emit(readout, &r); err != nil {
				return err
			}
		}
	}
}
