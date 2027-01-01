#include "sound_fixture.h"
#include <sys/wait.h>
#include <signal.h>
#include <fcntl.h>
#include <limits.h>
#include <stdatomic.h>
#include <sys/mman.h>
#include <sys/resource.h>

static int16_t speech[80000];
static int samples;
static int stimulus(snd_pcm_t *source, int *cursor) {
    int32_t frames[480 * 4];
    for (int i = 0; i < 480; i++) {
        int at = *cursor + i - 48000;
        int v = at < 0             ? 0
                : at < samples * 3 ? speech[at / 3]
                                   : (int)(4500 * sin(2 * M_PI * at / 60));
        frames[4 * i] = v * 65536;
        frames[4 * i + 1] = v * 32768;
        frames[4 * i + 2] = -v * 16384;
        frames[4 * i + 3] = 320 * 65536; /* far reference marker */
    }
    int res = snd_pcm_writei(source, frames, 480);
    if (res > 0)
        *cursor += res;
    if (res < 0 && res != -EAGAIN) {
        fprintf(stderr, "source error %d\n", res);
        return -1;
    }
    return 0;
}
/* A genuinely independent ALSA client. The primary speaker must not
 * share an event loop with a suspended or back-pressured new client. */
typedef struct {
    _Atomic unsigned running, stop, frames;
} Original;

static int run_original(Original *shared) {
    snd_pcm_t *in, *out;
    CHECK(open_raw(&in, "mico_record", 1, 1) == 0);
    CHECK(open_raw(&out, "dmixer", 0, 0) == 0);
    shared->running = 1;
    uint64_t start = ns();
    while (!shared->stop && getppid() != 1 && ns() - start < 15000000000ull) {
        int32_t samples[OS_WORDS];
        int n = snd_pcm_readi(in, samples, OS_FRAMES);
        CHECK(n >= 0 || n == -EAGAIN);
        if (n > 0)
            shared->frames += n;
        CHECK(!play(out, stock));
        usleep(1800);
    }
    snd_pcm_close(in);
    snd_pcm_close(out);
    return !shared->stop;
}

static int session(int press) {
    int to[2], from[2];
    CHECK(!pipe(to) && !pipe(from));
    pid_t child = fork();
    CHECK(child >= 0);
    if (child == 0) {
        /* Leave scheduling priority to the original player in this guest. */
        CHECK(!setpriority(PRIO_PROCESS, 0, 5));
        dup2(to[0], 0);
        dup2(from[1], 1);
        close(to[0]);
        close(to[1]);
        close(from[0]);
        close(from[1]);
        execl("./bin/edge", "edge", "-bundle", ".", "-keys", "device", "-s32x4", "-channel", "0",
              "-peer", "127.0.0.1:45917", NULL);
        _exit(100);
    }
    close(to[0]);
    close(from[1]);
    CHECK(fcntl(from[0], F_SETFL, O_NONBLOCK) == 0);
    CHECK(fcntl(to[1], F_SETFL, O_NONBLOCK) == 0);
    int limit = fcntl(to[1], F_SETPIPE_SZ, 131072);
    CHECK(limit >= OS_CAPTURE_BYTES);
    fprintf(stderr, "status pipe=%d bytes\n", limit);
    state.generation++;
    state.stock_idle = state.physical_mic_enabled = 1;
    last_ms = 0;
    snd_pcm_t *source, *sink;
    OSShared *app = os_shared_new(sample, NULL);
    Original *original =
        mmap(NULL, sizeof(*original), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    CHECK(original != MAP_FAILED);
    pid_t player = fork();
    CHECK(player >= 0);
    if (!player) {
        close(to[1]);
        close(from[0]);
        _exit(run_original(original));
    }
    uint64_t boot = ns();
    while (!original->running && ns() - boot < 2000000000ull)
        usleep(1000);
    CHECK(original->running);
    CHECK(open_raw(&source, "hw_test_in", 0, 1) == 0 && open_raw(&sink, "hw_test_out", 1, 0) == 0);
    uint64_t tok = os_shared_open(app);
    CHECK(tok);
    uint64_t begin = ns(), muted = 0;
    int nrecv = 0, tx = 0, cursor = 0, link = 1, mix_before = 0;
    unsigned before_stock = 0;
    uint8_t in[OS_CAPTURE_BYTES], out[20000];
    size_t rx = 0, unsent = 0;
    uint64_t captured = 0;
    unsigned waits = 0;
    Totals stats = {0};
    while (ns() - begin < 10000000000ull) {
        unsigned dt = (ns() - begin) / 1000000;
        CHECK(stimulus(source, &cursor) == 0);
        CHECK(!check_mix(sink, &stats, !muted, dt));
        if (muted) {
            if (dt > muted + 500)
                break;
            usleep(1500);
            continue;
        }
        if (!unsent) {
            int n = os_shared_packet(app, tok, in);
            CHECK(n >= 0);
            if (n == OS_READY) {
                CHECK(in[0] == 15);
                captured = ns();
                unsent = sizeof(in);
            }
        }
        if (unsent) {
            /* A pipe may accept less than one 15,361-byte frame. Do not
             * replay its prefix, accumulate another frame, or wait forever. */
            CHECK(ns() - captured < 40000000ull);
            CHECK(os_shared_poll(app, tok) == OS_READY);
            ssize_t sent = write(to[1], in + sizeof(in) - unsent, unsent);
            CHECK(sent > 0 || (sent < 0 && (errno == EAGAIN || errno == EINTR)));
            if (sent > 0)
                unsent -= (size_t)sent;
            if (!unsent)
                tx++;
            else
                waits++;
        }
        if (rx < sizeof(out)) {
            int r = read(from[0], out + rx, sizeof(out) - rx);
            if (!r)
                fprintf(stderr, "unexpected end of stream: tx=%d rx=%zu replies=%d dt=%u\n", tx, rx,
                        nrecv, dt);
            CHECK(r != 0 && (r > 0 || errno == EAGAIN || errno == EINTR));
            if (r > 0)
                rx += r;
        }
        int pump = os_shared_pump(app, tok);
        if (pump < 0)
            fprintf(stderr, "pump lost %d at %u, %d received\n", pump, dt, nrecv);
        CHECK(pump >= 0);
        while (rx >= 7) {
            size_t len = 7 + out[5] * 256 + out[6];
            if (rx < len)
                break;
            int rr = os_shared_output(app, tok, out, len);
            if (rr == OS_IDLE)
                break;
            CHECK(rr == OS_READY);
            if (out[0] == 'W') {
                if (!nrecv)
                    fprintf(stderr, "first reply at %ums\n", dt);
                CHECK(dt >= 1800);
                nrecv++;
            }
            memmove(out, out + len, rx - len);
            rx -= len;
        }
        if (dt > 4200 && stats.mixed >= 20 && !unsent) {
            fprintf(stderr, "Revoke at %u ms on %s. rx=%d tx=%d mixed=%d\n", dt,
                    press ? "mute" : "stock", nrecv, tx, stats.mixed);
            muted = dt;
            mix_before = stats.mixed;
            before_stock = stats.stock_only;
            state.generation++;
            if (press)
                state.physical_mic_enabled = 0;
            else
                state.stock_idle = 0;
            CHECK(os_shared_packet(app, tok, in) == OS_DENIED);
            for (size_t i = 0; i < sizeof(in); i++)
                CHECK(in[i] == 0);
            CHECK(os_shared_pump(app, tok) == OS_STALE);
            CHECK(write(to[1], in, sizeof(in)) == sizeof(in));
            close(to[1]);
            link = 0;
        }
        usleep(1800);
    }
    os_shared_free(app);
    if (link)
        close(to[1]);
    close(from[0]);
    original->stop = 1;
    int player_status;
    CHECK(waitpid(player, &player_status, 0) == player);
    CHECK(WIFEXITED(player_status) && !WEXITSTATUS(player_status));
    stats.original_samples = original->frames;
    munmap(original, sizeof(*original));
    fprintf(stderr, "partial writes or busy pipe=%u\n", waits);
    snd_pcm_close(sink);
    snd_pcm_close(source);
    int status;
    CHECK(waitpid(child, &status, 0) == child);
    printf("chain %d upstream=%d reply=%d both=%d previously_mixed=%d stock_input=%d tail_ms=%d\n",
           press, tx, nrecv, stats.mixed, mix_before, stats.original_samples,
           (int)last_ms - (int)muted);
    CHECK(WIFEXITED(status) && !WEXITSTATUS(status));
    CHECK(stats.stock_only > before_stock + 25);
    CHECK(muted && nrecv >= 8 && mix_before >= 20 && stats.original_samples > 160000 &&
          last_ms < muted + 120);
    return 0;
}
int main(void) {
    CHECK(loopback_only());
    FILE *f;
    signal(SIGPIPE, SIG_IGN);
    tones();
    f = fopen("wake.raw", "rb");
    CHECK(f);
    samples = fread(speech, 2, sizeof(speech) / 2, f);
    CHECK(samples > 16000 && feof(f));
    fclose(f);
    setvbuf(stdout, NULL, _IONBF, 0);
    CHECK(!session(0));
    CHECK(!session(1));
    puts("SHARED TRANSPORT VERIFIED");
    return 0;
}
