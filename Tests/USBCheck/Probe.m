// Local, bounded, explicitly started diagnostics. Levels for both channels,
// no recording, network, system volume changes or default-device fallback.
#import "../../Sources/XiaoAIUSB.m"
#import "Probe.h"
typedef struct MBDetector MBDetector;
extern MBDetector *mb_detector_new(const char *, const char *, float, float);
extern void mb_detector_free(MBDetector *);
extern int mb_detect(MBDetector *, const int16_t *, int, int);

static MBDetector *kw;
static _Atomic unsigned long long frames, nzL, nzR, duplex, zeroFrames, faults;
static _Atomic unsigned peak, meter;
static _Atomic int playing, mode;
static int halMute = -1;
static _Atomic unsigned native;
static unsigned wake, sent, rendered, queued;
int probe_initial_mute(void) {
    AudioDeviceID di, do_;
    if (findDevice(&di, &do_))
        return -1;
    return readMute(di);
}
static OSStatus probeMic(AudioDeviceID d, const AudioTimeStamp *now, const AudioBufferList *in,
                         const AudioTimeStamp *it, AudioBufferList *out, const AudioTimeStamp *ot,
                         void *ref) {
    if (d != input || !in || !in->mNumberBuffers) {
        faults++;
        return noErr;
    }
    const AudioBuffer *a = in->mBuffers;
    if (!a->mData) {
        faults++;
        return noErr;
    }
    unsigned stride = a->mNumberChannels, n = 0;
    const float *l = a->mData, *r = NULL;
    if (in->mNumberBuffers == 1 && stride == 2) {
        n = a->mDataByteSize / 8;
        r = l + 1;
    } else if (in->mNumberBuffers == 2 && stride == 1 && a[1].mNumberChannels == 1 && a[1].mData) {
        n = MIN(a[0].mDataByteSize, a[1].mDataByteSize) / 4;
        r = a[1].mData;
    } else {
        faults++;
        return noErr;
    }
    if (!n || n > 8192) {
        faults++;
        return noErr;
    }
    unsigned mx = 0, L = 0, R = 0;
    for (unsigned j = 0; j < n; j++) {
        float x = l[j * stride], y = r[j * stride];
        if (!isfinite(x) || !isfinite(y)) {
            faults++;
            continue;
        }
        if (x != 0)
            L++;
        if (y != 0)
            R++;
        unsigned a = (unsigned)(fminf(1, fmaxf(fabsf(x), fabsf(y))) * 32768.0f);
        if (a > mx)
            mx = a;
    }
    if (mx > peak)
        peak = mx;
    if (mx > meter)
        meter = mx;
    frames += n;
    nzL += L;
    nzR += R;
    if (L || R)
        zeroFrames = 0;
    else
        zeroFrames += n;
    if (playing)
        duplex += n;
    // In both meter-only phases, discard samples right here.
    if (mode >= 3 && !native)
        return audioProc(d, now, in, it, out, ot, &mic);
    return noErr;
}
int probe_open(void) {
    return micIO != NULL;
}
int probe_signal(void) {
    return mb_input_active();
}
int probe_online(void) {
    AudioDeviceID di, do_;
    return findDevice(&di, &do_) == 0;
}
void probe_stop(void) {
    playing = 0;
    if (sent && !native)
        rendered = sent - MIN((unsigned)mb_pending(), sent);
    mb_close();
    if (kw)
        mb_detector_free(kw);
    kw = NULL;
    mode = 0;
}
int probe_begin(int step, const char *folder, const char *phrases) {
    if (step < 1 || step > 4 || micIO)
        return -1;
    if (findDevice(&input, &output) != 0)
        return -2;
    if (number(input, kAudioDevicePropertyDeviceIsRunningSomewhere, G) ||
        number(output, kAudioDevicePropertyDeviceIsRunningSomewhere, G))
        return -3;
    frames = nzL = nzR = duplex = zeroFrames = faults = 0;
    meter = peak = playing = invalid = 0;
    native = wake = rendered = queued = sent = 0;
    mode = step;
    halMute = readMute(input);
    if (step >= 3) {
        if (halMute != 0) {
            probe_stop();
            return -5;
        }
        watching = input;
        if (AudioObjectAddPropertyListener(input, &muteAddress, muteChanged, NULL) != noErr) {
            watching = 0;
            probe_stop();
            return -8;
        }
        if (mb_input_status()) {
            probe_stop();
            return -5;
        }
        kw = mb_detector_new(folder, phrases, 1.65f, .26f);
        if (!kw) {
            probe_stop();
            return -4;
        }
    }
    mb_gain(.27f);
    if (AudioDeviceCreateIOProcID(input, probeMic, NULL, &micIO) != 0 ||
        AudioDeviceStart(input, micIO) != 0) {
        probe_stop();
        return -7;
    }
    return 0;
}
OSProbeStats probe_stats(void) {
    uint32_t played =
        sent && !native && micIO ? sent - MIN(sent, (unsigned)mb_pending()) : rendered;
    return (OSProbeStats){
        frames, nzL,  nzR,    duplex, zeroFrames, faults, peak, atomic_exchange(&meter, 0),
        native, wake, played, queued, halMute};
}
int probe_tick(void) {
    if (!micIO || invalid || faults)
        return -1;
    halMute = readMute(input);
    if (mode < 3 || !kw)
        return 0;
    if (halMute != 0 || mb_block_reason())
        return -5;
    int16_t pcm[320];
    int result = 0;
    for (int i = 0; i < 10; i++) {
        int n = mb_read(pcm, 320);
        if (n == 0)
            break;
        if (n < 0)
            return mb_block_reason() ? -5 : -1;
        int hit = mb_detect(kw, pcm, n, 2);
        if (hit < 0)
            return -1;
        if (hit & 8) {
            native = 1;
            queued = mb_pending();
            rendered = sent - MIN(sent, queued);
            playing = 0;
            mb_flush();
            return 8;
        }
        if (hit & 4)
            return 4;
        if (!wake && (hit & 2)) {
            wake = 1;
            result = 2;
        }
    }
    return result;
}
int probe_output(const int16_t *data, int len) {
    if (!micIO || native || mode < 3 || !wake || len < 1 || len > 4800)
        return -1;
    if (halMute != 0 || mb_block_reason())
        return -5;
    if (mb_pending() > 4800)
        return 0;
    int n = mb_write(data, len);
    if (n > 0) {
        sent += n;
        playing = 1;
    }
    return mb_block_reason() ? -5 : n;
}
int probe_selftest(void) {
    if (micIO || speakerIO)
        return -1;
    struct {
        UInt32 count;
        AudioBuffer buf;
    } b;
    float scratch[8] = {0, .15f, 0, 0, 0, .2f, 0, 0};
    b.count = 1;
    b.buf = (AudioBuffer){2, sizeof(scratch), scratch};
    mode = 2;
    probeMic(input, NULL, (AudioBufferList *)&b, NULL, NULL, NULL, NULL);
    int good = frames == 4 && nzL == 0 && nzR == 2 && peak > 5000 && mic.write == 0;
    memset(scratch, 0, sizeof(scratch));
    probeMic(input, NULL, (AudioBufferList *)&b, NULL, NULL, NULL, NULL);
    return good && zeroFrames == 4 && mic.write == 0 ? 0 : -2;
}
