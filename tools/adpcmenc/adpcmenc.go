// adpcmenc: 16-bit mono PCM (little endian, stdin) -> PS2 SPU-ADPCM frames (stdout).
//
// Each 16-byte frame holds 28 samples: byte 0 = filter<<4 | shift, byte 1 = flags (written as 0; the caller
// copies the original flags), 14 bytes of 4-bit residuals (low nibble first). Every frame tries the 5 filters
// and 13 shifts against the decoder's own history and keeps the one with the least squared error, so the
// output decodes exactly as simulated here (same rounding and clamping as the SPU decoder).
//
// usage: adpcmenc < in.pcm > out.adpcm   (input padded with zeros to a multiple of 28 samples)
package main

import (
	"bufio"
	"encoding/binary"
	"io"
	"os"
)

var filt = [5][2]int{{0, 0}, {60, 0}, {115, -52}, {98, -55}, {122, -60}}

func clamp(v, lo, hi int) int {
	if v < lo {
		return lo
	}
	if v > hi {
		return hi
	}
	return v
}

// try encodes one frame with a filter/shift; returns nibbles, squared error and the new history.
func try(x []int, f, sh, h1, h2 int) (nib [28]int, err int64, n1, n2 int) {
	f0, f1 := filt[f][0], filt[f][1]
	for i := 0; i < 28; i++ {
		pred := (h1*f0 + h2*f1 + 32) >> 6
		// residual r so that ((r<<12)>>sh) + pred ~= x
		d := x[i] - pred
		var r int
		if sh <= 12 {
			// round to nearest: r = d * 2^sh / 4096
			num := d << uint(sh)
			if num >= 0 {
				r = (num + 2048) >> 12
			} else {
				r = -((-num + 2048) >> 12)
			}
		}
		r = clamp(r, -8, 7)
		s := clamp(((r<<12)>>uint(sh))+pred, -32768, 32767)
		e := int64(s - x[i])
		err += e * e
		nib[i] = r
		h2, h1 = h1, s
	}
	return nib, err, h1, h2
}

func main() {
	data, _ := io.ReadAll(bufio.NewReader(os.Stdin))
	n := len(data) / 2
	frames := (n + 27) / 28
	x := make([]int, frames*28)
	for i := 0; i < n; i++ {
		x[i] = int(int16(binary.LittleEndian.Uint16(data[2*i:])))
	}
	w := bufio.NewWriter(os.Stdout)
	defer w.Flush()
	h1, h2 := 0, 0
	for fi := 0; fi < frames; fi++ {
		seg := x[fi*28 : fi*28+28]
		var best [28]int
		var bestErr int64 = -1
		bf, bs, b1, b2 := 0, 0, 0, 0
		for f := 0; f < 5; f++ {
			for sh := 0; sh <= 12; sh++ {
				nib, e, n1, n2 := try(seg, f, sh, h1, h2)
				if bestErr < 0 || e < bestErr {
					best, bestErr, bf, bs, b1, b2 = nib, e, f, sh, n1, n2
				}
			}
		}
		h1, h2 = b1, b2
		var out [16]byte
		out[0] = byte(bf<<4 | bs)
		for i := 0; i < 28; i += 2 {
			out[2+i/2] = byte(best[i]&15) | byte(best[i+1]&15)<<4
		}
		w.Write(out[:])
	}
}
