// CoreAudio HAL direct IO. Does not change default devices, volume or formats.
#import <Foundation/Foundation.h>
#import <CoreAudio/CoreAudio.h>
#import <stdatomic.h>
#import <math.h>
#import "USB.h"
#define G kAudioObjectPropertyScopeGlobal
#define I kAudioObjectPropertyScopeInput
#define O kAudioObjectPropertyScopeOutput
#define BUFFER (48000 * 6)
typedef struct {
    _Atomic unsigned read, write;
    int16_t audio[BUFFER];
} Ring;
static Ring mic, speaker;
static AudioDeviceID input = 0, output = 0;
static AudioDeviceIOProcID micIO = NULL, speakerIO = NULL;
static _Atomic int invalid;
static _Atomic float gain = 0.32f;
static char label[256];
static int prop(AudioObjectID id0, UInt32 key, UInt32 scope, void *buf, UInt32 *bytes) {
    AudioObjectPropertyAddress a = {key, scope, 0};
    return AudioObjectGetPropertyData(id0, &a, 0, NULL, bytes, buf);
}
static UInt32 number(AudioObjectID dev, UInt32 key, UInt32 scope) {
    UInt32 n = 4, val = 0;
    return prop(dev, key, scope, &val, &n) ? 0 : val;
}
static NSString *nameOf(AudioObjectID dev, UInt32 key) {
    CFStringRef v = NULL;
    UInt32 n = sizeof(v);
    if (prop(dev, key, G, &v, &n) || !v)
        return @"";
    return CFBridgingRelease(v);
}
static int ids(AudioObjectID dev, UInt32 key, UInt32 scope, AudioObjectID *ids, UInt32 max) {
    UInt32 n = max * sizeof(AudioObjectID);
    return prop(dev, key, scope, ids, &n) ? -1 : (int)(n / sizeof(AudioObjectID));
}
static BOOL formatOK(AudioDeviceID dev, UInt32 scope) {
    AudioStreamID s[8];
    if (ids(dev, kAudioDevicePropertyStreams, scope, s, 8) != 1)
        return NO;
    if (ids(dev, kAudioDevicePropertyStreams, scope == I ? O : I, s, 8) != 0)
        return NO;
    if (ids(dev, kAudioDevicePropertyStreams, scope, s, 8) != 1)
        return NO;
    AudioStreamBasicDescription fmt = {0};
    UInt32 len = sizeof fmt;
    if (prop(s[0], kAudioStreamPropertyVirtualFormat, G, &fmt, &len))
        return NO;
    return fmt.mFormatID == kAudioFormatLinearPCM && (fmt.mFormatFlags & kAudioFormatFlagIsFloat) &&
           !(fmt.mFormatFlags & kAudioFormatFlagIsBigEndian) && fmt.mBitsPerChannel == 32 &&
           fmt.mSampleRate == 48000 && fmt.mChannelsPerFrame == 2;
}
static int findDevice(AudioDeviceID *in, AudioDeviceID *out) {
    @autoreleasepool {
        AudioDeviceID list[256];
        int n = ids(kAudioObjectSystemObject, kAudioHardwarePropertyDevices, G, list, 256);
        NSString *s1 = nil, *s2 = nil;
        *in = *out = 0;
        for (int i = 0; i < n; i++) {
            AudioDeviceID d = list[i];
            if (number(d, kAudioDevicePropertyTransportType, G) != kAudioDeviceTransportTypeUSB ||
                !number(d, kAudioDevicePropertyDeviceIsAlive, G))
                continue;
            NSString *s = nameOf(d, kAudioObjectPropertyName);
            if (![s hasPrefix:@"智能音箱 Pro"] || ![nameOf(d, kAudioObjectPropertyManufacturer)
                                                      isEqualToString:@"Xiaomi Corporation"])
                continue;
            if (formatOK(d, I)) {
                if (*in)
                    return -2;
                *in = d;
                s1 = s;
            }
            if (formatOK(d, O)) {
                if (*out)
                    return -2;
                *out = d;
                s2 = s;
            }
        }
        if (!*in || !*out || ![s1 isEqualToString:s2])
            return -1;
        snprintf(label, sizeof label, "%s", s1.UTF8String);
        return 0;
    }
}
static unsigned available(Ring *r) {
    unsigned start = atomic_load_explicit(&r->read, memory_order_acquire);
    return atomic_load_explicit(&r->write, memory_order_acquire) - start;
}
static OSStatus audioProc(AudioDeviceID d, const AudioTimeStamp *now, const AudioBufferList *in,
                          const AudioTimeStamp *it, AudioBufferList *out, const AudioTimeStamp *ot,
                          void *ref) {
    BOOL capture = ref == &mic;
    if (d != (capture ? input : output))
        return noErr;
    const AudioBufferList *l = capture ? in : out;
    if (!l)
        return noErr;
    if (!capture)
        for (unsigned i = 0; i < l->mNumberBuffers; i++)
            if (l->mBuffers[i].mData)
                memset(l->mBuffers[i].mData, 0, l->mBuffers[i].mDataByteSize);
    if (l->mNumberBuffers == 0)
        return noErr;
    const AudioBuffer *a = &l->mBuffers[0];
    float *left = a->mData, *right = NULL;
    if (!left)
        return noErr;
    unsigned stride = a->mNumberChannels;
    unsigned frames = 0;
    if (l->mNumberBuffers == 1 && stride == 2) {
        right = left + 1;
        frames = a->mDataByteSize / 8;
    } else if (l->mNumberBuffers == 2 && stride == 1 && l->mBuffers[1].mNumberChannels == 1) {
        right = l->mBuffers[1].mData;
        if (!right)
            return noErr;
        frames = MIN(a->mDataByteSize, l->mBuffers[1].mDataByteSize) / 4;
    } else {
        invalid = 1;
        return noErr;
    }
    Ring *r = ref;
    if (capture) {
        unsigned w = r->write;
        if (available(r) + frames > BUFFER) {
            invalid = 2;
            return noErr;
        }
        for (unsigned i = 0; i < frames; i++) {
            float s = left[i * stride];
            r->audio[(w + i) % BUFFER] =
                (int16_t)lrintf(fmaxf(-1, fminf(1, isfinite(s) ? s : 0)) * 32767.f);
        }
        atomic_store_explicit(&r->write, w + frames, memory_order_release);
    } else {
        unsigned pos = r->read, stop = r->write, cnt = MIN(stop - pos, frames);
        float scale = gain / 32768.f;
        for (unsigned i = 0; i < cnt; i++) {
            float x = r->audio[(pos + i) % BUFFER] * scale;
            left[i * stride] = x;
            right[i * stride] = x;
        }
        atomic_compare_exchange_strong(&r->read, &pos, pos + cnt);
    }
    return noErr;
}
const char *mb_device(void) {
    AudioDeviceID l, r;
    return findDevice(&l, &r) == 0 ? label : NULL;
}
int mb_ready(void) {
    if (!micIO || invalid)
        return 0;
    AudioDeviceID l, r;
    return findDevice(&l, &r) == 0 && l == input && r == output;
}
void mb_close(void) {
    if (micIO) {
        AudioDeviceStop(input, micIO);
        AudioDeviceDestroyIOProcID(input, micIO);
        micIO = NULL;
    }
    if (speakerIO) {
        AudioDeviceStop(output, speakerIO);
        AudioDeviceDestroyIOProcID(output, speakerIO);
        speakerIO = NULL;
    }
    input = output = 0;
    memset(&mic, 0, sizeof mic);
    memset(&speaker, 0, sizeof speaker);
}
int mb_open(void) {
    mb_close();
    int status = findDevice(&input, &output);
    if (status != 0)
        return status;
    invalid = 0;
    if (AudioDeviceCreateIOProcID(input, audioProc, &mic, &micIO) != 0 ||
        AudioDeviceStart(input, micIO) != 0) {
        mb_close();
        return -3;
    }
    return 0;
}
int mb_read(int16_t *dest, int n) {
    // Speech input, 48 kHz to 16 kHz. FIR stopband minimizes audible aliases.
    if (!micIO || invalid || n < 1 || n > 3200)
        return -1;
    if (available(&mic) < 3 * n + 14)
        return 0;
    static const float filt[] = {.0017f, -.0042f, -.0144f, -.0154f, .0287f,
                                 .1286f, .2332f,  .2836f,  .2332f,  .1286f,
                                 .0287f, -.0154f, -.0144f, -.0042f, .0017f};
    unsigned pos = mic.read;
    for (int i = 0; i < n; i++) {
        float sum = 0;
        for (int k = 0; k < 15; k++)
            sum += mic.audio[(pos + 3 * i + k) % BUFFER] * filt[k];
        dest[i] = (int16_t)lrintf(fminf(32767, fmaxf(-32768, sum)));
    }
    atomic_store_explicit(&mic.read, pos + 3 * n, memory_order_release);
    return n;
}
int mb_pending(void) { return MIN(available(&speaker), BUFFER); }
void mb_gain(float val) { gain = fmaxf(0, fminf(val, 0.75f)); }
void mb_flush(void) {
    if (speakerIO) {
        AudioDeviceStop(output, speakerIO);
        AudioDeviceDestroyIOProcID(output, speakerIO);
        speakerIO = NULL;
    }
    memset(&speaker, 0, sizeof speaker);
}
static int enqueuePlayback(const int16_t *src, int n) {
    if (!src || n < 1 || n > BUFFER)
        return -1;
    if (available(&speaker) + n > BUFFER)
        return -2;
    unsigned pos = speaker.write;
    for (int i = 0; i < n; i++)
        speaker.audio[(pos + i) % BUFFER] = src[i];
    atomic_store_explicit(&speaker.write, pos + n, memory_order_release);
    return n;
}
int mb_write(const int16_t *src, int n) {
    if (!micIO)
        return -1;
    int status = enqueuePlayback(src, n);
    if (status < 0)
        return status;
    if (!speakerIO) {
        if (!mb_ready() ||
            AudioDeviceCreateIOProcID(output, audioProc, &speaker, &speakerIO) != 0 ||
            AudioDeviceStart(output, speakerIO) != 0) {
            mb_flush();
            return -3;
        }
    }
    return n;
}
