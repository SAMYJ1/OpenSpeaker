/* Only for an isolated Linux guest whose card 0 is snd-aloop.
 * No production backend supplies fake permissions or probe signals. */
#pragma once
#include "shared_audio.h"
#include <alsa/asoundlib.h>
#include <time.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <math.h>
#include <errno.h>
#include <unistd.h>
#define CHECK(expr)                                                                                \
    do {                                                                                           \
        if (!(expr)) {                                                                             \
            fprintf(stderr, "FAIL line %d  %s\n", __LINE__, #expr);                                \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)
static uint64_t ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000ull + t.tv_nsec;
}
static OSBoardState state = {.generation = 1,
                             .user_enabled = 1,
                             .physical_mic_enabled = 1,
                             .stock_idle = 1,
                             .experimental_slot_verified = 1,
                             .volume_known = 1,
                             .gain_q15 = 32768,
                             .shared_routes_verified = 1};
static unsigned bad;
static int sample(void *opaque, OSBoardState *b) {
    *b = state;
    b->sampled_ns = ns();
    if (bad == 1)
        return 0;
    if (bad == 2)
        b->sampled_ns -= 101000000;
    if (bad == 3)
        b->sampled_ns += 400000000;
    return 1;
}
static int open_raw(snd_pcm_t **p, const char *name, int rx, int wide) {
    int rc = snd_pcm_open(p, name, rx ? SND_PCM_STREAM_CAPTURE : SND_PCM_STREAM_PLAYBACK,
                          SND_PCM_NONBLOCK);
    if (rc < 0) {
        fprintf(stderr, "open %s %s\n", name, snd_strerror(rc));
        return rc;
    }
    fprintf(stderr, "device %s type %d\n", name, snd_pcm_type(*p));
    /* The observer is independent of both playback clients. Keep the
     * 10 ms sample windows but let it survive a guest scheduling delay.
     * No change to the 100 ms dmix ring or the client's 30 ms limit. */
    if (rx && !wide && !strcmp(name, "hw_test_out")) {
        snd_pcm_hw_params_t *hw;
        snd_pcm_hw_params_alloca(&hw);
        if (snd_pcm_hw_params_any(*p, hw) < 0 ||
            snd_pcm_hw_params_set_access(*p, hw, SND_PCM_ACCESS_RW_INTERLEAVED) < 0 ||
            snd_pcm_hw_params_set_format(*p, hw, SND_PCM_FORMAT_S16_LE) < 0 ||
            snd_pcm_hw_params_set_channels(*p, hw, 2) < 0 ||
            snd_pcm_hw_params_set_rate(*p, hw, 48000, 0) < 0 ||
            snd_pcm_hw_params_set_period_size(*p, hw, 480, 0) < 0 ||
            snd_pcm_hw_params_set_buffer_size(*p, hw, 19200) < 0 || snd_pcm_hw_params(*p, hw) < 0)
            return -1;
        return snd_pcm_start(*p);
    }
    rc = snd_pcm_set_params(*p, wide ? SND_PCM_FORMAT_S32_LE : SND_PCM_FORMAT_S16_LE,
                            SND_PCM_ACCESS_RW_INTERLEAVED, wide ? 4 : 2, 48000, 0,
                            wide ? 128000 : 100000);
    if (rc < 0) {
        fprintf(stderr, "configure %s %s\n", name, snd_strerror(rc));
        return rc;
    }
    if (rx)
        return snd_pcm_start(*p);
    return 0;
}

static int16_t stock[480 * 2], client[480];
static int32_t source_frames[480 * 4];
static float cost[80], sint[80];
static void tones(void) {
    for (int i = 0; i < 80; i++) {
        double a = i * 2.0 * M_PI / 80;
        cost[i] = cos(a);
        sint[i] = sin(a);
    }
    for (int i = 0; i < 480; i++) {
        stock[i * 2] = stock[i * 2 + 1] = (int16_t)(sint[i % 80] * 3300);
        client[i] = (int16_t)(sint[(i * 2) % 80] * 9200);
        for (int c = 0; c < 4; c++)
            source_frames[i * 4 + c] = ((i % 80) + 1) * (c + 1) * 65536;
    }
}
static inline unsigned count_good(const int32_t *in, int n) {
    unsigned good = 0;
    for (int i = 0; i < n; i++, in += 4)
        if (in[0] > 0 && in[0] <= 80 * 65536 && in[1] == in[0] * 2 && in[2] == in[0] * 3 &&
            in[3] == in[0] * 4)
            good++;
    return good;
}
static int play(snd_pcm_t *device, const void *data) {
    int r = snd_pcm_writei(device, data, 480);
    if (r < 0 && r != -EAGAIN) {
        fprintf(stderr, "stimulus lost %d\n", r);
        return -1;
    }
    return 0;
}
static inline int original(snd_pcm_t *capture, snd_pcm_t *playback, unsigned *reads) {
    int32_t input[960 * 4];
    int r = snd_pcm_readi(capture, input, 960);
    if (r > 0)
        *reads += count_good(input, r);
    else if (r < 0 && r != -EAGAIN) {
        fprintf(stderr, "stock lost %d\n", r);
        return -1;
    }
    return play(playback, stock);
}
typedef struct {
    unsigned mixed, stock_only, total, unexpected, original_samples, custom_samples;
} Totals;
static unsigned last_ms;
static int inspect_one(snd_pcm_t *sink, Totals *t, int expect_both, unsigned dt) {
    static int16_t raw[480 * 2];
    static int fill;
    int n = snd_pcm_readi(sink, raw + fill * 2, 480 - fill);
    if (n == -EAGAIN || n == 0)
        return 0;
    if (n < 0) {
        fprintf(stderr, "sink lost %d\n", n);
        return -1;
    }
    fill += n;
    if (fill < 480)
        return 0;
    fill = 0;
    double ax = 0, ay = 0, bx = 0, by = 0;
    for (int i = 0; i < 480; i++) {
        double y = raw[2 * i];
        ax += y * cost[i % 80];
        ay += y * sint[i % 80];
        bx += y * cost[2 * i % 80];
        by += y * sint[2 * i % 80];
    }
    double a = hypot(ax, ay) / 240., b = hypot(bx, by) / 240.;
    if (b > 120)
        last_ms = dt;
    if (!t)
        return 1;
    t->total++;
    if (a > 1900 && b > 1300)
        t->mixed++;
    if (a > 1900 && b < 120)
        t->stock_only++;
    if (!expect_both && b > 120)
        t->unexpected++;
    return 1;
}

static int check_mix(snd_pcm_t *sink, Totals *t, int expect_both, unsigned dt) {
    /* Catch up after guest scheduling pauses. Account for every window.
     * The analyzer must still fail on any actual loss or overrun. */
    for (int i = 0; i < 10; i++) {
        int result = inspect_one(sink, t, expect_both, dt);
        if (result <= 0)
            return result;
    }
    return 0;
}

static int loopback_only(void) {
    char card[100] = {0};
    FILE *f = fopen("/proc/asound/card0/id", "r");
    if (!f)
        return 0;
    int ok = fgets(card, sizeof(card), f) != NULL && !strcmp(card, "Loopback\n");
    fclose(f);
    return ok;
}
