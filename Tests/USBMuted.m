// Hardware output smoke test only. Never create an input IOProc. The only
// sample value reachable by Core Audio from this harness is literal silence.
#import "../Sources/XiaoAIUSB.m"
static _Atomic unsigned long long count, clocks, drained, queued, violations;
static OSStatus silentProc(AudioDeviceID device, const AudioTimeStamp *now, const AudioBufferList *in,
                           const AudioTimeStamp *it, AudioBufferList *out, const AudioTimeStamp *ot,
                           void *ref) {
    if (device != output || !out) return noErr;
    // Exercise the real ring and rendering callback at zero gain. Erase
    // the output a second time before returning it to the device.
    unsigned before=speaker.read;
    audioProc(device,now,NULL,NULL,out,ot,&speaker);
    atomic_fetch_add(&drained,(unsigned)(speaker.read-before));
    unsigned size=0;
    for (unsigned i=0;i<out->mNumberBuffers;i++) {
        AudioBuffer b = out->mBuffers[i];
        if (b.mData) {
            const float *samples=(const float *)b.mData;
            for(unsigned j=0;j<b.mDataByteSize/sizeof(float);j++)
                if(samples[j]!=0.0f) atomic_fetch_add(&violations,1);
            memset(b.mData,0,b.mDataByteSize);
            size+=b.mDataByteSize;
        }
    }
    atomic_fetch_add(&count,size / 8);
    atomic_fetch_add(&clocks,1);
    return noErr;
}
int silent_start(void) {
    if (speakerIO || micIO || findDevice(&input,&output)) return -1;
    if (number(output,kAudioDevicePropertyDeviceIsRunningSomewhere,G) ||
        number(input,kAudioDevicePropertyDeviceIsRunningSomewhere,G)) return -2;
    gain=0.0f;
    if (AudioDeviceCreateIOProcID(output,silentProc,NULL,&speakerIO)!=noErr) return -3;
    if (AudioDeviceStart(output,speakerIO)!=noErr) {
        mb_flush();
        return -4;
    }
    return 0;
}
int silent_status(void) {
    AudioDeviceID i,o;
    if (micIO || !speakerIO || findDevice(&i,&o) || i!=input || o!=output) return -1;
    return number(input,kAudioDevicePropertyDeviceIsRunningSomewhere,G) ? -2 : 0;
}
unsigned long long silent_frames(void) { return count; }
unsigned long long silent_callbacks(void) { return clocks; }
int silent_write(const int16_t *src,int n) {
    if (!speakerIO || micIO || gain!=0.0f || invalid) return -5;
    int r=enqueuePlayback(src,n);
    if (r>0) atomic_fetch_add(&queued,(unsigned)r);
    return r;
}
unsigned long long silent_drained(void) { return drained; }
unsigned long long silent_queued(void) { return queued; }
unsigned long long silent_violations(void) { return violations; }
void silent_clear(void) { atomic_store_explicit(&speaker.read,speaker.write,memory_order_release); }
void silent_stop(void) { mb_flush(); }
