// A single IN-only FunctionFS interface for the OH2P lab. No network,
// generic file reads, audio, host commands, gadget detach or UDC writes.
#define _GNU_SOURCE
#include "checkpoint.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/usb/functionfs.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <sys/vfs.h>
#include <unistd.h>

#define RAM "/tmp/openspeaker-boot"
#define EVENTS RAM "/events"
#define EP RAM "/usb"
#define CFG "/sys/kernel/config/usb_gadget/amlogic"
#define AUDIO CFG "/configs/amlogic.1/uac2.uac"
#define EXTRA CFG "/configs/amlogic.1/ffs.osdiag"
#define FUNC CFG "/functions/ffs.osdiag"
#define PERMIT "/opt/openspeaker/trial/permit.json"
#define SECONDS 360
#define CAP 64

static int64_t uptime_s(void) {
  struct sysinfo info;
  return sysinfo(&info) == 0 ? info.uptime : -1;
}

static void put32(unsigned char *p, uint32_t x) {
  for (int i = 0; i < 4; i++)
    p[i] = (unsigned char)(x >> (8 * i));
}
static uint32_t checksum(const unsigned char *p, size_t n) {
  uint32_t crc = ~0u;
  while (n--) {
    crc ^= *p++;
    for (int bit = 0; bit < 8; bit++)
      crc = (crc >> 1) ^ ((0u - (crc & 1u)) & 0xedb88320u);
  }
  return ~crc;
}

static bool regular(const char *p, mode_t mask) {
  struct stat s;
  return !lstat(p, &s) && S_ISREG(s.st_mode) && s.st_uid == 0 &&
         !(s.st_mode & mask) && s.st_nlink == 1;
}

static bool private_ram(void) {
  struct stat st;
  struct statfs fs;
  return !lstat(RAM, &st) && S_ISDIR(st.st_mode) && st.st_uid == 0 &&
         !(st.st_mode & 077) && !statfs(RAM, &fs) &&
         (fs.f_type == 0x01021994 || (unsigned long)fs.f_type == 0x858458f6ul);
}

static bool record(uint8_t id) {
  if (!private_ram() || !regular(EVENTS, 077))
    return false;
  int fd =
      open(EVENTS, O_WRONLY | O_CLOEXEC | O_APPEND | O_NOFOLLOW | O_NONBLOCK);
  int64_t s = uptime_s();
  struct stat st;
  if (fd < 0)
    return false;
  bool ok = s >= 0 && s <= 65535 && !fstat(fd, &st) && st.st_size < 3 * CAP;
  if (ok) {
    unsigned char r[3] = {(unsigned char)s, (unsigned char)(s >> 8), id};
    ok = write(fd, r, sizeof(r)) == sizeof(r);
  }
  close(fd);
  return ok;
}

static bool equals(const char *p, const char *s) {
  int f = open(p, O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
  if (f < 0)
    return false;
  char b[80];
  ssize_t n = read(f, b, sizeof(b));
  close(f);
  if (n < 0 || n >= (ssize_t)sizeof(b))
    return false;
  if (n && b[n - 1] == '\n')
    n--;
  b[n] = 0;
  return !strcmp(b, s);
}

static bool linked(const char *alias, const char *target) {
  struct stat a, b, s;
  return !lstat(alias, &s) && S_ISLNK(s.st_mode) && !stat(alias, &a) &&
         !stat(target, &b) && a.st_dev == b.st_dev && a.st_ino == b.st_ino;
}

static bool unbound_audio(void) {
  return equals(CFG "/UDC", "") && equals(CFG "/idVendor", "0x2717") &&
         equals(CFG "/idProduct", "0xd002") &&
         linked(AUDIO, CFG "/functions/uac2.uac");
}

static bool known(unsigned char v) {
  // Codes are one byte. The independent history limit is still 64 rows.
  return v >= 1 && v <= 150;
}

// One 64-byte page holds 16 three-byte events. A reader that arrives late
// gets the whole bounded history through cyclic pages. No arbitrary strings.
static int page(unsigned char *msg, unsigned cursor) {
  unsigned char rows[CAP * 3];
  if (!private_ram() || !regular(EVENTS, 077))
    return -1;
  int fd = open(EVENTS, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0)
    return -1;
  ssize_t n = read(fd, rows, sizeof(rows));
  close(fd);
  int64_t now = uptime_s();
  if (n <= 0 || n % 3 || now < 0 || now > 65535)
    return -1;
  unsigned total = (unsigned)n / 3;
  unsigned off = cursor < total ? cursor : 0;
  unsigned count = total - off > 16 ? 16 : total - off;
  for (unsigned i = 0; i < total; i++) {
    unsigned t = rows[i * 3] + 256u * rows[i * 3 + 1];
    if (!known(rows[i * 3 + 2]) || t > (unsigned)now)
      return -1;
  }
  memset(msg, 0, 64);
  memcpy(msg, "OSB2", 4);
  msg[4] = 2;
  msg[5] = (unsigned char)off;
  msg[6] = (unsigned char)count;
  msg[7] = (unsigned char)total;
  put32(msg + 8, (uint32_t)now);
  memcpy(msg + 12, rows + 3 * off, 3 * count);
  put32(msg + 60, checksum(msg, 60));
  return off + count >= total ? 0 : (int)(off + count);
}

static void interrupt_write(int sig) { (void)sig; }

static void serve(int ctrl, int tx, int64_t start) {
  struct sigaction sa = {0};
  sa.sa_handler = interrupt_write;
  sigemptyset(&sa.sa_mask);
  if (sigaction(SIGALRM, &sa, NULL))
    return;
  bool active = false, bound = false, expired = false;
  unsigned cursor = 0;
  struct pollfd pfd = {ctrl, POLLIN, 0};
  for (;;) {
    int64_t now = uptime_s();
    if (!expired && (now < start || now - start >= SECONDS)) {
      expired = true;
      // Some controllers have a local FIFO even when no process is
      // reading. The viewer independently requires fresh advancing frames.
      if (active)
        (void)ioctl(tx, FUNCTIONFS_FIFO_FLUSH);
    }
    if (!bound && (now - start >= 20 || access(RAM "/cancel", F_OK) == 0))
      break;
    int r = poll(&pfd, 1, !bound ? 180 : (expired || !active ? -1 : 400));
    if (r < 0) {
      if (errno == EINTR)
        continue;
      break;
    }
    if (pfd.revents & (POLLHUP | POLLERR | POLLNVAL))
      break;
    if (r > 0) {
      // FunctionFS event layout is fixed by the kernel UAPI. Only
      // lifecycle events are consumed. No USB OUT endpoint exists.
      unsigned char e[12];
      ssize_t n = read(ctrl, e, sizeof(e));
      if (n < 0 && (errno == EINTR || errno == EAGAIN))
        continue;
      if (n != sizeof(e))
        break;
      switch (e[8]) {
      case 0:
        bound = true;
        break;
      case 1:
        if (access(RAM "/cancel", F_OK) == 0)
          return;
        bound = false;
        active = false;
        break;
      case 2:
        active = true;
        cursor = 0;
        break;
      case 3:
        active = false;
        break;
      // Reject unsupported interface control transfers by using
      // the opposite data direction as specified by FunctionFS.
      case 4: {
        unsigned char unused = 0;
        if (e[0] & 0x80) {
          ssize_t ignored = read(ctrl, &unused, 1);
          (void)ignored;
        } else {
          ssize_t ignored = write(ctrl, &unused, 0);
          (void)ignored;
        }
        break;
      }
      default:
        break;
      }
      continue;
    }
    if (!active || expired || uptime_s() - start >= SECONDS)
      continue;
    unsigned char data[OSB_REPORT_SIZE];
    int next = page(data, cursor);
    if (next < 0)
      continue;
    alarm(1);
    ssize_t n = write(tx, data, sizeof(data));
    int err = errno;
    alarm(0);
    if (n == (ssize_t)sizeof(data))
      cursor = (unsigned)next;
    else if (n < 0 && (err == ESHUTDOWN || err == ENODEV))
      active = false;
  }
}

static int prepare(void) {
  // clang-format off
  static const unsigned char descriptors[] = {
    3,0,0,0, 52,0,0,0, 3,0,0,0, 2,0,0,0, 2,0,0,0,
    9,4,0,0,1,OSB_CLASS,OSB_SUBCLASS,OSB_PROTOCOL,1, 7,5,0x81,2,64,0,0,
    9,4,0,0,1,OSB_CLASS,OSB_SUBCLASS,OSB_PROTOCOL,1, 7,5,0x81,2,0,2,0
  };
  // clang-format on
  static const unsigned char label[] = "OpenSpeaker Status";
  unsigned char strings[18 + sizeof(label)] = {0};
  put32(strings, 2);
  put32(strings + 4, sizeof(strings));
  put32(strings + 8, 1);
  put32(strings + 12, 1);
  strings[16] = 9;
  strings[17] = 4;
  memcpy(strings + 18, label, sizeof(label));
  int64_t start = uptime_s();
  if (start < 0 || start > 600 || !regular(PERMIT, 077) || !unbound_audio())
    return 2;
  struct statfs fs;
  if (statfs("/tmp", &fs) ||
      (fs.f_type != 0x01021994 && (unsigned long)fs.f_type != 0x858458f6ul))
    return 3;
  if (mkdir(RAM, 0700) || !private_ram())
    return 3;
  int fd = open(EVENTS, O_CREAT | O_EXCL | O_CLOEXEC | O_WRONLY, 0600);
  if (fd < 0)
    return 3;
  close(fd);
  if (mkdir(EP, 0700) || mkdir(FUNC, 0700))
    return 4;
  bool mounted = false, added = false;
  int ctrl = -1, tx = -1;
  if (mount("osdiag", EP, "functionfs", MS_NOEXEC | MS_NOSUID | MS_NODEV,
            "no_disconnect=1"))
    goto failed;
  mounted = true;
  ctrl = open(EP "/ep0", O_CLOEXEC | O_RDWR);
  if (ctrl < 0 ||
      write(ctrl, descriptors, sizeof(descriptors)) != sizeof(descriptors) ||
      write(ctrl, strings, sizeof(strings)) != sizeof(strings))
    goto failed;
  tx = open(EP "/ep1", O_CLOEXEC | O_WRONLY | O_NONBLOCK);
  if (tx < 0 || !record(1) || !unbound_audio() || symlink(FUNC, EXTRA))
    goto failed;
  added = true;
  pid_t pid = fork();
  if (pid < 0)
    goto failed;
  if (pid == 0) {
    (void)setsid();
    serve(ctrl, tx, start);
    close(tx);
    close(ctrl);
    if (access(RAM "/cancel", F_OK) == 0) {
      (void)umount(EP);
      (void)rmdir(FUNC);
    }
    _exit(0);
  }
  return 0;
failed:
  if (added && unbound_audio() && linked(EXTRA, FUNC))
    (void)unlink(EXTRA);
  if (tx >= 0)
    close(tx);
  if (ctrl >= 0)
    close(ctrl);
  if (mounted)
    (void)umount(EP);
  (void)rmdir(FUNC);
  return 5;
}

static int rollback(void) {
  if (!private_ram() || !unbound_audio() || !linked(EXTRA, FUNC) ||
      unlink(EXTRA))
    return 6;
  int fd = open(RAM "/cancel", O_CLOEXEC | O_CREAT | O_EXCL | O_WRONLY, 0600);
  if (fd < 0)
    return 6;
  close(fd);
  // Closing FunctionFS can still release the gadget after the symlink has
  // gone. Let the child finish teardown before the audio-only retry.
  for (unsigned i = 0; i < 100; i++) {
    if (access(FUNC, F_OK) < 0 && errno == ENOENT && unbound_audio())
      return 0;
    usleep(20000);
  }
  return 6;
}

int main(int argc, char **argv) {
  umask(077);
  if (geteuid() != 0 || argc != 2)
    return 1;
  if (!strcmp(argv[1], "--prepare"))
    return prepare();
  if (!strcmp(argv[1], "--rollback"))
    return rollback();
  if (!strcmp(argv[1], "--service"))
    return record(2) ? 0 : 7;
  return 1;
}
