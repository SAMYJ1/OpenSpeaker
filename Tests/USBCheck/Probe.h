#pragma once
#include <stdint.h>
typedef struct {
    uint64_t frames, left, right, simultaneous, silentRun, inputFaults;
    uint32_t peak, recent, native, wake, rendered, queuedAtYield;
    int halMute;
} OSProbeStats;
int probe_begin(int mode, const char *folder, const char *phrases);
int probe_tick(void);
void probe_stop(void);
OSProbeStats probe_stats(void);
int probe_output(const int16_t *data, int len);
int probe_online(void);
int probe_open(void);
int probe_signal(void);
int probe_initial_mute(void);
int probe_selftest(void);
