/* Fixed graph for the pinned single-stream model. No graph parser on the device. */
#include "neural.h"
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#if defined(__ARM_NEON) && !defined(OS_SCALAR)
#include <arm_neon.h>
#define USE_NEON 1
#endif

typedef enum {
    OP_SWOOSH,
    OP_ABS,
    OP_ADD,
    OP_CONCAT,
    OP_CONV,
    OP_COPY,
    OP_DEPTH,
    OP_EQUAL,
    OP_EXP,
    OP_GATHER,
    OP_LESSOREQUAL,
    OP_LOG,
    OP_MATMUL,
    OP_MAX,
    OP_MUL,
    OP_NEG,
    OP_QMUL,
    OP_QUANT,
    OP_REDUCEMEAN,
    OP_REDUCESUM,
    OP_RSQRT,
    OP_SIGMOID,
    OP_SOFTMAX,
    OP_SQUARE,
    OP_SUB,
    OP_TANH,
    OP_WHERE
} Op;
typedef struct {
    Op op;
    uint32_t arg[15];
} Step;
#include "graph.h"
#define LENGTH(x) (sizeof(x) / sizeof((x)[0]))
extern const unsigned char os_parameters[];
_Alignas(16) static float workspace[WORK_BYTES / 4];
_Alignas(16) static float join_work[JOIN_BYTES / 4];
_Alignas(16) static int16_t columns[CONV_WORDS], fixed_input[CONV_WORDS];

static inline const void *lookup(float *data, uint32_t ref) {
    if (ref & 0x80000000u)
        return os_parameters + (ref & 0x7fffffffu);
    return data + ref / 4;
}

/* Row-major matrices. Work along contiguous output columns, with no im2col for 1x1. */
static void gemm(float *restrict out, const float *a, const float *b, const float *bias, int rows,
                 int depth, int width) {
    for (int r = 0; r < rows; r++) {
        float *z = out + (size_t)r * width;
        const float *x = a + (size_t)r * depth;
        float initial = bias ? bias[r] : 0;
        int j = 0;
#ifdef USE_NEON
        for (; j + 16 <= width; j += 16) {
            float32x4_t c0 = vdupq_n_f32(initial), c1 = c0, c2 = c0, c3 = c0;
            for (int k = 0; k < depth; k++) {
                const float *y = b + (size_t)k * width + j;
                c0 = vmlaq_n_f32(c0, vld1q_f32(y), x[k]);
                c1 = vmlaq_n_f32(c1, vld1q_f32(y + 4), x[k]);
                c2 = vmlaq_n_f32(c2, vld1q_f32(y + 8), x[k]);
                c3 = vmlaq_n_f32(c3, vld1q_f32(y + 12), x[k]);
            }
            vst1q_f32(z + j, c0);
            vst1q_f32(z + j + 4, c1);
            vst1q_f32(z + j + 8, c2);
            vst1q_f32(z + j + 12, c3);
        }
#endif
        for (; j < width; j++) {
            float v = initial;
            for (int k = 0; k < depth; k++)
                v += x[k] * b[(size_t)k * width + j];
            z[j] = v;
        }
    }
}
static void quantize(const float *x, int n, float *out, float *scale, float *zero) {
    float lo = 0, hi = 0;
    for (int j = 0; j < n; j++) {
        if (x[j] < lo)
            lo = x[j];
        if (x[j] > hi)
            hi = x[j];
    }
    *scale = hi == lo ? 1.0f : (hi - lo) / 255.0f;
    float z = nearbyintf(-lo / *scale);
    *zero = z;
    for (int j = 0; j < n; j++) {
        float t = nearbyintf(x[j] / *scale) + z;
        out[j] = t < 0 ? 0 : t > 255 ? 255 : t;
    }
}

static void qgemm(float *restrict out, const float *a, const int8_t *b, float zero, int rows,
                  int depth, int width) {
    for (int r = 0; r < rows; r++) {
        float *z = out + (size_t)r * width;
        const float *x = a + (size_t)r * depth;
        int j = 0;
#ifdef USE_NEON
        for (; j + 16 <= width; j += 16) {
            int32x4_t c0 = vdupq_n_s32(0), c1 = c0, c2 = c0, c3 = c0;
            for (int k = 0; k < depth; k++) {
                const int8x16_t v = vld1q_s8(b + (size_t)k * width + j);
                const int16x8_t lo = vmovl_s8(vget_low_s8(v)), hi = vmovl_s8(vget_high_s8(v));
                int16_t d = (int16_t)(x[k] - zero);
                c0 = vmlal_n_s16(c0, vget_low_s16(lo), d);
                c1 = vmlal_n_s16(c1, vget_high_s16(lo), d);
                c2 = vmlal_n_s16(c2, vget_low_s16(hi), d);
                c3 = vmlal_n_s16(c3, vget_high_s16(hi), d);
            }
            vst1q_f32(z + j, vcvtq_f32_s32(c0));
            vst1q_f32(z + j + 4, vcvtq_f32_s32(c1));
            vst1q_f32(z + j + 8, vcvtq_f32_s32(c2));
            vst1q_f32(z + j + 12, vcvtq_f32_s32(c3));
        }
#endif
        for (; j < width; j++) {
            int32_t sum = 0;
            for (int k = 0; k < depth; k++)
                sum += (int)(x[k] - zero) * b[(size_t)k * width + j];
            z[j] = (float)sum;
        }
    }
}

static void iconv(float *restrict out, const float *x, const float *params, const float *bias,
                  const uint32_t *v) {
    int ic = v[4], oc = v[5], ih = v[6], iw = v[7], oh = v[8], ow = v[9], kh = v[10], kw = v[11];
    int sy = v[12], sx = v[13], pad_y = v[14] >> 8, pad_x = v[14] & 255;
    int width = oh * ow, depth = ic * kh * kw;
    const int16_t *w = (const int16_t *)(params + oc);
    float mx = 1.0e-20f;
    for (int j = 0; j < ic * ih * iw; j++) {
        float a = fabsf(x[j]);
        if (a > mx)
            mx = a;
    }
    float q = 2047.0f / mx;
    for (int j = 0; j < ic * ih * iw; j++) {
        float f = x[j] * q;
        fixed_input[j] = (int16_t)(f + (f < 0 ? -0.5f : 0.5f));
    }
    const int16_t *input = fixed_input;
    if (kh * kw > 1) {
        input = columns;
        for (int c = 0; c < ic; c++) {
            const int16_t *in = fixed_input + c * ih * iw;
            for (int ky = 0; ky < kh; ky++)
                for (int kx = 0; kx < kw; kx++) {
                    int16_t *target = columns + ((c * kh + ky) * kw + kx) * width;
                    for (int y = 0; y < oh; y++) {
                        int row = sy * y + ky - pad_y;
                        for (int j = 0; j < ow; j++) {
                            int col = j * sx + kx - pad_x;
                            target[y * ow + j] = (row >= 0 && row < ih && col >= 0 && col < iw)
                                                     ? in[row * iw + col]
                                                     : 0;
                        }
                    }
                }
        }
    }
    for (int r = 0; r < oc; r++) {
        float *z = out + r * width;
        const int16_t *a = w + r * depth;
        float scale = params[r] / q;
        int j = 0;
#ifdef USE_NEON
        float32x4_t add = vdupq_n_f32(bias[r]);
        for (; j + 16 <= width; j += 16) {
            int32x4_t t0 = vdupq_n_s32(0), t1 = t0, t2 = t0, t3 = t0;
            for (int k = 0; k < depth; k++) {
                const int16_t *b = input + k * width + j;
                int16x8_t l = vld1q_s16(b), h = vld1q_s16(b + 8);
                t0 = vmlal_n_s16(t0, vget_low_s16(l), a[k]);
                t1 = vmlal_n_s16(t1, vget_high_s16(l), a[k]);
                t2 = vmlal_n_s16(t2, vget_low_s16(h), a[k]);
                t3 = vmlal_n_s16(t3, vget_high_s16(h), a[k]);
            }
            vst1q_f32(z + j, vmlaq_n_f32(add, vcvtq_f32_s32(t0), scale));
            vst1q_f32(z + j + 4, vmlaq_n_f32(add, vcvtq_f32_s32(t1), scale));
            vst1q_f32(z + j + 8, vmlaq_n_f32(add, vcvtq_f32_s32(t2), scale));
            vst1q_f32(z + j + 12, vmlaq_n_f32(add, vcvtq_f32_s32(t3), scale));
        }
#endif
        for (; j < width; j++) {
            int32_t sum = 0;
            for (int k = 0; k < depth; k++)
                sum += a[k] * input[k * width + j];
            z[j] = bias[r] + scale * (float)sum;
        }
    }
}

static void depthwise_conv(float *restrict out, const float *x, const float *w, const float *bias,
                           const uint32_t *v) {
    int ic = v[4], ih = v[6], iw = v[7], oh = v[8], ow = v[9], kh = v[10], kw = v[11];
    int sy = v[12], sx = v[13], pad_y = v[14] >> 8, pad_x = v[14] & 255;
    for (int c = 0; c < ic; c++) {
        const float *in = x + c * ih * iw;
        for (int y = 0; y < oh; y++)
            for (int j = 0; j < ow; j++) {
                float sum = bias[c];
                for (int ky = 0; ky < kh; ky++) {
                    int row = sy * y + ky - pad_y;
                    if (row < 0 || row >= ih)
                        continue;
                    for (int kx = 0; kx < kw; kx++) {
                        int col = sx * j + kx - pad_x;
                        if (col >= 0 && col < iw)
                            sum += in[row * iw + col] * w[(c * kh + ky) * kw + kx];
                    }
                }
                out[(c * oh + y) * ow + j] = sum;
            }
    }
}
static void swoosh(float *restrict out, const float *x, unsigned count, float shift, float slope,
                   float bias, const float *table) {
    for (unsigned i = 0; i < count; i++) {
        float y = x[i] - shift;
        float pos = fabsf(y) * 128.0f;
        float correction = 0.0f;
        if (pos < 2048) {
            int ix = (int)pos;
            correction = table[ix] + (pos - ix) * (table[ix + 1] - table[ix]);
        }
        out[i] = (y > 0 ? y : 0) + correction - slope * x[i] - bias;
    }
}

static void normalized(float *out, const float *x, unsigned n) {
    float m = x[0], sum = 0;
    for (unsigned i = 1; i < n; i++)
        if (m < x[i])
            m = x[i];
    for (unsigned i = 0; i < n; i++) {
        out[i] = expf(x[i] - m);
        sum += out[i];
    }
    for (unsigned i = 0; i < n; i++)
        out[i] /= sum;
}

static void binary(Op code, const uint32_t *p, float *z, const float *x, const float *y) {
    unsigned count = p[3];
    for (unsigned i = 0; i < count; i++) {
        float a = x[p[4] == 1 ? 0 : p[4] == count ? i : (i / p[5]) % p[4]];
        float b = y[p[6] == 1 ? 0 : p[6] == count ? i : (i / p[7]) % p[6]];
        switch (code) {
        case OP_ADD:
            z[i] = a + b;
            break;
        case OP_SUB:
            z[i] = a - b;
            break;
        case OP_MUL:
            z[i] = a * b;
            break;
        case OP_MAX:
            z[i] = a > b ? a : b;
            break;
        case OP_EQUAL:
            z[i] = a == b;
            break;
        case OP_LESSOREQUAL:
            z[i] = a <= b;
            break;
        default:
            abort();
        }
    }
}

static void infer(const Step *plan, size_t length, float *data) {
    for (size_t s = 0; s < length; s++) {
        const uint32_t *p = plan[s].arg;
        float *z = data + p[0] / 4;
        const float *x = lookup(data, p[1]);
        Op code = plan[s].op;
        switch (code) {
        case OP_COPY:
            memcpy(z, x, p[2] * 4u);
            break;
        case OP_GATHER: {
            const uint32_t *index = lookup(data, p[2]);
            unsigned run = p[4];
            if (run == 1)
                for (unsigned i = 0; i < p[3]; i++)
                    z[i] = x[index[i]];
            else
                for (unsigned i = 0; i < p[3]; i++)
                    memcpy(z + i * run, x + index[i], 4u * run);
            break;
        }
        case OP_CONCAT: {
            const float *b = lookup(data, p[2]);
            for (unsigned j = 0; j < p[3]; j++) {
                float *t = z + (p[4] + p[5]) * j;
                memcpy(t, x + j * p[4], p[4] * 4);
                memcpy(t + p[4], b + j * p[5], p[5] * 4);
            }
            break;
        }
        case OP_ADD:
        case OP_SUB:
        case OP_MUL:
        case OP_MAX:
        case OP_EQUAL:
        case OP_LESSOREQUAL:
            binary(code, p, z, x, lookup(data, p[2]));
            break;
        case OP_WHERE: {
            const float *t = lookup(data, p[2]), *f = lookup(data, p[3]);
            for (unsigned i = 0; i < p[4]; i++)
                z[i] = x[i % p[5]] ? t[i % p[6]] : f[i % p[7]];
            break;
        }
        case OP_DEPTH:
            depthwise_conv(z, x, lookup(data, p[2]), lookup(data, p[3]), p);
            break;
        case OP_CONV:
            iconv(z, x, lookup(data, p[2]), lookup(data, p[3]), p);
            break;
        case OP_SWOOSH:
            swoosh(z, x, p[2], *(const float *)lookup(data, p[3]),
                   *(const float *)lookup(data, p[4]), *(const float *)lookup(data, p[5]),
                   lookup(data, p[6]));
            break;
        case OP_QUANT:
            quantize(x, p[4], z, data + p[2] / 4, data + p[3] / 4);
            break;
        case OP_QMUL: {
            const float *zp = lookup(data, p[3]);
            qgemm(z, x, lookup(data, p[2]), *zp, p[4], p[5], p[6]);
            break;
        }
        case OP_MATMUL: {
            const float *b = lookup(data, p[2]);
            for (unsigned j = 0; j < p[3]; j++)
                gemm(z + j * p[4] * p[6], x + j * p[4] * p[5], b + j * p[5] * p[6], NULL, p[4],
                     p[5], p[6]);
            break;
        }
        case OP_REDUCEMEAN:
        case OP_REDUCESUM:
            for (unsigned j = 0; j < p[2]; j++)
                for (unsigned k = 0; k < p[4]; k++) {
                    float sum = 0;
                    for (unsigned i = 0; i < p[3]; i++)
                        sum += x[(j * p[3] + i) * p[4] + k];
                    z[j * p[4] + k] = code == OP_REDUCEMEAN ? sum / p[3] : sum;
                }
            break;
        case OP_SOFTMAX:
            for (unsigned j = 0; j < p[2]; j++)
                normalized(z + j * p[3], x + j * p[3], p[3]);
            break;
        case OP_ABS:
        case OP_EXP:
        case OP_LOG:
        case OP_NEG:
        case OP_RSQRT:
        case OP_SIGMOID:
        case OP_SQUARE:
        case OP_TANH:
            for (unsigned j = 0; j < p[2]; j++) {
                float v = x[j];
                switch (code) {
                case OP_ABS:
                    z[j] = fabsf(v);
                    break;
                case OP_EXP:
                    z[j] = expf(v);
                    break;
                case OP_LOG:
                    z[j] = logf(v);
                    break;
                case OP_NEG:
                    z[j] = -v;
                    break;
                case OP_RSQRT:
                    z[j] = 1.0f / sqrtf(v);
                    break;
                case OP_SIGMOID:
                    z[j] = 1.0f / (1.0f + expf(-v));
                    break;
                case OP_SQUARE:
                    z[j] = v * v;
                    break;
                case OP_TANH:
                    z[j] = tanhf(v);
                    break;
                default:
                    abort();
                }
            }
            break;
        }
    }
}

void neural_clear(void) {
    memset(workspace, 0, sizeof(workspace));
    memset(join_work, 0, sizeof(join_work));
    memset(columns, 0, sizeof(columns));
    memset(fixed_input, 0, sizeof(fixed_input));
}
void neural_chunk(const float *features, float *output) {
    memcpy(workspace + FEATURES / 4, features, 29 * 80 * sizeof(float));
    infer(encode_plan, LENGTH(encode_plan), workspace);
    memcpy(output, workspace + EMISSIONS / 4, 4 * 320 * sizeof(float));
    for (unsigned i = 0; i < LENGTH(feedback); i++) {
        const unsigned *copy = feedback[i];
        memcpy(workspace + copy[0] / 4, workspace + copy[1] / 4, copy[2] * sizeof(float));
    }
}
void neural_join(const float *encoded, const float *history, float *scores) {
    memcpy(join_work + JOIN_ENCODER / 4, encoded, 320 * sizeof(float));
    memcpy(join_work + JOIN_DECODER / 4, history, 320 * sizeof(float));
    infer(join_plan, LENGTH(join_plan), join_work);
    memcpy(scores, join_work + JOIN_SCORES / 4, 263 * sizeof(float));
}
