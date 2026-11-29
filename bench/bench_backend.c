#define _POSIX_C_SOURCE 200809L
/* Reproducible native backend microbenchmark, excluding UI/protocol/Python.
 * Build/run: cmake --build build --target bench_backend && ./build/bench_backend
 *
 * To compare an older source tree lacking this target, compile this same file
 * against that tree's include/ and its Release libraries (keep flags identical):
 *   cc -O3 -DNDEBUG -flto -I OLD_SOURCE/include bench/bench_backend.c \
 *     OLD_BUILD/libcpymacs_core.a OLD_BUILD/libcpymacs_text.a \
 *     OLD_BUILD/libcpymacs_transport.a $(pkg-config --cflags --libs json-c) \
 *     $(python3-config --embed --ldflags) -lm -o bench_backend_old
 * Repeat both executables and compare medians on the same machine.
 *
 * Each workload uses a 4 MiB ASCII line. Search must miss, column scans must
 * return its byte length, and 20 one-byte replacements must restore all 'a'.
 * Cold column caches are intentional; normal interactive typing uses caches.
 */
#include "editor.h"
#include <locale.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now(void) {
    struct timespec t;
    if(clock_gettime(CLOCK_MONOTONIC,&t)!=0)abort();
    return (double)t.tv_sec+(double)t.tv_nsec*1e-9;
}
int main(void) {
    setlocale(LC_ALL,"C.UTF-8");
    Editor e;editor_init(&e);Buffer *b=editor_buffer(&e);
    size_t n=4u*1024u*1024u;char *s=xmalloc(n);memset(s,'a',n);
    text_free(&b->text);text_init(&b->text,s,n);
    double begin=now();
    for(int i=0;i<40;i++)if(editor_find(b,"z",0,false)!=SIZE_MAX)abort();
    double search=now()-begin;
    begin=now();
    for(int i=0;i<30;i++) {
        b->column_cache.valid=false;b->seek_cache.valid=false;
        if(editor_column(b,n)!=n)abort();
    }
    double column=now()-begin;
    begin=now();
    for(int i=0;i<20;i++) {
        s[n/2]=i%2?'a':'b';e.group++;
        if(!editor_set_text(&e,s,n))abort();
    }
    double set_text=now()-begin;
    if(text_size(&b->text)!=n || text_byte(&b->text,n/2)!='a')abort();
    printf("{\"one_byte_search_40_ms\":%.6f,\"ascii_column_scan_30_ms\":%.6f,"
           "\"set_text_one_byte_change_20_ms\":%.6f,\"bytes\":%zu}\n",
           search*1000,column*1000,set_text*1000,n);
    free(s);editor_destroy(&e);return 0;
}
