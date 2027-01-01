#include "../read_usb.c"
#include <assert.h>
#include <stdio.h>
int main(void) {
  struct libusb_config_descriptor cfg = {0};
  struct libusb_interface interfaces[4] = {0};
  struct libusb_interface_descriptor alt[4] = {0};
  struct libusb_endpoint_descriptor ep = {0};
  cfg.bNumInterfaces = 4;
  cfg.interface = interfaces;
  for (int i = 0; i < 4; i++) {
    interfaces[i].altsetting = &alt[i];
    interfaces[i].num_altsetting = 1;
    alt[i].bInterfaceClass = 1;
    alt[i].bInterfaceNumber = (uint8_t)i;
    alt[i].bInterfaceSubClass = i == 0 ? 1 : 2;
  }
  alt[3].bInterfaceClass = OSB_CLASS;
  alt[3].bInterfaceSubClass = OSB_SUBCLASS;
  alt[3].bInterfaceProtocol = OSB_PROTOCOL;
  alt[3].bNumEndpoints = 1;
  alt[3].endpoint = &ep;
  ep.bmAttributes = 2;
  ep.bEndpointAddress = 0x83;
  ep.wMaxPacketSize = 512;
  int i = -1, sz = 0;
  uint8_t addr = 0;
#define ACCEPT() layout(&cfg, &i, &addr, &sz)
  assert(ACCEPT() && i == 3 && sz == 512 && addr == 0x83);
  ep.wMaxPacketSize = 64;
  assert(ACCEPT());
  ep.wMaxPacketSize = 1024;
  assert(!ACCEPT());
  ep.wMaxPacketSize = 512;
  ep.bmAttributes = 1;
  assert(!ACCEPT());
  ep.bmAttributes = 2;
  ep.bEndpointAddress = 3;
  assert(!ACCEPT());
  ep.bEndpointAddress = 0x83;
  alt[3].bNumEndpoints = 2;
  assert(!ACCEPT());
  alt[3].bNumEndpoints = 1;
  alt[3].bInterfaceSubClass = 0x42;
  assert(!ACCEPT());
  alt[3].bInterfaceSubClass = OSB_SUBCLASS;
  alt[3].bInterfaceNumber = 0;
  assert(!ACCEPT());
  alt[3].bInterfaceNumber = 3;
  alt[0].bInterfaceClass = 3;
  assert(!ACCEPT());
  alt[0].bInterfaceClass = 1;
  cfg.bNumInterfaces = 3;
  assert(!ACCEPT());
  puts("PASS: dedicated IN only, two packet sizes, rejects audio-only, OUT, "
       "isochronous and unrelated interfaces");
}
