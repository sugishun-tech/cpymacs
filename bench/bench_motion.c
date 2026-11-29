#define _POSIX_C_SOURCE 200809L
/* Native movement microbenchmark. Compare identical harnesses and flags,
 * linking each release's own headers and static libraries. No UI or JSON. */
#include "editor.h"
#include <locale.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now(void) {
    struct timespec ts;if(clock_gettime(CLOCK_MONOTONIC,&ts))abort();
    return (double)ts.tv_sec+(double)ts.tv_nsec*1e-9;
}
int main(void) {
    setlocale(LC_ALL,"C.UTF-8");
    Editor e;editor_init(&e);Buffer *b=editor_buffer(&e);
    size_t size=1024u*1024u;char *s=xmalloc(size);memset(s,'a',size);
    text_free(&b->text);text_init(&b->text,s,size);free(s);
    double start=now();
    for(int i=0;i<12;i++){
        if(!editor_command(&e,"forward-word",NULL,1,false) || b->point!=size)abort();
        if(!editor_command(&e,"backward-word",NULL,1,false) || b->point)abort();
    }
    double word=now()-start;start=now();
    for(int i=0;i<24;i++){
        if(!editor_command(&e,"forward-char",NULL,100000,true) || b->point!=100000)abort();
        if(!editor_command(&e,"backward-char",NULL,100000,true) || b->point)abort();
    }
    double character=now()-start;
    printf("{\"ascii_word_24_mib_ms\":%.6f,\"character_48x100000_ms\":%.6f}\n",
           word*1000,character*1000);
    editor_destroy(&e);return 0;
}
