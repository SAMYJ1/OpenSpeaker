#pragma once
#include <stdint.h>
const char *mb_device(void);
int mb_open(void);
int mb_ready(void);
enum { MB_MUTED = 1, MB_DIGITAL_ZERO = 2, MB_NO_SIGNAL = 3 };
int mb_block_reason(void);
int mb_input_status(void);
int mb_input_active(void);
void mb_discard_input(void);
int mb_read(int16_t *dest, int samples);
int mb_write(const int16_t *src, int samples);
int mb_pending(void);
void mb_flush(void);
void mb_close(void);
void mb_gain(float v);
