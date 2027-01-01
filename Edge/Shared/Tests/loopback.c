#include "sound_fixture.h"
static int permission_test(OSShared *u) {
    CHECK(!os_shared_new(NULL, NULL));
    for (int i = 1; i <= 3; i++) {
        bad = i;
        CHECK(os_shared_open(u) == 0);
    }
    bad = 0;
    unsigned *bits[] = {
        &state.physical_mic_enabled, &state.stock_idle,   &state.experimental_slot_verified,
        &state.user_enabled,         &state.volume_known, &state.shared_routes_verified};
    for (size_t i = 0; i < sizeof(bits) / sizeof(*bits); i++) {
        *bits[i] = 0;
        CHECK(os_shared_open(u) == 0);
        *bits[i] = 2;
        CHECK(os_shared_open(u) == 0);
        *bits[i] = 1;
    }
    state.gain_q15 = 32769;
    CHECK(!os_shared_open(u));
    state.gain_q15 = 32768;
    puts("gate: unknown, expired, future, muted, busy, unverified slot, disabled denied");
    return 0;
}

static int malformed(OSShared *s) {
    uint8_t malformed[][10] = {{'P'},
                               {'W', 0, 0, 0, 1, 0, 2},
                               {'W', 0, 0, 0, 0, 0, 1},
                               {'W', 0, 0, 0, 0, 0, 2},
                               {'X', 0, 0, 0, 0, 0, 2},
                               {'F', 0, 0, 0, 0, 0, 2},
                               {'W', 0, 0, 0, 0, 0, 0}};
    unsigned lengths[] = {7, 9, 8, 8, 9, 9, 7};
    for (size_t i = 0; i < sizeof(lengths) / sizeof(*lengths); i++) {
        state.generation++;
        uint64_t token = os_shared_open(s);
        CHECK(token);
        CHECK(os_shared_output(s, token, malformed[i], lengths[i]) == OS_FORMAT);
        CHECK(os_shared_poll(s, token) == OS_STALE);
    }
    state.gain_q15 = 0;
    state.generation++;
    uint64_t token = os_shared_open(s);
    CHECK(token);
    uint8_t valid[9] = {'W', 0, 0, 0, 0, 0, 2, 255, 127};
    CHECK(os_shared_output(s, token, valid, 9) == OS_READY);
    valid[4] = 1;
    CHECK(os_shared_output(s, token, valid, 9) == OS_IDLE);
    uint8_t flush[7] = {'F', 0, 0, 0, 1, 0, 0};
    CHECK(os_shared_output(s, token, flush, 7) == OS_READY);
    CHECK(os_shared_pump(s, token) == OS_READY);
    valid[4] = 2;
    CHECK(os_shared_output(s, token, valid, 9) == OS_READY);
    CHECK(os_shared_pump(s, token) == OS_READY);
    uint8_t end[7] = {'X', 0, 0, 0, 3, 0, 0};
    CHECK(os_shared_output(s, token, end, 7) == OS_READY);
    CHECK(os_shared_poll(s, token) == OS_STALE);
    state.gain_q15 = 32768;
    state.generation++;
    puts("wire: invalid type, length, sequence, stale, backpressure, flush, zero volume and close "
         "verified");
    return 0;
}
int main(void) {
    CHECK(loopback_only());
    setvbuf(stdout, NULL, _IONBF, 0);
    tones();
    snd_pcm_t *source, *sink, *native_in, *native_out;
    OSShared *app = os_shared_new(sample, NULL);
    CHECK(app && permission_test(app) == 0 && malformed(app) == 0);
    CHECK(!open_raw(&source, "hw_test_in", 0, 1));
    CHECK(!open_raw(&sink, "hw_test_out", 1, 0));
    CHECK(!open_raw(&native_in, "mico_record", 1, 1));
    CHECK(!open_raw(&native_out, "dmixer", 0, 0));
    uint64_t token = 0, old = 0;
    int32_t pcm[OS_WORDS];
    const char *names[] = {"both",          "native priority",   "resumed",
                           "physical mute", "resumed",           "stale status",
                           "resumed",       "unseen transition", "resumed"};
    uint8_t in[OS_CAPTURE_BYTES];
    uint8_t packet[7 + 960] = {'W', 0, 0, 0, 0, 3, 192};
    memcpy(packet + 7, client, sizeof(client));
    for (int stage = 0; stage < 9; stage++) {
        unsigned sequence = 0;
        last_ms = 0;
        Totals t = {0};
        int both = !(stage & 1);
        uint64_t at = ns();
        if (both) {
            bad = 0;
            state.stock_idle = state.physical_mic_enabled = 1;
            state.generation++;
            token = os_shared_open(app);
            CHECK(token && token != old);
            if (old)
                CHECK(os_shared_play(app, old, client, 480) == OS_STALE);
        } else {
            old = token;
            if (stage == 1)
                state.stock_idle = 0;
            if (stage == 3)
                state.physical_mic_enabled = 0;
            if (stage == 5)
                bad = 2;
            if (stage == 7)
                state.generation++;
            int reason = os_shared_poll(app, token);
            CHECK(reason == OS_DENIED);
            CHECK(os_shared_play(app, old, client, 480) == OS_STALE);
            memset(pcm, 0x55, sizeof(pcm));
            CHECK(os_shared_capture(app, old, pcm) == OS_STALE);
            for (int j = 0; j < OS_WORDS; j++)
                CHECK(pcm[j] == 0);
            memset(in, 0xee, sizeof(in));
            CHECK(os_shared_packet(app, old, in) == OS_STALE);
            for (int j = 0; j < OS_CAPTURE_BYTES; j++)
                CHECK(in[j] == 0);
            CHECK(os_shared_output(app, old, packet, sizeof(packet)) == OS_STALE);
            fprintf(stderr, "Own handles revoked in %llu us\n",
                    (unsigned long long)(ns() - at) / 1000);
        }
        at = ns();
        while (ns() - at < 900000000ull) {
            unsigned dt = (ns() - at) / 1000000ull;
            CHECK(play(source, source_frames) == 0);
            CHECK(original(native_in, native_out, &t.original_samples) == 0);
            if (both) {
                int read = os_shared_packet(app, token, in);
                if (read == OS_READY) {
                    CHECK(in[0] == 15);
                    memcpy(pcm, in + 1, sizeof(pcm));
                    t.custom_samples += count_good(pcm, 960);
                } else
                    CHECK(read == OS_IDLE && in[0] == 0);
                int service = os_shared_pump(app, token);
                CHECK(service >= 0);
                if (service == OS_READY) {
                    for (int k = 0; k < 4; k++)
                        packet[1 + k] = (uint8_t)(sequence >> (24 - 8 * k));
                    CHECK(os_shared_output(app, token, packet, sizeof(packet)) == OS_READY);
                    sequence++;
                }
            }
            CHECK(!check_mix(sink, dt > 320 ? &t : NULL, both, dt));
            usleep(2000);
        }
        if (!both)
            printf("last_custom_tone_ms=%u\n", last_ms);
        printf("phase=%d %s original_input=%u shared_input=%u mixed=%u only_stock=%u total=%u "
               "leaked=%u\n",
               stage, names[stage], t.original_samples, t.custom_samples, t.mixed, t.stock_only,
               t.total, t.unexpected);
        CHECK(t.total > 12 && t.original_samples > 12000);
        CHECK(!both || (t.custom_samples > 12000 && t.mixed > t.total * 8 / 10));
        CHECK(both || (!t.custom_samples && !t.unexpected && t.stock_only > t.total * 8 / 10));
    }
    os_shared_free(app);
    snd_pcm_close(native_out);
    snd_pcm_close(native_in);
    snd_pcm_close(sink);
    snd_pcm_close(source);
    puts("SHARED MIX VERIFIED");
    return 0;
}
