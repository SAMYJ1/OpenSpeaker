#import "XiaoAIUSB.m"
int live_device_status(void) {
    AudioDeviceID l, r;
    if (findDevice(&l, &r))
        return -1;
    if (number(l, kAudioDevicePropertyDeviceIsRunningSomewhere, G) ||
        number(r, kAudioDevicePropertyDeviceIsRunningSomewhere, G))
        return -2;
    if (readMute(l) != 0)
        return -3;
    return 0;
}
