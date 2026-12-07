#define _POSIX_C_SOURCE 200809L
/* Supply the same existing UTF-8 file to both Release versions. Includes
   reading and native indexing, excludes startup, plugins and viewport work. */
#include "editor.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <sys/resource.h>

static double seconds(void) {
    struct timespec t;if(clock_gettime(CLOCK_MONOTONIC,&t))abort();
    return (double)t.tv_sec+(double)t.tv_nsec/1e9;
}
int main(int argc,char **argv) {
    if(argc!=2){fputs("Usage: bench_open FILE\n",stderr);return 2;}
    Editor e;editor_init(&e);
    const char *mode=getenv("CPYMACS_MODE");
    if(mode && *mode && strcmp(mode,"fast") && strcmp(mode,"safety")){
        fputs("CPYMACS_MODE must be fast or safety\n",stderr);editor_destroy(&e);return 2;
    }
    e.safety_mode=mode && !strcmp(mode,"safety");
    double before=seconds();
    if(!editor_open(&e,argv[1])){fprintf(stderr,"%s\n",e.message);editor_destroy(&e);return 1;}
    double elapsed=seconds()-before;struct rusage usage;getrusage(RUSAGE_SELF,&usage);
    printf("{\"input_bytes\":%zu,\"open_ms\":%.6f,\"peak_rss_kib\":%ld}\n",
           text_size(&editor_buffer(&e)->text),elapsed*1000,usage.ru_maxrss);
    editor_destroy(&e);return 0;
}
