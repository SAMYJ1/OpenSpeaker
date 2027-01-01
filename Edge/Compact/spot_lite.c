/* Local-only transducer keyword search. No microphone, file writes or network. */
#include "frontend.h"
#include "neural.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum {
    WAKE = 2,
    END = 4,
    NATIVE = 8,
    VOCAB = 263,
    MAX_TOKENS = 32,
    MAX_WORDS = 6,
    MAX_PAIRS = 1 + MAX_WORDS * (MAX_TOKENS + MAX_WORDS * MAX_TOKENS),
    BEAM = 4,
    CONTEXT = 320
};
static const float bonus = 1.65f, min_confidence = .26f;
typedef struct {
    uint16_t token[MAX_TOKENS];
    int count, flag;
} Phrase;
typedef struct {
    int prev, last, len, quiet, matched, kind;
    uint16_t tokens[MAX_TOKENS];
    float prob[MAX_TOKENS];
    float score;
} Hyp;
typedef struct {
    float score, prob;
    int source, token;
} Candidate;
static Phrase words[MAX_WORDS];
static int nwords;
static float *history;
static int16_t by_pair[VOCAB + 1][VOCAB];
static Hyp beam[BEAM];
static int live, decision;

/* Reserved phoneme IDs for the pinned bundle. Profiles cannot remove or
 * reclassify the original speaker's wake or the end-of-conversation signal. */
static const uint16_t native_word[] = {179, 124, 184, 140, 213, 179, 159};
static const uint16_t exit_word[] = {127, 108, 139, 215, 80, 160, 88, 150};
static int phrases_ok(void){
    for (int i = 0; i < nwords; i++)
        for (int j = 0; j < nwords; j++) {
            if (i == j)
                continue;
            Phrase *a = words + i, *b = words + j;
            if (a->count == b->count && !memcmp(a->token, b->token, a->count * 2))
                return 0;
            if (a->flag != WAKE || b->flag == WAKE)
                continue;
            if (a->count <= b->count && !memcmp(a->token, b->token, a->count * 2))
                return 0;
            for (int k = 0; k + b->count <= a->count; k++)
                if (!memcmp(a->token + k, b->token, b->count * 2))
                    return 0;
        }
    return 1;
}

#ifdef OS_VOICE_ALIASES
#include "alias_decoder.h"
#endif

static int profile(FILE *f) {
    char magic[8];
    uint16_t dims[2];
    if (fread(magic, 1, 8, f) != 8 || memcmp(magic, "OSKWS1\0\0", 8) ||
        fread(dims, sizeof(uint16_t), 2, f) != 2)
        return 0;
    nwords = dims[0];
    int pairs = dims[1], reserved = 0;
    if (nwords < 3 || nwords > MAX_WORDS || pairs < 2 || pairs > MAX_PAIRS)
        return 0;
    for (int i = 0; i < nwords; i++) {
        Phrase *w = words + i;
        w->flag = getc(f);
        w->count = getc(f);
        if (w->count < 2 || w->count > MAX_TOKENS ||
            fread(w->token, sizeof(uint16_t), w->count, f) != (size_t)w->count)
            return 0;
        for (int j = 0; j < w->count; j++)
            if (w->token[j] < 3 || w->token[j] >= VOCAB)
                return 0;
        if (w->flag == NATIVE) {
            if ((reserved & NATIVE) || 2 * w->count != (int)sizeof(native_word) ||
                memcmp(w->token, native_word, sizeof(native_word)))
                return 0;
            reserved |= NATIVE;
        } else if (w->flag == END) {
            if ((reserved & END) || 2 * w->count != (int)sizeof(exit_word) ||
                memcmp(w->token, exit_word, sizeof(exit_word)))
                return 0;
            reserved |= END;
        } else if (w->flag != WAKE)
            return 0;
    }
    if (reserved != (NATIVE | END))
        return 0;
    if (!phrases_ok())return 0;
    memset(by_pair, -1, sizeof(by_pair));
    history = calloc((size_t)pairs * CONTEXT, sizeof(float));
    if (!history)
        return 0;
    for (int i = 0; i < pairs; i++) {
        int16_t prefix[2];
        if (fread(prefix, sizeof(int16_t), 2, f) != 2)
            return 0;
        int a = prefix[0] + 1, b = prefix[1];
        if (a < 0 || a > VOCAB || b < 0 || b >= VOCAB || by_pair[a][b] >= 0)
            return 0;
        by_pair[a][b] = (int16_t)i;
        float *dest = history + i * CONTEXT;
        if (fread(dest, sizeof(float), CONTEXT, f) != CONTEXT)
            return 0;
        for (int j = 0; j < CONTEXT; j++)
            if (!isfinite(dest[j]) || fabsf(dest[j]) > 1e4f)
                return 0;
    }
    if (getc(f) != EOF || ferror(f) || by_pair[0][0] < 0)
        return 0;
    for (int i = 0; i < nwords; i++) {
        Phrase *a = &words[i];
        if (by_pair[1][a->token[0]] < 0)
            return 0;
        for (int j = 0; j < a->count; j++) {
            int p = a->token[j] + 1;
            if (j + 1 < a->count && by_pair[p][a->token[j + 1]] < 0)
                return 0;
            for (int k = 0; k < nwords; k++)
                if (by_pair[p][words[k].token[0]] < 0)
                    return 0;
        }
    }
    return 1;
}

static void reset_beam(void) {
    memset(beam, 0, sizeof(beam));
    beam[0].prev = -1;
    live = 1;
}
static void candidates(const float *x, int i, Candidate top[BEAM]) {
    float logits[VOCAB];
    const Hyp *h = beam + i;
    int pair = by_pair[h->prev + 1][h->last];
    if (pair < 0)
        exit(5);
    neural_join(x, history + pair * CONTEXT, logits);
    float hi = logits[0], sum = 0;
    for (int j = 1; j < VOCAB; j++)
        if (logits[j] > hi)
            hi = logits[j];
    for (int j = 0; j < VOCAB; j++)
        sum += expf(logits[j] - hi);
    float norm = hi + logf(sum);
    if (!isfinite(norm))
        exit(6);
    for (int t = 0; t < VOCAB; t++) {
        float logp = logits[t] - norm, v = h->score + logp;
        if (v <= top[BEAM - 1].score)
            continue;
        int k = BEAM - 1;
        while (k > 0 && v > top[k - 1].score) {
            top[k] = top[k - 1];
            k--;
        }
        top[k] = (Candidate){v, expf(logp), i, t};
    }
}
static void advance(Hyp *h, int token, float prob) {
    if (token == 0 || token == 2) {
        if (h->quiet < 10000)
            h->quiet++;
        // Expire *every* unfinished path after 14 blank frames (560 ms).
        // Otherwise two fragments separated by silence, or a low-ranked
        // prefix from an earlier utterance, could start a new call.
        if (h->len && h->quiet >= 14) {
            h->score -= bonus * (h->len + h->matched);
            h->len = h->matched = h->kind = 0;
            h->prev = -1;
            h->last = 0;
        }
        return;
    }
    h->quiet = h->matched = h->kind = 0;
    int old = h->len, best = 0;
    uint16_t seq[MAX_TOKENS + 1];
    float probs[MAX_TOKENS + 1];
    memcpy(seq, h->tokens, old * sizeof(uint16_t));
    seq[old] = (uint16_t)token;
    memcpy(probs, h->prob, old * sizeof(float));
    probs[old] = prob;
    /* Only a suffix which is still a phrase prefix can lead to a future hit.
     * Discard failed history and its accumulated bonus in the same step. */
    for (int j = 0; j < nwords; j++) {
        const Phrase *w = words + j;
        int n = old + 1 < w->count ? old + 1 : w->count;
        for (; n > 0; n--) {
            if (memcmp(seq + old + 1 - n, w->token, n * sizeof(uint16_t)))
                continue;
            if (n > best)
                best = n;
            if (n == w->count && (w->flag != WAKE || n > h->matched)) {
                h->matched = n;
                h->kind = w->flag;
            }
            break;
        }
    }
    h->score += bonus * (best - old + h->matched);
    h->len = best;
    if (best) {
        h->prev = h->last;
        h->last = token;
        memcpy(h->tokens, seq + old + 1 - best, best * sizeof(uint16_t));
        memcpy(h->prob, probs + old + 1 - best, best * sizeof(float));
    } else {
        h->prev = -1;
        h->last = 0;
    }
}

static void search_frame(const float *x) {
    Candidate top[BEAM];
    Hyp next[BEAM];
    int n = 0;
    for (int i = 0; i < BEAM; i++)
        top[i] = (Candidate){-INFINITY, 0, 0, 0};
    for (int i = 0; i < live; i++)
        candidates(x, i, top);
    for (int i = 0; i < BEAM; i++) {
        Candidate c = top[i];
        Hyp h = beam[c.source];
        h.score = c.score;
        advance(&h, c.token, c.prob);
        int j = 0;
        for (; j < n; j++) {
            Hyp *a = next + j;
            if (a->len != h.len || a->prev != h.prev ||
                memcmp(a->tokens, h.tokens, h.len * sizeof(uint16_t)))
                continue;
            float m = fmaxf(a->score, h.score);
            float combined = m + log1pf(expf(-fabsf(h.score - a->score)));
            if (h.score > a->score)
                *a = h;
            a->score = combined;
            break;
        }
        if (j == n)
            next[n++] = h;
    }
    int best = 0;
    for (int j = 1; j < n; j++)
        if (next[j].score > next[best].score)
            best = j;
    Hyp *winner = next + best;
    if (winner->matched && winner->quiet >= 2) {
        float q = 0;
        for (int j = winner->len - winner->matched; j < winner->len; j++)
            q += winner->prob[j];
        if (q >= winner->matched * min_confidence) {
            decision |= winner->kind;
            reset_beam();
            return;
        }
    }
    live = n;
    for (int i = 0; i < live; i++) {
        beam[i] = next[i];
        beam[i].score -= winner->score;
    }
}
static void decode(const float *encoded) {
    for (int i = 0; i < 4; i++)
        search_frame(encoded + CONTEXT * i);
}
int main(int argc, char **argv) {
    if (argc != 2)
        return 2;
    int loaded;
#ifdef OS_VOICE_ALIASES
    if (strcmp(argv[1], "--aliases") == 0) {
        loaded = custom_profile(stdin);
    } else
#endif
    {
        FILE *f = fopen(argv[1], "rb");
        if (!f)return 3;
        loaded = profile(f);
        fclose(f);
    }
    if (!loaded) {
        free(history);
        return 4;
    }
    frontend_init();
    reset_beam();
    if (putchar(0x41) == EOF || fflush(stdout))
        return 5;
    int op;
    int16_t pcm[320];
    while ((op = getchar()) != EOF) {
        decision = 0;
        if (op == 0) {
            frontend_reset();
            reset_beam();
        } else if (op == 1 && fread(pcm, sizeof(int16_t), 320, stdin) == 320) {
            frontend_feed(pcm, decode);
        } else
            return 7;
        if (putchar(decision) == EOF || fflush(stdout))
            return 8;
    }
    free(history);
    return ferror(stdin) ? 9 : 0;
}
