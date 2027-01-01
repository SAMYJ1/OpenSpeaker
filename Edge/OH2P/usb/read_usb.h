#ifndef OPENSPEAKER_READ_USB
#define OPENSPEAKER_READ_USB
#include <stdint.h>
// 0 absent, 1 factory audio only, 2 expected diagnostic interface,
// 3 ambiguous device, 4 unreadable profile. Registry-only on macOS.
int osb_registry(void);
// 64 frame, 5 timeout, 6 refused, 7 disconnected, 8 invalid frame.
int osb_next(uint8_t *packet);
void osb_close(void);
#endif
