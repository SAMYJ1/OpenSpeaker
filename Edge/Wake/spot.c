// User-mode, 20 ms PCM keyword worker. No network, device access or saved audio.
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

typedef struct MBWake MBWake;
MBWake *mb_detector_new(const char *,const char *,float,float);
int mb_detect(MBWake *, const int16_t *, int, int);
void mb_detector_free(MBWake *);
void mb_reset(MBWake *);

int main(int argc,char **argv) {
    if (argc!=3) return 2;
    char phrases[8193]={0};
    FILE *f=fopen(argv[2],"rb");
    if(!f) return 3;
    size_t n=fread(phrases,1,sizeof(phrases),f);
    fclose(f);
    if (!n || n>=sizeof(phrases) || memchr(phrases,0,n)!=NULL) return 4;
    MBWake *det=mb_detector_new(argv[1],phrases,1.65f,.26f);
    if(!det) return 5;
    int result=0,cmd;
    int16_t pcm[320];
    putchar(0x41);fflush(stdout);
    while ((cmd=getchar())!=EOF) {
        if(cmd==0) {
            mb_reset(det);
            memset(pcm,0,sizeof pcm);
            putchar(0);
        } else if (cmd==1 && fread(pcm,1,sizeof pcm,stdin)==sizeof pcm) {
            int flags=mb_detect(det,pcm,320,1);
            if(flags<0 || flags>15){result=6; break;}
            putchar(flags);
        } else {result=7; break;}
        if(fflush(stdout)) {result=8; break;}
    }
    mb_detector_free(det);
    return result;
}
