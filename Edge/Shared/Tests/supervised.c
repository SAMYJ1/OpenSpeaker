/* Isolated snd-aloop guest only. Simulate a supervisor stop, a short
 * hardware mute and a rewrite of a stale native-wake indicator. */
#include "sound_fixture.h"
#include <fcntl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

static int exercise(int which, snd_pcm_t *source, snd_pcm_t *cap) {
  int fd[2];
  CHECK(!socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, fd));
  pid_t pid = fork();
  CHECK(pid >= 0);
  if (!pid) {
    if (dup2(fd[1], 3) < 0)
      _exit(90);
    fcntl(3, F_SETFD, 0);
    execl("./pcm", "pcm", "--supervised", NULL);
    _exit(91);
  }
  close(fd[1]);
  uint8_t pulse[17] = {'L'};
  pulse[9] = 1;
  pulse[14] = 64;
  pulse[15] = which == 1 ? 1 : 3;
  uint64_t at = ns(), last = 0, stop = 0;
  unsigned n = 0, stock_reads = 0;
  int status = 0;
  int32_t in[3840];
  while (ns() - at < 2000000000ULL) {
    if (waitpid(pid, &status, WNOHANG) == pid)
      break;
    if (source)
      CHECK(!play(source, source_frames));
    if (cap) {
      int m = snd_pcm_readi(cap, in, 960);
      CHECK(m == -EAGAIN || m >= 0);
      if (m > 0)
        stock_reads += count_good(in, m);
    }
    if (ns() - last > 13000000 && !(stop && which == 1)) {
      last = ns();
      memcpy(pulse + 1, &last, 8);
      int r = send(fd[0], pulse, 17, MSG_NOSIGNAL | MSG_DONTWAIT);
      if (r != 17 && errno != EPIPE && errno != ECONNRESET)
        return 2;
    }
    uint8_t data[658];
    int got = recv(fd[0], data, sizeof(data), MSG_DONTWAIT | MSG_TRUNC);
    if (got > 0) {
      CHECK(got == 658 && data[0] == 'D');
      n++;
      if (which == 1) {
        for (int i = 18; i < 658; i++)
          CHECK(data[i] == 0);
      }
      if (n == 18) {
        stop = ns();
        if (which > 1) {
          const char *path =
              which == 2 ? "/tmp/mipns/mute" : "/tmp/mipns/player_wakeup";
          int f = open(path, O_CREAT | O_WRONLY, 0600);
          CHECK(f >= 0 && write(f, "1", 1) == 1);
          close(f);
          if (which == 2)
            unlink(path);
        }
      }
    }
    usleep(1800);
  }
  int code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
  unsigned elapsed = stop ? (unsigned)((ns() - stop) / 1000000) : 0;
  printf("guard scenario=%d exit=%d frames=%u stop_to_reap_ms=%u original=%u\n",
         which, code, n, elapsed, stock_reads);
  close(fd[0]);
  CHECK((code == (int[]){15, 22, 20, 21}[which]));
  if (which)
    CHECK(stop && n >= 18 && n < 26 && elapsed < 230 && stock_reads > 12000);
  else
    CHECK(!n);
  return 0;
}
int main(void) {
  CHECK(loopback_only());
  tones();
  CHECK(!exercise(0, NULL, NULL));
  snd_pcm_t *src, *mic;
  CHECK(!open_raw(&src, "hw_test_in", 0, 1));
  CHECK(!open_raw(&mic, "mico_record", 1, 1));
  for (int i = 1; i <= 3; i++)
    CHECK(!exercise(i, src, mic));
  snd_pcm_close(src);
  snd_pcm_close(mic);
  return 0;
}
