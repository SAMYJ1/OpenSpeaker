//go:build oh2p_trial && oh2p_voice && oh2p_renew

package audio

import (
	"os"
	"testing"
	"time"
)

func TestRC7NoFallback(t *testing.T) {
	for _, content := range []string{"", "{}", "{\"version\":6}", "{\"endpoint\":\"10.0.0.2:48527\",\"not_before\":1700000001,\"not_after\":1700000901}"} {
		dir := t.TempDir()
		if err := os.WriteFile(dir+"/permit.json", []byte(content), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := loadEnrolment(dir); err == nil {
			t.Fatal("missing identity accepted")
		}
	}
}
func TestRC7CertificateWindow(t *testing.T) {
	dir := os.Getenv("RC7_FIXTURE")
	if dir == "" {
		t.Skip("cross-language ephemeral fixture")
	}
	e, err := loadEnrolment(dir + "/device")
	if err != nil {
		t.Fatal("identity load")
	}
	leaf, err := os.ReadFile(dir + "/invite")
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	host := "10.0.2.88"
	g, config, ok := e.accept(leaf, host, now)
	if !ok || config == nil || config.InsecureSkipVerify || config.VerifyConnection == nil || g.Endpoint != host+":48527" || g.Until-g.Start != 900 {
		t.Fatal("host approval rejected")
	}
	for _, v := range []time.Time{time.Unix(g.Start-1, 0), time.Unix(g.Until-110, 0), time.Unix(g.Until, 0)} {
		if _, _, ok := e.accept(leaf, host, v); ok {
			t.Fatal("invalid time accepted")
		}
	}
	for _, source := range []string{"10.0.2.87", "0.0.0.0", "::1", "127.0.0.1", "8.8.8.8"} {
		if _, _, ok := e.accept(leaf, source, now); ok {
			t.Fatal("unbound address accepted")
		}
	}
	other, err := os.ReadFile(dir + "/other")
	if err != nil {
		t.Fatal(err)
	}
	for _, x := range [][]byte{nil, leaf[:10], append(append([]byte{}, leaf...), 1), other} {
		if _, _, ok := e.accept(x, host, now); ok {
			t.Fatal("incorrect approval accepted")
		}
	}
	t.Log("enrolled host, address and lifetime confirmed")
}
