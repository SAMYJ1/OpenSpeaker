package duplex

import (
	"encoding/binary"
	"slices"
)

// One count plus four rows of 32 little-endian vocabulary indices and
// their lengths. Padding is canonical. No text, paths or weights accepted.
const AliasSize = 261

func validAlias(data []byte) bool {
	if len(data) != AliasSize || data[0] < 1 || data[0] > 4 {
		return false
	}
	reserved := [][]uint16{{179, 124, 184, 140, 213, 179, 159}, {127, 108, 139, 215, 80, 160, 88, 150}}
	rows := [][]uint16{}
	for i := 0; i < 4; i++ {
		row := data[1+i*65 : 1+(i+1)*65]
		n := int(row[0])
		if i >= int(data[0]) {
			for _, b := range row {
				if b != 0 {
					return false
				}
			}
			continue
		}
		if n < 2 || n > 32 {
			return false
		}
		ids := make([]uint16, n)
		for j := 0; j < 32; j++ {
			t := binary.LittleEndian.Uint16(row[1+2*j:])
			if j < n {
				if t < 3 || t >= 263 {
					return false
				}
				ids[j] = t
			} else if t != 0 {
				return false
			}
		}
		for _, old := range rows {
			if slices.Equal(ids, old) {
				return false
			}
		}
		for _, r := range reserved {
			if len(ids) <= len(r) && slices.Equal(ids, r[:len(ids)]) {
				return false
			}
			for k := 0; k+len(r) <= len(ids); k++ {
				if slices.Equal(ids[k:k+len(r)], r) {
					return false
				}
			}
		}
		rows = append(rows, ids)
	}
	return true
}
