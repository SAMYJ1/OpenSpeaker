// Read a single, fixed, vendor-specific IN interface. Never configure the
// device, request audio, detach a driver, reset USB or send host commands.
#include "read_usb.h"
#include "checkpoint.h"
#include <libusb.h>
#include <stdbool.h>
#include <string.h>
#ifdef __APPLE__
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#endif
#define VID 0x2717
#define PID 0xd002
static libusb_context *ctx;
static libusb_device_handle *dev;
static int iface = -1;
static uint8_t address;
static int packet_size;

#ifdef __APPLE__
static int number(io_registry_entry_t entry, CFStringRef key) {
  int value = -1;
  CFTypeRef p =
      IORegistryEntryCreateCFProperty(entry, key, kCFAllocatorDefault, 0);
  if (p) {
    if (CFGetTypeID(p) == CFNumberGetTypeID())
      CFNumberGetValue((CFNumberRef)p, kCFNumberIntType, &value);
    CFRelease(p);
  }
  return value;
}
int osb_registry(void) {
  io_iterator_t iter = 0;
  if (IOServiceGetMatchingServices(kIOMainPortDefault,
                                   IOServiceMatching("IOUSBHostDevice"),
                                   &iter) != KERN_SUCCESS)
    return 4;
  io_object_t obj;
  int matches = 0, state = 0;
  while ((obj = IOIteratorNext(iter))) {
    if (number(obj, CFSTR("idVendor")) == VID &&
        number(obj, CFSTR("idProduct")) == PID) {
      matches++;
      int a = 0, s = 0, others = 0;
      io_iterator_t ch = 0;
      if (IORegistryEntryGetChildIterator(obj, kIOServicePlane, &ch) ==
          KERN_SUCCESS) {
        io_object_t leaf;
        while ((leaf = IOIteratorNext(ch))) {
          if (IOObjectConformsTo(leaf, "IOUSBHostInterface")) {
            int cls = number(leaf, CFSTR("bInterfaceClass"));
            if (cls == 1)
              a++;
            else if (cls == OSB_CLASS &&
                     number(leaf, CFSTR("bInterfaceSubClass")) ==
                         OSB_SUBCLASS &&
                     number(leaf, CFSTR("bInterfaceProtocol")) == OSB_PROTOCOL)
              s++;
            else
              others++;
          }
          IOObjectRelease(leaf);
        }
        IOObjectRelease(ch);
      }
      state = a == 3 && others == 0 ? (s == 1 ? 2 : s == 0 ? 1 : 4) : 4;
    }
    IOObjectRelease(obj);
  }
  IOObjectRelease(iter);
  return matches > 1 ? 3 : state;
}
#endif

static bool layout(const struct libusb_config_descriptor *cfg, int *number_out,
                   uint8_t *endpoint_out, int *size_out) {
  if (!cfg || cfg->bNumInterfaces != 4 || !cfg->interface)
    return false;
  int audio = 0, stream = 0, info = 0;
  for (int i = 0; i < 4; i++) {
    const struct libusb_interface *inf = &cfg->interface[i];
    if (!inf->altsetting || inf->num_altsetting < 1)
      return false;
    const struct libusb_interface_descriptor *d = &inf->altsetting[0];
    if (d->bInterfaceNumber != i || d->bAlternateSetting != 0)
      return false;
    if (d->bInterfaceClass == 1 && i < 3) {
      for (int j = 0; j < inf->num_altsetting; j++)
        if (inf->altsetting[j].bInterfaceClass != 1 ||
            inf->altsetting[j].bInterfaceNumber != i)
          return false;
      if (d->bInterfaceSubClass == 1)
        audio++;
      else if (d->bInterfaceSubClass == 2)
        stream++;
      else
        return false;
      continue;
    }
    if (i != 3 || inf->num_altsetting != 1 || d->bInterfaceClass != OSB_CLASS ||
        d->bInterfaceSubClass != OSB_SUBCLASS ||
        d->bInterfaceProtocol != OSB_PROTOCOL || d->bNumEndpoints != 1 ||
        !d->endpoint)
      return false;
    const struct libusb_endpoint_descriptor *e = d->endpoint;
    int max = e->wMaxPacketSize;
    if ((e->bEndpointAddress & 0xf0) != LIBUSB_ENDPOINT_IN ||
        !(e->bEndpointAddress & 15) ||
        e->bmAttributes != LIBUSB_TRANSFER_TYPE_BULK ||
        (max != 64 && max != 512))
      return false;
    *number_out = d->bInterfaceNumber;
    *endpoint_out = e->bEndpointAddress;
    *size_out = max;
    info++;
  }
  return audio == 1 && stream == 2 && info == 1;
}

void osb_close(void) {
  if (dev) {
    if (iface >= 0)
      libusb_release_interface(dev, iface);
    libusb_close(dev);
    dev = NULL;
  }
  if (ctx) {
    libusb_exit(ctx);
    ctx = NULL;
  }
  iface = -1;
  address = 0;
  packet_size = 0;
}

static int begin(void) {
  int state = osb_registry();
  if (state != 2)
    return state;
  if (libusb_init(&ctx) < 0)
    return 6;
  libusb_device **list = NULL;
  ssize_t n = libusb_get_device_list(ctx, &list);
  if (n < 0) {
    osb_close();
    return 6;
  }
  int seen = 0, result = 4;
  libusb_device *candidate = NULL;
  for (ssize_t i = 0; i < n; i++) {
    struct libusb_device_descriptor d;
    if (libusb_get_device_descriptor(list[i], &d) == 0 && d.idVendor == VID &&
        d.idProduct == PID) {
      candidate = list[i];
      seen++;
    }
  }
  if (seen == 1) {
    struct libusb_config_descriptor *cfg = NULL;
    if (libusb_get_active_config_descriptor(candidate, &cfg) == 0) {
      int id = -1;
      if (layout(cfg, &id, &address, &packet_size)) {
        result = 6;
        if (libusb_open(candidate, &dev) == 0 &&
            libusb_claim_interface(dev, id) == 0) {
          iface = id;
          result = 2;
        }
      }
      libusb_free_config_descriptor(cfg);
    }
  } else
    result = seen ? 3 : 0;
  libusb_free_device_list(list, 1);
  if (result != 2)
    osb_close();
  return result;
}

int osb_next(uint8_t *packet) {
  if (!packet)
    return 8;
  if (!dev) {
    int status = begin();
    if (status != 2)
      return status;
  }
  uint8_t buf[512] = {0};
  int bytes = 0;
  int status =
      libusb_bulk_transfer(dev, address, buf, packet_size, &bytes, 1000);
  if (status == LIBUSB_ERROR_TIMEOUT && bytes == 0)
    return 5;
  if (status < 0) {
    osb_close();
    return 7;
  }
  if (bytes != OSB_REPORT_SIZE)
    return 8;
  memcpy(packet, buf, OSB_REPORT_SIZE);
  return OSB_REPORT_SIZE;
}
