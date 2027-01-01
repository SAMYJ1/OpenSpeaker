/* OH2P laboratory backend for the declared, shared ALSA aliases. */
#include "shared_audio.h"
#include <alsa/asoundlib.h>
#include <time.h>
#include <stddef.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>

struct OSShared {
    OSReadBoardState read;
    void *context;
    uint64_t generation, lease, last, serial;
    snd_pcm_t *capture, *playback;
    int32_t pending[OS_WORDS];
    unsigned filled;
    unsigned skip;
    uint32_t sequence;
    unsigned gain;
    int16_t output[4800];
    size_t remaining, offset;
};

static uint64_t clock_now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0)
        return 0;
    return (uint64_t)t.tv_sec * 1000000000u + (uint64_t)t.tv_nsec;
}

static int authorized(OSShared *s, OSBoardState *b) {
    memset(b, 0, sizeof(*b));
    if (!s || !s->read || s->read(s->context, b) != 1)
        return 0;
    uint64_t now = clock_now();
    return now && b->generation && b->sampled_ns && b->sampled_ns <= now &&
           now - b->sampled_ns <= 100000000u && b->user_enabled == 1 &&
           b->physical_mic_enabled == 1 && b->volume_known == 1 && b->gain_q15 <= 32768 &&
           b->stock_idle == 1 && b->experimental_slot_verified == 1 &&
           b->shared_routes_verified == 1;
}

static void release(snd_pcm_t **h) {
    snd_pcm_t *p = *h;
    *h = NULL;
    if (p) {
        snd_pcm_drop(p);
        snd_pcm_close(p);
    }
}
void os_shared_clear(OSShared *s) {
    if (!s)
        return;
    s->remaining = s->offset = 0;
    memset(s->output, 0, sizeof(s->output));
    release(&s->playback);
}
void os_shared_revoke(OSShared *s) {
    if (!s)
        return;
    s->lease = 0;
    s->sequence = s->gain = 0;
    s->filled = s->skip = 0;
    memset(s->pending, 0, sizeof(s->pending));
    os_shared_clear(s);
    release(&s->capture);
}
void os_shared_free(OSShared *s) {
    os_shared_revoke(s);
    free(s);
}
OSShared *os_shared_new(OSReadBoardState read, void *context) {
    if (!read)
        return NULL;
    OSShared *s = calloc(1, sizeof(*s));
    if (s) {
        s->read = read;
        s->context = context;
    }
    return s;
}
int os_shared_poll(OSShared *s, uint64_t lease) {
    if (!s || !lease || s->lease != lease)
        return OS_STALE;
    OSBoardState b;
    if (!authorized(s, &b) || s->generation != b.generation || b.sampled_ns < s->last ||
        s->gain != b.gain_q15) {
        os_shared_revoke(s);
        return OS_DENIED;
    }
    s->last = b.sampled_ns;
    return OS_READY;
}
static int start_pcm(snd_pcm_t **out, int capture) {
    snd_pcm_t *p = NULL;
    const char *alias = capture ? "mico_record" : "dmixer";
    if (snd_pcm_open(&p, alias, capture ? SND_PCM_STREAM_CAPTURE : SND_PCM_STREAM_PLAYBACK,
                     SND_PCM_NONBLOCK) < 0)
        return OS_LOST;
    /* No fallback to a default, exclusive sound device or unverified alias. */
    if (snd_pcm_type(p) != (capture ? SND_PCM_TYPE_PLUG : SND_PCM_TYPE_DMIX) ||
        snd_pcm_set_params(p, capture ? SND_PCM_FORMAT_S32_LE : SND_PCM_FORMAT_S16_LE,
                           SND_PCM_ACCESS_RW_INTERLEAVED, capture ? 4 : 2, 48000, 0,
                           capture ? 128000 : 100000) < 0) {
        snd_pcm_close(p);
        return OS_FORMAT;
    }
    snd_pcm_uframes_t buf = 0, period = 0;
    if (snd_pcm_get_params(p, &buf, &period) < 0 || !period || buf > 6144 ||
        (capture && (buf != 6144 || period != 384 || snd_pcm_start(p) < 0))) {
        snd_pcm_close(p);
        return OS_FORMAT;
    }
    if (!capture) {
        /* The shared device uses a 100 ms ring. Only prime two periods
         * of this client's stream. Leave the other clients' clocks alone. */
        snd_pcm_sw_params_t *sw;
        snd_pcm_sw_params_alloca(&sw);
        if (period != 480 || buf != 4800 || snd_pcm_sw_params_current(p, sw) < 0 ||
            snd_pcm_sw_params_set_start_threshold(p, sw, 2 * period) < 0 ||
            snd_pcm_sw_params(p, sw) < 0) {
            snd_pcm_close(p);
            return OS_FORMAT;
        }
    }
    *out = p;
    return OS_READY;
}

uint64_t os_shared_open(OSShared *s) {
    if (!s)
        return 0;
    os_shared_revoke(s);
    OSBoardState b;
    if (!authorized(s, &b) || s->serial == UINT64_MAX)
        return 0;
    s->generation = b.generation;
    s->last = b.sampled_ns;
    s->gain = b.gain_q15;
    if (start_pcm(&s->capture, 1) != OS_READY)
        return 0;
    s->lease = ++s->serial;
    /* The shared capture plugin may still expose frames from before admission. */
    s->skip = 6144;
    return os_shared_poll(s, s->lease) == OS_READY ? s->lease : 0;
}

int os_shared_capture(OSShared *s, uint64_t lease, int32_t pcm[OS_WORDS]) {
    if (!pcm)
        return OS_FORMAT;
    memset(pcm, 0, sizeof(s->pending));
    int status = os_shared_poll(s, lease);
    if (status != OS_READY)
        return status;
    int n = (int)snd_pcm_readi(s->capture, s->pending + s->filled * 4, OS_FRAMES - s->filled);
    if (n == -EAGAIN || n == 0)
        return OS_IDLE;
    if (n < 0 || (unsigned)n > OS_FRAMES - s->filled) {
        os_shared_revoke(s);
        return OS_LOST;
    }
    status = os_shared_poll(s, lease);
    if (status != OS_READY)
        return status;
    if (s->skip) {
        s->skip = s->skip > (unsigned)n ? s->skip - n : 0;
        memset(s->pending, 0, sizeof(s->pending));
        return OS_IDLE;
    }
    s->filled += (unsigned)n;
    if (s->filled < OS_FRAMES)
        return OS_IDLE;
    memcpy(pcm, s->pending, sizeof(s->pending));
    memset(s->pending, 0, sizeof(s->pending));
    s->filled = 0;
    return OS_READY;
}

int os_shared_play(OSShared *s, uint64_t lease, const int16_t *mono, size_t n) {
    if (!mono || !n || n > OS_FRAMES)
        return OS_FORMAT;
    int r = os_shared_poll(s, lease);
    if (r != OS_READY)
        return r;
    if (!s->gain)
        return (int)n;
    if (!s->playback) {
        r = start_pcm(&s->playback, 0);
        if (r != OS_READY) {
            os_shared_revoke(s);
            return r;
        }
    }
    /* Data already handed to dmix may be audible after a drop. Bound
     * that tail by keeping new audio in our own revocable buffer. */
    snd_pcm_sframes_t delayed = 0;
    int rc = snd_pcm_delay(s->playback, &delayed);
    if (rc == -EPIPE || (rc == 0 && delayed < 0)) {
        /* Pauses between utterances may empty only our playback stream.
         * Never rewind capture, restore an expired lease or replay audio. */
        if (snd_pcm_prepare(s->playback) < 0) {
            os_shared_revoke(s);
            return OS_LOST;
        }
        delayed = 0;
    } else if (rc < 0) {
        os_shared_revoke(s);
        return OS_LOST;
    }
    if (delayed >= 1440)
        return OS_IDLE;
    if (n > 1440 - (size_t)delayed)
        n = 1440 - (size_t)delayed;
    int16_t stereo[OS_FRAMES * 2];
    /* dmixer is below the stock soft-volume plug-in. Mirror the supplied
     * volume without writing to it and cap our own contribution at -12 dB. */
    for (size_t i = 0; i < n; i++)
        stereo[2 * i] = stereo[2 * i + 1] =
            (int16_t)(((int32_t)mono[i] * (int32_t)s->gain) / 131072);
    r = os_shared_poll(s, lease);
    if (r != OS_READY)
        return r;
    int frames = (int)snd_pcm_writei(s->playback, stereo, n);
    if (frames == -EAGAIN)
        return OS_IDLE;
    if (frames == -EPIPE && snd_pcm_prepare(s->playback) >= 0) {
        r = os_shared_poll(s, lease);
        if (r != OS_READY)
            return r;
        /* EPIPE means no frames from this write were accepted. Retry only
         * the current, still-authorized fragment, once. */
        frames = (int)snd_pcm_writei(s->playback, stereo, n);
    }
    if (frames < 0) {
        os_shared_revoke(s);
        return OS_LOST;
    }
    r = os_shared_poll(s, lease);
    return r == OS_READY ? frames : r;
}

int os_shared_packet(OSShared *s, uint64_t lease, uint8_t packet[OS_CAPTURE_BYTES]) {
    if (!packet)
        return OS_FORMAT;
    memset(packet, 0, OS_CAPTURE_BYTES);
    int32_t pcm[OS_WORDS];
    int r = os_shared_capture(s, lease, pcm);
    if (r != OS_READY)
        return r;
    for (size_t i = 0; i < OS_WORDS; i++) {
        uint32_t word = (uint32_t)pcm[i];
        for (unsigned k = 0; k < 4; k++)
            packet[1 + 4 * i + k] = (uint8_t)(word >> (8 * k));
    }
    r = os_shared_poll(s, lease);
    if (r != OS_READY) {
        memset(packet, 0, OS_CAPTURE_BYTES);
        return r;
    }
    /* Valid only after both state reads surrounding the capture and the
     * check above. The first byte is never set on a partially filled frame. */
    packet[0] = 0x0f;
    return OS_READY;
}

int os_shared_pump(OSShared *s, uint64_t lease) {
    int r = os_shared_poll(s, lease);
    if (r != OS_READY)
        return r;
    if (!s->remaining)
        return OS_READY;
    size_t n = s->remaining < OS_FRAMES ? s->remaining : OS_FRAMES;
    int played = os_shared_play(s, lease, s->output + s->offset, n);
    if (played < 0)
        return played;
    memset(s->output + s->offset, 0, played * sizeof(int16_t));
    s->offset += (size_t)played;
    s->remaining -= (size_t)played;
    return s->remaining ? OS_IDLE : OS_READY;
}
int os_shared_output(OSShared *s, uint64_t lease, const uint8_t *packet, size_t bytes) {
    int r = os_shared_poll(s, lease);
    if (r != OS_READY)
        return r;
    if (!packet || bytes < 7 || bytes > 7 + sizeof(s->output))
        goto bad;
    uint32_t seq = ((uint32_t)packet[1] << 24) | ((uint32_t)packet[2] << 16) |
                   ((uint32_t)packet[3] << 8) | packet[4];
    size_t n = ((size_t)packet[5] << 8) | packet[6];
    if (n + 7 != bytes || seq != s->sequence || seq == UINT32_MAX)
        goto bad;
    if ((packet[0] == 'F' || packet[0] == 'X') && !n) {
        s->sequence++;
        if (packet[0] == 'F')
            os_shared_clear(s);
        else
            os_shared_revoke(s);
        return OS_READY;
    }
    if (packet[0] != 'W' || !n || (n & 1))
        goto bad;
    if (s->remaining)
        return OS_IDLE;
    s->sequence++;
    s->remaining = n / 2;
    s->offset = 0;
    for (size_t i = 0; i < s->remaining; i++)
        s->output[i] = (int16_t)((uint16_t)packet[7 + 2 * i] | ((uint16_t)packet[8 + 2 * i] << 8));
    return os_shared_poll(s, lease);
bad:
    os_shared_revoke(s);
    return OS_FORMAT;
}
