// OSB2 USB ABI. The host accepts only CRC-checked 64-byte frames.
// One interface, one bulk IN endpoint, no USB OUT data endpoint.
#define OSB_CLASS 0xff
#define OSB_SUBCLASS 0x53
#define OSB_PROTOCOL 0x02
#define OSB_REPORT_SIZE 64
