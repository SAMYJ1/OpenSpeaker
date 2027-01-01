#ifndef OS_SHARED_AUDIO_H
#define OS_SHARED_AUDIO_H
#include <stdint.h>
#include <stddef.h>
/* Passive, single-owner API. No autorun, default hardware or networking.
 * The host has to supply trustworthy state, including transitions in between
 * polls. Use CLOCK_MONOTONIC for timestamps, increment generation on any change.
 */
typedef struct {
    uint64_t sampled_ns;
    uint64_t generation;
    unsigned user_enabled;
    unsigned physical_mic_enabled;
    unsigned stock_idle;
    unsigned experimental_slot_verified;
    /* Linear gain from a trusted local volume source. 0 is silent.
     * Never infer volume from the network or set a system mixer control. */
    unsigned volume_known;
    unsigned gain_q15;
    /* Must verify the local alias chain before the first open, including
     * mico_record -> Capture -> dsnoop, and dmixer -> dmix. */
    unsigned shared_routes_verified;
} OSBoardState;
typedef int (*OSReadBoardState)(void *context, OSBoardState *destination);
typedef struct OSShared OSShared;
enum {
    OS_FRAMES = 960,
    OS_MICS = 4,
    OS_WORDS = OS_FRAMES * OS_MICS,
    OS_CAPTURE_BYTES = 1 + 4 * OS_WORDS
};
enum { OS_DENIED = -1, OS_LOST = -2, OS_STALE = -3, OS_FORMAT = -4, OS_IDLE = 0, OS_READY = 1 };
/* A successful opening returns an opaque nonzero lease for this interval only.
 * Single event loop. Check at least every 20 ms, and at every hardware event.
 * Revocation must also cancel the associated voice and transport sessions.
 */
OSShared *os_shared_new(OSReadBoardState read_state, void *context);
uint64_t os_shared_open(OSShared *);
int os_shared_poll(OSShared *, uint64_t lease);
int os_shared_capture(OSShared *, uint64_t lease, int32_t pcm[OS_WORDS]);
/* Interleaved 48 kHz S32_LE x4 in. Output is a 48 kHz mono S16_LE stream.
 * Returns the number of playback frames consumed, zero for backpressure. */
int os_shared_play(OSShared *, uint64_t lease, const int16_t *mono, size_t n);
/* Local binary protocol of edge -s32x4. Send only OS_READY frames. If
 * authorization is lost the whole packet is zero and the link must close.
 * Never enqueue audio from another lease. OS_IDLE means retry later. */
int os_shared_packet(OSShared *, uint64_t lease, uint8_t packet[OS_CAPTURE_BYTES]);
/* W, F, X from the owned edge process. OS_READY consumes the entire packet.
 * OS_IDLE means no bytes were accepted. Sequence numbers start at zero per
 * lease. Service the output pump at least once per 10 ms during playback. */
int os_shared_output(OSShared *, uint64_t lease, const uint8_t *packet, size_t bytes);
int os_shared_pump(OSShared *, uint64_t lease);
void os_shared_clear(OSShared *);
void os_shared_revoke(OSShared *);
void os_shared_free(OSShared *);
#endif
