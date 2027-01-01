/* Supervised OH2P PCM worker. Only a private, inherited SOCK_SEQPACKET.
 * No network, settings changes, exclusive PCM, or path arguments. */
#include "dsp.h"
#include "shared_audio.h"
#include <alsa/asoundlib.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdint.h>
#include <sys/inotify.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
enum { LINK = 3, PULSE = 17, MONO = 640, PLAY = 1920, REPORT = 18 };
static uint64_t ns(void) {
  struct timespec t;
  if (clock_gettime(CLOCK_MONOTONIC, &t) != 0)
    return 0;
  return (uint64_t)t.tv_sec * 1000000000u + t.tv_nsec;
}
static int paired_parent(void) {
  int type = 0;
  socklen_t z = sizeof(type);
  if (getsockopt(LINK, SOL_SOCKET, SO_TYPE, &type, &z) ||
      type != SOCK_SEQPACKET)
    return 0;
  struct ucred p;
  z = sizeof(p);
  return !getsockopt(LINK, SOL_SOCKET, SO_PEERCRED, &p, &z) &&
         p.pid == getppid() && p.pid > 1 && p.uid == getuid();
}
struct owner {
  uint64_t sampled;
  uint32_t epoch;
  uint16_t gain;
  uint8_t mode, mic;
  int watch, why;
};
static int absent(const char *path) {
  struct stat st;
  return lstat(path, &st) < 0 && errno == ENOENT;
}
static int unchanged(struct owner *s) {
  /* The dedicated watch catches a create/delete cycle between reads. */
  union {
    struct inotify_event align;
    char buf[4096];
  } msg;
  ssize_t n = read(s->watch, msg.buf, sizeof(msg.buf));
  if (n < 0 && errno != EAGAIN)
    return 0;
  /* Never return on the first name alone: a mute and a native wake can
   * share one read, in either order. Both revoke, with distinct evidence. */
  int mic = 0, native = 0, policy = 0;
  for (ssize_t i = 0; i < n;) {
    if (n - i < (ssize_t)sizeof(struct inotify_event))
      return 0;
    const struct inotify_event *e = (const struct inotify_event *)(msg.buf + i);
    if (!e->len || e->len > (size_t)(n - i - sizeof(*e)) ||
        !memchr(e->name, 0, e->len))
      return 0;
    if (!strcmp(e->name, "mute"))
      mic = 1;
    if (!strcmp(e->name, "player_wakeup"))
      native = 1;
    if (!strcmp(e->name, "close_voice_wakeup"))
      policy = 1;
    i += sizeof(*e) + e->len;
  }
  struct stat mute;
  if (lstat("/tmp/mipns/mute", &mute) == 0)
    mic = 1;
  else if (errno != ENOENT)
    return 0;
  if (mic || native) {
    s->why = mic ? (native ? 23 : 20) : 21;
    return 0;
  }
  if (policy)
    return 0;
  return absent("/tmp/mipns/close_voice_wakeup") &&
         absent("/data/mipns/disable_voice_support");
}
static int grant(void *ptr, OSBoardState *b) {
  struct owner *s = ptr;
  uint64_t t = ns();
  if (!s->epoch || !t || t < s->sampled || t - s->sampled >= 100000000ull) {
    s->why = 22;
    return 0;
  }
  if (!unchanged(s))
    return 0;
  /* The short lease from our verified local supervisor represents
   * matched stock files, active slot, explicit owner approval, separate
   * status queries and a stable gain, never a flag supplied by a peer. */
  *b = (OSBoardState){.sampled_ns = s->sampled,
                      .generation = s->epoch,
                      .physical_mic_enabled = 1,
                      .user_enabled = 1,
                      .experimental_slot_verified = 1,
                      .stock_idle = 1,
                      .shared_routes_verified = 1,
                      .volume_known = 1,
                      .gain_q15 = s->gain};
  return 1;
}
static int renew(struct owner *s, const uint8_t *p, size_t n) {
  if (n != PULSE || p[0] != 'L')
    return 0;
  uint64_t t;
  uint32_t epoch;
  uint16_t gain;
  memcpy(&t, p + 1, 8);
  memcpy(&epoch, p + 9, 4);
  memcpy(&gain, p + 13, 2);
  if (!epoch || t <= s->sampled || gain > 32768 || p[15] < 1 || p[15] > 3 ||
      p[16] > 2)
    return 0;
  if (s->epoch && (epoch != s->epoch || gain != s->gain || p[15] != s->mode ||
                   p[16] != s->mic))
    return 0;
  s->epoch = epoch;
  s->sampled = t;
  s->gain = gain;
  s->mode = p[15];
  s->mic = p[16];
  return 1;
}
/* Join an existing stock capture, never compete for an idle endpoint.
 * Some compact kernels omit PCM procfs. Only accept an ALSA control query
 * there if the card has a single subdevice and it is already occupied. */
static int shared_owner(void) {
  int fd = open("/proc/asound/card0/pcm3c/sub0/status", O_RDONLY | O_CLOEXEC);
  if (fd >= 0) {
    char state[128] = {0};
    int n = read(fd, state, sizeof(state) - 1);
    close(fd);
    return n >= 15 && !strncmp(state, "state: RUNNING\n", 15);
  }
  if (errno != ENOENT)
    return 0;
  snd_ctl_t *ctl = NULL;
  if (snd_ctl_open(&ctl, "mico_status", SND_CTL_NONBLOCK) < 0)
    return 0;
  snd_pcm_info_t *i;
  snd_pcm_info_alloca(&i);
  snd_pcm_info_set_device(i, 3);
  snd_pcm_info_set_subdevice(i, 0);
  snd_pcm_info_set_stream(i, SND_PCM_STREAM_CAPTURE);
  int ok = snd_ctl_pcm_info(ctl, i) >= 0 &&
           snd_pcm_info_get_subdevices_count(i) == 1 &&
           snd_pcm_info_get_subdevices_avail(i) == 0;
  snd_ctl_close(ctl);
  return ok;
}
static int cycle(struct owner *s, OSShared *audio, uint64_t ticket) {
  OSDecimator fir = {0};
  uint8_t report[REPORT + MONO] = {0}, in[PLAY + 7], pending[6][PLAY + 7];
  unsigned head = 0, count = 0;
  uint32_t seq = 0;
  uint64_t last = ns();
  int playing = 0;
  while (1) {
    struct pollfd p[2] = {{.fd = LINK, .events = POLLIN},
                          {.fd = s->watch, .events = POLLIN}};
    if (poll(p, 2, 3) < 0 || p[0].revents & (POLLHUP | POLLERR | POLLNVAL) ||
        p[1].revents & (POLLHUP | POLLERR | POLLNVAL))
      return 14;
    for (unsigned i = 0; i < 12; i++) {
      ssize_t n = recv(LINK, in, sizeof(in), MSG_DONTWAIT | MSG_TRUNC);
      if (n < 0 && errno == EAGAIN)
        break;
      if (n <= 0 || n > (ssize_t)sizeof(in))
        return 14;
      if (in[0] == 'L') {
        if (!renew(s, in, n))
          return 12;
        continue;
      }
      if (s->mode != 3 || !s->gain)
        return 12;
      if (n == 1 && in[0] == 'F') {
        count = 0;
        playing = 0;
        memset(pending, 0, sizeof(pending));
        os_shared_clear(audio);
      } else if (n == PLAY + 1 && in[0] == 'W' && count < 6) {
        uint8_t *q = pending[(head + count++) % 6];
        q[0] = 'W';
        q[5] = PLAY >> 8;
        q[6] = PLAY & 255;
        memcpy(q + 7, in + 1, PLAY);
      } else
        return 18;
    }
    int r = os_shared_pump(audio, ticket);
    if (r < 0)
      return 17;
    if (count && r == OS_READY) {
      uint8_t *q = pending[head];
      q[1] = seq >> 24;
      q[2] = seq >> 16;
      q[3] = seq >> 8;
      q[4] = seq;
      if (os_shared_output(audio, ticket, q, PLAY + 7) != OS_READY)
        return 17;
      if (os_shared_pump(audio, ticket) < 0)
        return 17;
      memset(q, 0, PLAY + 7);
      seq++;
      count--;
      head = (head + 1) % 6;
      playing = 1;
    }
    int32_t wide[OS_WORDS];
    r = os_shared_capture(audio, ticket, wide);
    if (r < 0)
      return 16;
    uint64_t now = ns();
    if (!now || now - last > 800000000ull)
      return 19;
    if (r != OS_READY)
      continue;
    last = now;
    uint16_t peak[4];
    int16_t mono[320];
    if (!os_mono(&fir, wide, s->mic, peak, mono))
      return 12;
    report[0] = 'D';
    report[1] = playing;
    playing = 0;
    memcpy(report + 2, peak, sizeof(peak));
    memcpy(report + 10, &now, 8);
    if (s->mode != 1)
      memcpy(report + REPORT, mono, MONO);
    if (os_shared_poll(audio, ticket) != OS_READY)
      return 16;
    if (send(LINK, report, sizeof(report), MSG_DONTWAIT | MSG_NOSIGNAL) !=
        sizeof(report))
      return 18;
  }
}
int main(int argc, char **argv) {
  if (argc != 2 || strcmp(argv[1], "--supervised") || !paired_parent())
    return 11;
  struct owner s = {0};
  s.watch = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
  if (s.watch < 0 ||
      inotify_add_watch(s.watch, "/tmp/mipns",
                        IN_ONLYDIR | IN_DONT_FOLLOW | IN_CREATE |
                            IN_CLOSE_WRITE | IN_DELETE | IN_MOVE |
                            IN_DELETE_SELF | IN_MOVE_SELF) < 0)
    return 13;
  uint8_t msg[PULSE];
  struct pollfd p = {.fd = LINK, .events = POLLIN};
  if (poll(&p, 1, 500) != 1 ||
      !renew(&s, msg, recv(LINK, msg, sizeof(msg), MSG_TRUNC)))
    return 12;
  if (!shared_owner())
    return 15;
  OSShared *a = os_shared_new(grant, &s);
  uint64_t key = os_shared_open(a);
  int rc = key ? cycle(&s, a, key) : 16;
  os_shared_free(a);
  close(s.watch);
  return s.why ? s.why : rc;
}
