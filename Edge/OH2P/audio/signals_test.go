package audio

import (
	"encoding/json"
	"reflect"
	"strings"
	"testing"
)

const version = "config mico version\n option ROM '1.62.2'\n option CHANNEL 'release'\n option HARDWARE 'OH2P'\n"
const levels = `numid=30,iface=MIXER,name='mysoftvol'
  ; type=INTEGER,access=rw---R--,values=2,min=0,max=255,step=0
  : values=160,160
  | dBscale-min=0.00dB,step=0.20dB,mute=0`

func clearMarkers() markers { return markers{missing, missing, missing, missing} }
func fixture() readings {
	return readings{
		first: clearMarkers(), last: clearMarkers(),
		mic:     []byte(`{"code":0,"info":"{\"status\":0}"}`),
		led:     []byte(`{"info":"stored led ids: ; current id 0"}`),
		volume:  []byte(`{"volume":160}`),
		mix:     []byte(levels),
		context: []byte(`{"code":0,"info":"{\"volume\":50,\"origin_volume\":90,\"device_player_status\":{\"player_volume\":90},\"is_alarm\":0,\"audio_meta\":{\"name\":\"SHOULD_NOT_APPEAR\"}}"}`),
	}
}
func TestBuildBoundaries(t *testing.T) {
	if !versionOK([]byte(version)) {
		t.Fatal("stock tags rejected")
	}
	for _, s := range []string{"", strings.ReplaceAll(version, "OH2P", "OH2"), strings.ReplaceAll(version, "1.62.2", "1.62.41"),
		version + " option ROM '1.62.2'\n", version + " option ROM '1.62.41'\n", version + "\x00", strings.ReplaceAll(version, "release", "test")} {
		if versionOK([]byte(s)) {
			t.Fatal("unsupported image")
		}
	}
}
func TestNeverCallOnWrongBuild(t *testing.T) {
	for _, v := range []string{strings.ReplaceAll(version, "1.62.2", "1.62.41"), version} {
		seen := 0
		check := func() bool {
			return staticMatch(func(name string, _ int64) []byte {
				seen++
				if name == "/usr/share/mico/version" {
					return []byte(v)
				}
				if name == "/etc/openwrt_release" {
					return []byte("DISTRIB_TARGET='meson/oh2p_32'\n")
				}
				return []byte("different profile")
			})
		}
		_, ok := readOnce(check, func() markers { t.Fatal("marker read"); return markers{} }, func(q query) []byte { t.Fatal("unexpected request"); return nil }, true)
		if ok || (v != version && seen != 1) {
			t.Fatal("a different version was queried")
		}
	}
}
func TestReportCannotApproveCapture(t *testing.T) {
	r := decode(fixture())
	if r.CaptureAllowed || r.Mic != "reported_on_only" || r.Native != "unknown" || r.TTS != nil || len(r.Hints) > 0 {
		t.Fatal(r)
	}
	if r.Percent == nil || *r.Percent != 50 || r.Media == nil || *r.Media != 160 || r.Mixer == nil || r.Mixer.Left != 160 || r.Mixer.Right != 160 {
		t.Fatal("percent, origin and scale must remain distinct")
	}
	b, _ := json.Marshal(r)
	if strings.Contains(string(b), "SHOULD_NOT_APPEAR") {
		t.Fatal("private context escaped")
	}
}
func TestMuteAlwaysWins(t *testing.T) {
	for _, change := range []func(*readings){
		func(r *readings) { r.first.Mute = present },
		func(r *readings) { r.last.Mute = present },
		func(r *readings) { r.led = []byte(`{"info":"stored led ids: 7(5) <- ; current id 14"}`) },
		func(r *readings) { r.led = []byte(`{"info":"stored led ids: ; current id 7"}`) },
		func(r *readings) { r.mic = []byte(`{"code":0,"info":"{\"status\":1}"}`) },
	} {
		r := fixture()
		change(&r)
		if s := decode(r); s.Mic != "mute_indicated" || s.CaptureAllowed {
			t.Fatal(s)
		}
	}
}
func TestInvalidReportsNeverBecomeOn(t *testing.T) {
	bad := []string{"", "{}", "null", `{"code":0,"info":{}}`, `{"code":1,"info":{"status":0}}`, `{"code":0,"info":{"status":false}}`,
		`{"code":0,"info":{"status":2}}`, `{"code":0,"info":{"status":1,"status":0}}`, `{"code":1,"code":0,"info":{"status":0}}`, `{"code":0,"info":{"status":0}}junk`, `{"code":0,"info":{"status":0.0}}`, strings.Repeat("0", maxReply+1)}
	for _, v := range bad {
		r := fixture()
		r.mic = []byte(v)
		if s := decode(r); s.Mic != "unknown" || s.CaptureAllowed {
			t.Fatal("unexpected affirmative state", s)
		}
	}
	r := fixture()
	r.first.Mute = unknown
	r.last.Mute = unknown
	if s := decode(r); s.Mic != "unknown" {
		t.Fatal("cannot infer from an inaccessible path")
	}
}
func TestNoAffirmativeIdle(t *testing.T) {
	for _, led := range []string{"1", "2", "3", "9", "11", "41"} {
		r := fixture()
		r.led = []byte(`{"info":"stored led ids: 14(3) <- ; current id ` + led + `"}`)
		if s := decode(r); s.Native != "busy_hint" || s.CaptureAllowed {
			t.Fatal(s)
		}
	}
	r := fixture()
	r.context = []byte(`{"code":0,"info":{"is_tts":1}}`)
	if s := decode(r); s.Native != "busy_hint" || s.CaptureAllowed {
		t.Fatal(s)
	}
	r.context = nil
	r.last.Wake = present
	r.first.Wake = present
	if s := decode(r); s.Native != "unknown" || len(s.Hints) != 1 || s.CaptureAllowed {
		t.Fatal("old marker is not an idle/busy latch")
	}
	r.led = []byte(`{"info":"unrecognized format"}`)
	if s := decode(r); s.CurrentLED != nil || s.Native != "unknown" || s.CaptureAllowed {
		t.Fatal(s)
	}
}
func TestMixAndVolume(t *testing.T) {
	for _, bad := range []string{"", strings.ReplaceAll(levels, "mysoftvol", "notifyvol"), strings.ReplaceAll(levels, "160,160", "256,160"), strings.ReplaceAll(levels, "max=255", "max=150"), levels + "\n: values=1,1"} {
		if mixerScale([]byte(bad)) != nil {
			t.Fatal("invalid mixer accepted")
		}
	}
	r := fixture()
	r.volume = []byte(`{"volume":256}`)
	if s := decode(r); s.Media != nil {
		t.Fatal("out of range")
	}
	r = fixture()
	r.mix = []byte(strings.ReplaceAll(levels, "160,160", "0,0"))
	if s := decode(r); len(s.Hints) < 2 || s.CaptureAllowed {
		t.Fatal(s)
	}
}
func TestOnlyNamedQueries(t *testing.T) {
	for _, withContext := range []bool{false, true} {
		var called []query
		methods := []query{microphone, lightsStatus, media, softvol}
		if withContext {
			methods = append(methods, playerContext)
		}
		result, ok := readOnce(func() bool { return true }, clearMarkers, func(q query) []byte {
			called = append(called, q)
			return nil
		}, withContext)
		if !ok || result.CaptureAllowed || result.Native != "unknown" || result.Mic != "unknown" || !reflect.DeepEqual(called, methods) {
			t.Fatal(result, called)
		}
	}
	want := []string{
		"/bin/ubus -t 1 -S call microphone status {}",
		"/bin/ubus -t 1 -S call led status {}",
		"/bin/ubus -t 1 -S call mediaplayer get_media_volume {}",
		"/usr/bin/amixer -c 0 cget name=mysoftvol",
		"/bin/ubus -t 1 -S call mediaplayer player_get_context {}",
	}
	for i, s := range want {
		if strings.Join(argv(query(i)), " ") != s {
			t.Fatal(i)
		}
	}
	if argv(query(99)) != nil {
		t.Fatal("unexpected operation")
	}
}
