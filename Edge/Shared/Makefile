# Local tests require a private Linux guest with snd-aloop. No install target.
OUT ?= build
CPPFLAGS += -D_GNU_SOURCE -I.
CFLAGS ?= -O2 -Wall -Werror -std=c11
LIB := $(OUT)/libopenspeaker-alsa.so

.PHONY: all fixtures
all: $(LIB)
fixtures: $(OUT)/loopback $(OUT)/linked $(OUT)/peer

$(OUT):
	mkdir -p "$@"

$(LIB): shared_audio.c shared_audio.h | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) -fPIC -shared -Wl,-soname,libopenspeaker-alsa.so $< $(LDFLAGS) -lasound -o "$@"

$(OUT)/loopback $(OUT)/linked: $(OUT)/%: Tests/%.c Tests/sound_fixture.h $(LIB) | $(OUT)
	$(CC) $(CPPFLAGS) $(CFLAGS) $< -L"$(OUT)" $(LDFLAGS) -lopenspeaker-alsa -lasound -lm -o "$@"

$(OUT)/peer: Tests/peer.go | $(OUT)
	CGO_ENABLED=0 go build -trimpath -buildvcs=false -o "$@" $<
