// No hardware is opened. Exercise real Core Audio callback code with fixed synthetic buffers.
#import "../Sources/XiaoAIUSB.m"
#include <assert.h>
#include <stdio.h>
static void receive(float left, float right) {
    float pcm[960];
    for (int i = 0; i < 480; i++) {
        pcm[2 * i] = left;
        pcm[2 * i + 1] = right;
    }
    AudioBufferList block = {.mNumberBuffers = 1};
    block.mBuffers[0] = (AudioBuffer){2, sizeof(pcm), pcm};
    audioProc(input, NULL, &block, NULL, NULL, NULL, &mic);
}
static void assertQuiet(void) {
    float pcm[960];
    memset(pcm, 0x45, sizeof(pcm));
    int16_t sent[480];
    for (int i = 0; i < 480; i++)
        sent[i] = 16384;
    assert(enqueuePlayback(sent, 480) == 480);
    AudioBufferList block = {.mNumberBuffers = 1};
    block.mBuffers[0] = (AudioBuffer){2, sizeof(pcm), pcm};
    audioProc(output, NULL, NULL, NULL, &block, NULL, &speaker);
    for (int i = 0; i < 960; i++)
        assert(pcm[i] == 0);
    int16_t dest[320];
    memset(dest, 1, sizeof(dest));
    assert(mb_read(dest, 320) < 0);
    for (int i = 0; i < 320; i++)
        assert(dest[i] == 0);
}
int main(void) {
    @autoreleasepool {
        mb_close();
        assert(!mb_block_reason());
        for (int i = 0; i < 149; i++)
            receive(0, 0);
        assert(!mb_input_active() && !mb_block_reason() && mic.write == 0);
        receive(0, 0);
        assert(mb_block_reason() == MB_DIGITAL_ZERO && !mb_input_active());
        mb_close();
        for (int i = 0; i < 46; i++)
            receive(0, 0);
        assert(!mb_input_active() && !mb_block_reason() && mic.write == 0);
        receive(.02f, .02f);
        assert(mb_input_active() && mic.write == 480);
        for (int i = 0; i < 24; i++)
            receive(0, 0);
        assert(!mb_block_reason());
        receive(.0001f, 0);
        for (int i = 0; i < 24; i++)
            receive(0, 0);
        assert(!mb_block_reason());
        receive(0, .12f);
        for (int i = 0; i < 24; i++)
            receive(0, 0);
        assert(!mb_block_reason());
        receive(0, 0);
        assert(mb_block_reason() == MB_DIGITAL_ZERO);
        unsigned pos = mic.write;
        receive(.7f, .7f);
        assert(mb_block_reason() == MB_DIGITAL_ZERO && mic.write == pos);
        assertQuiet();
        mb_close();
        assert(!mb_block_reason());
        receive(.2f, .1f);
        tripGate(MB_MUTED);
        tripGate(MB_DIGITAL_ZERO);
        assert(mb_block_reason() == MB_MUTED);
        assertQuiet();
        mb_close();
        receive(NAN, 0);
        assert(mb_block_reason() == MB_NO_SIGNAL);
        mb_close();
        puts("USB gate: silence, both channels, invalid signal, latch, capture and output "
             "suppression passed");
    }
}
