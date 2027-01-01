/* No device I/O: a synthetic nonblocking event stream with two simultaneous
 * vetoes. */
#define main worker_main
#include "../worker/pcm.c"
#undef main
#define MUST(expr)                                                             \
  do {                                                                         \
    if (!(expr)) {                                                             \
      fprintf(stderr, "FAILED line %d\n", __LINE__);                           \
      exit(9);                                                                 \
    }                                                                          \
  } while (0)

static void put(int fd, const char *name) {
  struct {
    int wd;
    uint32_t mask, cookie, len;
    char value[16];
  } event = {.wd = 1, .mask = IN_CREATE, .len = 16};
  strcpy(event.value, name);
  MUST(write(fd, &event, sizeof(event)) == sizeof(event));
}
static void check(const char *a, const char *b, int why) {
  int p[2];
  MUST(pipe2(p, O_NONBLOCK) == 0);
  struct owner o = {.watch = p[0]};
  put(p[1], a);
  if (b)
    put(p[1], b);
  MUST(unchanged(&o) == 0);
  printf("event count %d, reason %d expected %d\n", b ? 2 : 1, o.why, why);
  MUST(o.why == why);
  close(p[0]);
  close(p[1]);
}
int main(void) {
  setvbuf(stdout, NULL, _IONBF, 0);
  check("mute", NULL, 20);
  check("player_wakeup", NULL, 21);
  check("player_wakeup", "mute", 23);
  check("mute", "player_wakeup", 23);
  puts("COMBINED_PRIORITY_OK");
  return 0;
}
