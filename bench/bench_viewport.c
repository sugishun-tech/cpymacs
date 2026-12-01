#define _POSIX_C_SOURCE 200809L
/* Run the same harness against both releases, using matching Release flags.
   Measures warmed Python viewport generation, including JSON construction,
   excluding startup, pipe transport, terminal painting and cold lexing.
   Usage: bench_viewport SOURCE/python */
#include "editor.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double seconds(void) {
    struct timespec now;if(clock_gettime(CLOCK_MONOTONIC,&now))abort();
    return (double)now.tv_sec+(double)now.tv_nsec*1e-9;
}
int main(int argc,char **argv) {
    if(argc!=2)return 2;
    Editor e;editor_init(&e);
    if(!plugins_init(&e,argv[1],false) || !editor_command(&e,"python-mode",NULL,1,false))return 2;
    Buffer *b=editor_buffer(&e);
    static const char line[]="    result = sorted(set(values)) if values is not None else list(range(10))\n";
    const size_t rows=20000,length=sizeof line-1,frames=4000;
    char *text=xmalloc(rows*length+1);
    for(size_t i=0;i<rows;i++)memcpy(text+i*length,line,length);
    text[rows*length]=0;text_free(&b->text);text_init_take(&b->text,text,rows*length);
    b->point=10000*length;
    json_object *warm=editor_snapshot(&e,40,100);json_object_put(warm);
    double start=seconds();
    size_t checksum=0;
    for(size_t i=0;i<frames;i++) {
        b->point=10000*length+(i%20);
        json_object *snapshot=editor_snapshot(&e,40,100);
        json_object *panes=NULL,*pane=NULL,*visible=NULL;
        if(!json_object_object_get_ex(snapshot,"panes",&panes))abort();
        pane=json_object_array_get_idx(panes,0);
        if(!json_object_object_get_ex(pane,"lines",&visible))abort();
        checksum+=json_object_array_length(visible);json_object_put(snapshot);
    }
    printf("{\"input_bytes\":%zu,\"frames\":%zu,\"rows\":40,\"columns\":100,\"viewport_ms\":%.6f,\"checksum\":%zu}\n",
           rows*length,frames,1000*(seconds()-start),checksum);
    editor_destroy(&e);return 0;
}
