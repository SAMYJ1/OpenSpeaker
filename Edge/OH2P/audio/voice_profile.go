//go:build oh2p_trial && oh2p_voice

package audio

import (
	"crypto/sha256"
	"fmt"
)

var pcmSHA, spotSHA, wordsSHA string // release-generated, empty builds always refuse
const routeSHA = "b24e2dd1a402b49c6b285b23b983b56a48fac3d16b11078e7126b6a7e4b1d743"

func voiceFiles(read func(string, int64) []byte) bool {
	for _, v := range []struct {
		name, sum string
		size      int64
	}{
		{"/opt/openspeaker/bin/pcm", pcmSHA, 512 << 10},
		{"/opt/openspeaker/route.conf", routeSHA, 4096},
		{"/usr/lib/libasound.so.2.0.0", "0bc77f3b9378163cd2dde3de110471db93130e7b4dea62da9e73bcd04a23e556", 1024 << 10},
		{"/opt/openspeaker/bin/spot-lite", spotSHA, 5 << 20},
		{"/opt/openspeaker/kws/profile.bin", wordsSHA, 2 << 20},
	} {
		if len(v.sum) != 64 {
			return false
		}
		b := read(v.name, v.size)
		if len(b) == 0 || int64(len(b)) > v.size || fmt.Sprintf("%x", sha256.Sum256(b)) != v.sum {
			return false
		}
	}
	return true
}
