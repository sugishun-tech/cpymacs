#define _POSIX_C_SOURCE 200809L
#include "term_style.h"
#include <stdio.h>
#include <time.h>
static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return (double)t.tv_sec+(double)t.tv_nsec*1e-9; }
int main(void) {
    TermPalette palette={0};uint32_t source[CP_COLOR_COUNT];uint64_t checksum=14695981039346656037ULL;double elapsed=0;uint32_t seed=0x947aba1;
    for(int pass=0;pass<2000;pass++) {
        for(int i=0;i<CP_COLOR_COUNT;i++){seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;source[i]=seed&0xffffff;}
        double start=now();term_palette_update(&palette,source);elapsed+=now()-start;
        const unsigned char *bytes=(const unsigned char*)&palette;
        for(size_t i=0;i<sizeof palette;i++){checksum^=bytes[i];checksum*=1099511628211ULL;}
    }
    printf("{\"palette_updates\":2000,\"milliseconds\":%.6f,\"checksum\":\"%016llx\"}\n",1000*elapsed,(unsigned long long)checksum);
}
