#define _POSIX_C_SOURCE 200809L
/* Compare this same harness against both source trees with identical flags:
 * cc -O3 -DNDEBUG -std=c11 -I SOURCE/include SOURCE/src/text.c \
 *    bench/bench_line_map.c -o bench_line_map
 * ./bench_line_map [bytes per line:1..33554432] [lf|crlf|cr]
 * Measures native lookup only, excluding load, undo, IPC and rendering.
 */
#include "text.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now(void) {
    struct timespec t;if(clock_gettime(CLOCK_MONOTONIC,&t))abort();
    return (double)t.tv_sec+(double)t.tv_nsec*1e-9;
}
static uint32_t seed=123456789;
static uint32_t random32(void){seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;return seed;}
int main(int argc,char **argv) {
    const size_t n=32*1024*1024,operations=200000;
    char *end=NULL;errno=0;
    unsigned long parsed=argc>1?strtoul(argv[1],&end,10):80;
    const char *mode=argc>2?argv[2]:"lf";
    bool crlf=!strcmp(mode,"crlf"),cr=!strcmp(mode,"cr");
    if(argc>3 || errno || (argc>1 && (!*argv[1] || *end)) || !parsed || parsed>n ||
       (!crlf && !cr && strcmp(mode,"lf")) || (crlf && parsed<2)) {
        fputs("Usage: bench_line_map [bytes per line:1..33554432] [lf|crlf|cr]\n",stderr);return 2;
    }
    size_t width=(size_t)parsed;char *s=xmalloc(n);memset(s,'a',n);
    for(size_t at=width-1;at<n;at+=width){s[at]=cr?'\r':'\n';if(crlf)s[at-1]='\r';}
    Text t;text_init(&t,s,n);free(s);volatile size_t checksum=0;
    double begin=now();
    for(size_t i=0;i<operations;i++)checksum+=text_line_of(&t,random32()%n);
    double line_of=now()-begin;begin=now();
    for(size_t i=0;i<operations;i++)checksum+=text_line_start(&t,random32()%text_lines(&t));
    double line_start=now()-begin;
    printf("{\"input_bytes\":%zu,\"operations_per_kind\":%zu,\"bytes_per_line\":%zu,"
           "\"eol\":\"%s\",\"line_of_ms\":%.6f,\"line_start_ms\":%.6f,\"checksum\":%zu}\n",
           n,operations,width,mode,line_of*1000,line_start*1000,(size_t)checksum);
    text_free(&t);return 0;
}
