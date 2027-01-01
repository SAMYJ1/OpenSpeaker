/* Stream 16 kHz mono PCM into the 80-bin, 10 ms log-mel input of the model. */
#include "frontend.h"
#include "neural.h"
#include <float.h>
#include <math.h>
#include <string.h>
enum { W = 400, N = 512, HOP = 160, BINS = 80, M = 29 };
static float window[W], cs[N / 2], sn[N / 2], filter[N / 2];
static int reverse[N], lower[N / 2];
static float samples[1024], feat[M + 2][BINS], output[4 * 320];
static int length, frames;
static inline float mel(float hz) { return 1127.0f * logf(1.0f + hz / 700.0f); }
void frontend_init(void) {
    const double tau = 6.2831853071795864769;
    for (int i = 0; i < W; i++)
        window[i] = (float)pow(.5 - .5 * cos(tau * i / (W - 1)), .85);
    for (int i = 0; i < N; i++) {
        int j = i, b = 0;
        for (int k = N; k > 1; k >>= 1) {
            b = b * 2 + (j & 1);
            j >>= 1;
        }
        reverse[i] = b;
    }
    float bottom = mel(20), step = (mel(7600) - bottom) / (BINS + 1);
    for (int i = 0; i < N / 2; i++) {
        cs[i] = (float)cos(tau * i / N);
        sn[i] = (float)-sin(tau * i / N);
        float p = (mel((float)i * 16000 / N) - bottom) / step;
        int b = (int)floorf(p);
        lower[i] = b - 1;
        filter[i] = p - b;
    }
    frontend_reset();
}
void frontend_reset(void) {
    memset(samples, 0, sizeof(samples));
    memset(feat, 0, sizeof(feat));
    memset(output, 0, sizeof(output));
    frames = 0;
    length = 0;
    neural_clear();
}
static void frame(const float *in, float *f) {
    float re[N] = {0}, im[N] = {0}, mean = 0;
    for (int i = 0; i < W; i++)
        mean += in[i];
    mean /= W;
    float prev = in[0] - mean;
    for (int i = 0; i < W; i++) {
        float x = in[i] - mean;
        re[reverse[i]] = (x - .97f * prev) * window[i];
        prev = x;
    }
    for (int span = 2; span <= N; span <<= 1) {
        int half = span / 2;
        for (int i = 0; i < N; i += span)
            for (int k = 0; k < half; k++) {
                int l = i + k, r = l + half, j = k * (N / span);
                float v = re[r] * cs[j] - im[r] * sn[j], w = im[r] * cs[j] + re[r] * sn[j];
                re[r] = re[l] - v;
                im[r] = im[l] - w;
                re[l] += v;
                im[l] += w;
            }
    }
    memset(f, 0, sizeof(float) * BINS);
    for (int i = 0; i < N / 2; i++) {
        float p = re[i] * re[i] + im[i] * im[i];
        int b = lower[i];
        if (b >= 0 && b < BINS)
            f[b] += p * (1 - filter[i]);
        if (b + 1 >= 0 && b + 1 < BINS)
            f[b + 1] += p * filter[i];
    }
    for (int j = 0; j < BINS; j++)
        f[j] = logf(fmaxf(FLT_EPSILON, f[j]));
}
void frontend_feed(const int16_t pcm[320], void (*receive)(const float *encoded)) {
    /* Reflect the first 120 samples before the first window. */
    if (!length) {
        for (int i = 0; i < 120; i++)
            samples[i] = pcm[119 - i] / 32768.f;
        length = 120;
    }
    for (int j = 0; j < 320; j++)
        samples[length++] = pcm[j] / 32768.f;
    while (length >= W) {
        frame(samples, feat[frames++]);
        length -= HOP;
        memmove(samples, samples + HOP, length * sizeof(float));
    }
    if (frames > M) {
        neural_chunk(&feat[0][0], output);
        frames -= 16;
        memmove(feat, feat + 16, frames * sizeof(feat[0]));
        receive(output);
    }
}
