/* Optional RC6 two-token decoder. The peer sends only pronunciation IDs.
 * Vocabulary, all weights and both priority phrases stay local. */
#ifndef OPENSPEAKER_ALIAS_DECODER
#define OPENSPEAKER_ALIAS_DECODER

extern const float os_alias_weights[];
enum { ALIAS_COUNT = 4, ALIAS_BYTES = 1 + ALIAS_COUNT * (1 + 2 * MAX_TOKENS) };

static void project(int a, int b, float *out) {
    const float *embedding = os_alias_weights;
    const float *kernel = embedding + VOCAB * CONTEXT;
    const float *matrix = kernel + CONTEXT * 8;
    const float *bias = matrix + CONTEXT * CONTEXT;
    float h[CONTEXT];
    for (int k = 0; k < CONTEXT; k++) {
        int group = k & ~3;
        float x = 0;
        for (int i = 0; i < 4; i++) {
            int j = group + i;
            if (a >= 0)
                x += embedding[a * CONTEXT + j] * kernel[k * 8 + i * 2];
            x += embedding[b * CONTEXT + j] * kernel[k * 8 + i * 2 + 1];
        }
        h[k] = x > 0 ? x : 0;
    }
    for (int k = 0; k < CONTEXT; k++) {
        float v = bias[k];
        for (int i = 0; i < CONTEXT; i++)
            v += matrix[k * CONTEXT + i] * h[i];
        out[k] = v;
    }
}
static int add_pair(int a, int b, int *size) {
    if (a < -1 || a >= VOCAB || b < 0 || b >= VOCAB)
        return 0;
    if (by_pair[a + 1][b] >= 0)
        return 1;
    if (*size >= MAX_PAIRS)
        return 0;
    by_pair[a + 1][b] = (*size)++;
    return 1;
}
static int custom_profile(FILE *input) {
    uint8_t msg[ALIAS_BYTES];
    if (fread(msg, 1, sizeof(msg), input) != sizeof(msg) || !msg[0] || msg[0] > ALIAS_COUNT)
        return 0;
    nwords = msg[0] + 2;
    for (int i = 0; i < ALIAS_COUNT; i++) {
        const uint8_t *row = msg + 1 + i * 65;
        unsigned len = row[0];
        if (i >= msg[0]) {
            for (int j = 0; j < 65; j++)
                if (row[j])
                    return 0;
            continue;
        }
        if (len < 2 || len > MAX_TOKENS)
            return 0;
        words[i].flag = WAKE;
        words[i].count = (int)len;
        for (unsigned j = 0; j < MAX_TOKENS; j++) {
            unsigned t = row[j * 2 + 1] + 256u * row[j * 2 + 2];
            if (j < len) {
                if (t < 3 || t >= VOCAB)
                    return 0;
                words[i].token[j] = (uint16_t)t;
            } else if (t)
                return 0;
        }
    }
    Phrase *end = words + msg[0], *native = end + 1;
    end->flag = END;
    end->count = sizeof(exit_word) / 2;
    memcpy(end->token, exit_word, sizeof(exit_word));
    native->flag = NATIVE;
    native->count = sizeof(native_word) / 2;
    memcpy(native->token, native_word, sizeof(native_word));
    if (!phrases_ok())
        return 0;
    memset(by_pair, -1, sizeof(by_pair));
    int count = 0;
    if (!add_pair(-1, 0, &count))
        return 0;
    for (int i = 0; i < nwords; i++) {
        Phrase *w = words + i;
        if (!add_pair(0, w->token[0], &count))
            return 0;
        for (int j = 0; j < w->count; j++) {
            if (j + 1 < w->count && !add_pair(w->token[j], w->token[j + 1], &count))
                return 0;
            for (int k = 0; k < nwords; k++)
                if (!add_pair(w->token[j], words[k].token[0], &count))
                    return 0;
        }
    }
    history = calloc((size_t)count * CONTEXT, sizeof(float));
    if (!history)
        return 0;
    for (int a = -1; a < VOCAB; a++)
        for (int b = 0; b < VOCAB; b++) {
            int index = by_pair[a + 1][b];
            if (index >= 0)
                project(a, b, history + index * CONTEXT);
        }
    return 1;
}
#endif
