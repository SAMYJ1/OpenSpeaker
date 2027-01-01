#ifndef OPENSPEAKER_FRONTEND_H
#define OPENSPEAKER_FRONTEND_H
#include <stdint.h>
void frontend_init(void);
void frontend_reset(void);
/* Each callback receives four consecutive frames with 320 channels. */
void frontend_feed(const int16_t pcm[320], void (*receive)(const float *encoded));
#endif
