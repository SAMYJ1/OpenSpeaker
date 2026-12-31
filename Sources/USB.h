#pragma once
#include <stdint.h>
const char *mb_device(void);
int mb_open(void);
int mb_ready(void);
int mb_read(int16_t *dest, int samples);
int mb_write(const int16_t *src, int samples);
int mb_pending(void);
void mb_flush(void);
void mb_close(void);
void mb_gain(float v);
