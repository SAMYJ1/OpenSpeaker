/* No acoustic devices. Exercise the exact worker conversion and channel
 * exclusions. */
#include "dsp.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
  int32_t a[3840] = {0};
  for (int i = 0; i < 960; i++) {
    a[i * 4 + 0] = 1000 * 65536;
    a[i * 4 + 1] = -2000 * 65536;
    a[i * 4 + 2] = 3000 * 65536;
    a[i * 4 + 3] = INT32_MIN;
  }
  for (int mic = 0; mic <= 3; mic++) {
    OSDecimator d = {0};
    int16_t out[320] = {0};
    uint16_t levels[4] = {0};
    int ok = os_mono(&d, a, mic, levels, out);
    if (mic == 3) {
      assert(!ok && !out[30]);
      continue;
    }
    assert(ok && levels[0] == 1000 && levels[1] == 2000 && levels[2] == 3000 &&
           levels[3] == 32768);
    assert((out[30] == (int[]){1000, -2000, 3000}[mic]));
  }
  for (int i = 0; i < 960; i++)
    a[i * 4] = a[i * 4 + 1] = a[i * 4 + 2] = 0;
  OSDecimator b = {0};
  int16_t out[320] = {0};
  uint16_t levels[4] = {0};
  assert(os_mono(&b, a, 0, levels, out));
  for (int i = 0; i < 320; i++)
    assert(!out[i]);
  puts("PCM reference isolated and microphone order preserved");
}
