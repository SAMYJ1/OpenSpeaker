#ifndef OPENSPEAKER_NEURAL_H
#define OPENSPEAKER_NEURAL_H

/* Single stream. All memory and tensor dimensions are fixed when built. */
void neural_clear(void);
void neural_chunk(const float *features, float *output); /* 29 x 80 -> 4 x 320 */
void neural_join(const float *encoded, const float *history, float *scores);
#endif
