// Diagnostic snapshots only. No state returned here authorizes a capture.
package audio

import (
	"bytes"
	"encoding/json"
	"io"
	"regexp"
	"strconv"
	"strings"
)

type presence string

const (
	unknown presence = "unknown"
	present presence = "present"
	missing presence = "absent"
)

type markers struct {
	Mute      presence `json:"pns_mute"`
	Wake      presence `json:"player_wakeup"`
	WakeOff   presence `json:"voice_wakeup_disabled"`
	SpeechOff presence `json:"voice_support_disabled"`
}

type mixer struct {
	Left  int `json:"left"`
	Right int `json:"right"`
}

type snapshot struct {
	Profile        string   `json:"profile"`
	CaptureAllowed bool     `json:"capture_allowed"`
	Layout         string   `json:"declared_channels"`
	Mic            string   `json:"microphone"`
	MicReport      *int     `json:"microphone_status"`
	Flags          markers  `json:"markers"`
	Native         string   `json:"assistant"`
	Hints          []string `json:"stop_hints"`
	CurrentLED     *int     `json:"current_led"`
	TTS            *int     `json:"is_tts"`
	Alarm          *int     `json:"is_alarm"`
	Percent        *int     `json:"player_volume_percent"`
	Media          *int     `json:"media_scale_0_255"`
	Mixer          *mixer   `json:"mysoftvol_0_255"`
	Elapsed        int64    `json:"read_window_ms"`
}

// The stock bus returns an outer object and sometimes nests a JSON string
// in info. Discard all metadata other than the explicitly selected fields.
const maxReply = 32768

func object(raw []byte) map[string]json.RawMessage {
	if len(raw) == 0 || len(raw) > maxReply {
		return nil
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	x, e := d.Token()
	if e != nil || x != json.Delim('{') {
		return nil
	}
	fields := map[string]json.RawMessage{}
	for d.More() {
		t, err := d.Token()
		key, ok := t.(string)
		if err != nil || !ok || len(key) > 128 {
			return nil
		}
		if _, dup := fields[key]; dup {
			return nil
		}
		var value json.RawMessage
		if d.Decode(&value) != nil {
			return nil
		}
		fields[key] = value
	}
	end, e := d.Token()
	if e != nil || end != json.Delim('}') {
		return nil
	}
	if _, e = d.Token(); e != io.EOF {
		return nil
	}
	return fields
}

func number(row map[string]json.RawMessage, k string, max int) *int {
	s := string(row[k])
	n, err := strconv.Atoi(s)
	if err != nil || n < 0 || n > max || strconv.Itoa(n) != s {
		return nil
	}
	return &n
}

func success(row map[string]json.RawMessage) bool {
	return number(row, "code", 0) != nil
}

func info(raw []byte) map[string]json.RawMessage {
	row := object(raw)
	if !success(row) {
		return nil
	}
	inner := row["info"]
	if len(inner) > 0 && inner[0] == '"' {
		var text string
		if json.Unmarshal(inner, &text) != nil {
			return nil
		}
		inner = []byte(text)
	}
	return object(inner)
}

var ledLine = regexp.MustCompile(`^stored led ids:((?:\s*[0-9]{1,3}\(-?[0-9]{1,10}\)\s*<-\s*)*)\s*;\s*current id (-?[0-9]{1,3})\s*$`)
var ledItem = regexp.MustCompile(`([0-9]{1,3})\(`)

func lights(raw []byte) (*int, []int) {
	row := object(raw)
	if _, ok := row["code"]; ok && !success(row) {
		return nil, nil
	}
	var text string
	if json.Unmarshal(row["info"], &text) != nil || len(text) > 2048 {
		return nil, nil
	}
	m := ledLine.FindStringSubmatch(text)
	if m == nil {
		return nil, nil
	}
	v, err := strconv.Atoi(m[2])
	if err != nil {
		return nil, nil
	}
	ids := []int{v}
	for _, item := range ledItem.FindAllStringSubmatch(m[1], -1) {
		n, _ := strconv.Atoi(item[1])
		ids = append(ids, n)
	}
	return &v, ids
}

var parsedScale = regexp.MustCompile(`^\s*: values=([0-9]{1,3}),([0-9]{1,3})\s*$`)

func mixerScale(raw []byte) *mixer {
	if len(raw) > 4096 {
		return nil
	}
	name, dimension := false, false
	var result *mixer
	for _, line := range strings.Split(string(raw), "\n") {
		if strings.HasPrefix(line, "numid=") {
			if name || !strings.Contains(line, ",iface=MIXER,name='mysoftvol'") {
				return nil
			}
			name = true
		}
		if strings.Contains(line, "type=INTEGER,") && strings.Contains(line, ",values=2,min=0,max=255,") {
			dimension = true
		}
		if m := parsedScale.FindStringSubmatch(line); m != nil {
			l, _ := strconv.Atoi(m[1])
			r, _ := strconv.Atoi(m[2])
			if result != nil || l > 255 || r > 255 {
				return nil
			}
			result = &mixer{l, r}
		}
	}
	if !name || !dimension {
		return nil
	}
	return result
}

type readings struct {
	first, last                    markers
	mic, volume, led, context, mix []byte
}

func decode(x readings) snapshot {
	s := snapshot{Profile: "OH2P 1.62.2", Layout: "0..2 mics, 3 reference", Mic: "unknown", Native: "unknown", Flags: x.last, Hints: []string{}}
	s.MicReport = number(info(x.mic), "status", 1)
	var ids []int
	s.CurrentLED, ids = lights(x.led)
	markerMute := x.first.Mute == present || x.last.Mute == present
	ledMute, active := false, false
	for _, id := range ids {
		switch id {
		case 7:
			ledMute = true
		case 1, 2, 3, 9, 11, 41:
			active = true
		}
	}
	if markerMute || ledMute || (s.MicReport != nil && *s.MicReport == 1) {
		s.Mic = "mute_indicated"
		s.Hints = append(s.Hints, "mic_inhibit")
	} else if x.first == x.last && x.last.Mute == missing && s.MicReport != nil && *s.MicReport == 0 {
		s.Mic = "reported_on_only"
	}
	if x.first != x.last {
		s.Hints = append(s.Hints, "markers_changed")
	}
	if x.first.WakeOff == present || x.last.WakeOff == present || x.first.SpeechOff == present || x.last.SpeechOff == present {
		s.Hints = append(s.Hints, "voice_feature_disabled")
	}
	if x.first.Wake == present || x.last.Wake == present {
		// This file may survive the end of a dialog.
		s.Hints = append(s.Hints, "wake_marker_age_unknown")
	}
	ctx := info(x.context)
	s.TTS = number(ctx, "is_tts", 1)
	s.Alarm = number(ctx, "is_alarm", 1)
	s.Percent = number(ctx, "volume", 100)
	if active {
		s.Hints = append(s.Hints, "voice_or_transition_led")
		s.Native = "busy_hint"
	}
	if s.TTS != nil && *s.TTS == 1 {
		s.Hints = append(s.Hints, "tts")
		s.Native = "busy_hint"
	}
	if s.Alarm != nil && *s.Alarm == 1 {
		s.Hints = append(s.Hints, "alarm")
	}
	vol := object(x.volume)
	if _, ok := vol["code"]; !ok || success(vol) {
		s.Media = number(vol, "volume", 255)
	}
	s.Mixer = mixerScale(x.mix)
	if s.Mixer != nil && (s.Mixer.Left == 0 || s.Mixer.Right == 0) {
		s.Hints = append(s.Hints, "zero_mixer_channel")
	}
	if s.Media != nil && s.Mixer != nil && (*s.Media != s.Mixer.Left || *s.Media != s.Mixer.Right) {
		s.Hints = append(s.Hints, "mixer_disagrees")
	}
	return s
}
