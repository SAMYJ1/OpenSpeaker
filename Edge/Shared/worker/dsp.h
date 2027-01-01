#ifndef OPEN_SPEAKER_PROBE_DSP_H
#define OPEN_SPEAKER_PROBE_DSP_H
#include <stdint.h>
#include <string.h>
typedef struct {
  int16_t tail[14];
} OSDecimator;
/* OH2P interleaved S32_LE. Normalize the existing 15-tap FIR to unity DC
 * gain in Q15. The fourth signal may be metered, never selected for voice. */
static inline int os_mono(OSDecimator *d, const int32_t *in, unsigned mic,
                   uint16_t peaks[4], int16_t out[320]) {
  static const int16_t coef[] = {56,   -138, -472, -505, 940,  4214, 7641, 9296,
                                 7641, 4214, 940,  -505, -472, -138, 56};
  int16_t buf[974];
  memset(peaks, 0, 8);
  memset(out, 0, 640);
  if (mic >= 3)
    return 0;
  memcpy(buf, d->tail, sizeof(d->tail));
  for (unsigned i = 0; i < 960; i++) {
    for (unsigned j = 0; j < 4; j++) {
      int32_t s = in[4 * i + j] / 65536;
      unsigned mag = s < 0 ? -s : s;
      if (mag > peaks[j])
        peaks[j] = (uint16_t)mag;
      if (mic == j)
        buf[i + 14] = (int16_t)s;
    }
  }
  memcpy(d->tail, buf + 960, sizeof(d->tail));
  for (unsigned i = 0; i < 320; i++) {
    int64_t sum = 0;
    for (unsigned j = 0; j < 15; j++)
      sum += ((int32_t)coef[j]) * buf[3 * i + j];
    sum /= 32768;
    out[i] = (int16_t)(sum > 32767 ? 32767 : sum < -32768 ? -32768 : sum);
  }
  return 1;
}
#endif
