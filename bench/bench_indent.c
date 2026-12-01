#define _POSIX_C_SOURCE 200809L
#include "editor.h"
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double now(void) {
    struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);
    return (double)t.tv_sec+(double)t.tv_nsec*1e-9;
}
static char *source(size_t prefix_lines,size_t body_lines,size_t *length,size_t *body) {
    const char *padding="module_value = 1234567890\n",*header="def run():\n",*row="    value = 1234567890\n";
    size_t prefix=prefix_lines*strlen(padding),head=strlen(header),rows=body_lines*strlen(row);
    *length=prefix+head+rows;*body=prefix+head;
    char *out=xmalloc(*length+1);
    for(size_t i=0;i<prefix_lines;i++)memcpy(out+i*strlen(padding),padding,strlen(padding));
    memcpy(out+prefix,header,head);
    for(size_t i=0;i<body_lines;i++)memcpy(out+*body+i*strlen(row),row,strlen(row));
    out[*length]=0;return out;
}
static void python_buffer(Editor *e,const char *text,size_t length) {
    editor_init(e);Buffer *b=editor_buffer(e);strcpy(b->mode,"python-mode");
    b->syntax.kind=1;e->group++;
    if(!editor_set_text(e,text,length))exit(1);
}
int main(void) {
    const size_t prefix_lines=50000,cycles=10000,rows=10000;
    size_t length,body;char *text=source(prefix_lines,0,&length,&body);
    const char *tail="    if ready:\n        return 1\n";
    text=xrealloc(text,length+strlen(tail)+1);memcpy(text+length,tail,strlen(tail)+1);length+=strlen(tail);
    Editor e;python_buffer(&e,text,length);free(text);Buffer *b=editor_buffer(&e);b->point=length;
    double start=now();if(!editor_command(&e,"indent-for-tab-command",NULL,1,false))return 1;
    double first=now()-start;
    start=now();
    for(size_t i=0;i<cycles;i++)if(!editor_command(&e,"indent-for-tab-command",NULL,1,false))return 1;
    double repeated=now()-start;
    if(!text_check(&b->text))return 2;
    editor_destroy(&e);

    text=source(prefix_lines,rows,&length,&body);python_buffer(&e,text,length);free(text);b=editor_buffer(&e);
    size_t stride=strlen("    value = 1234567890\n");b->point=body;
    if(!editor_command(&e,"indent-for-tab-command",NULL,1,false))return 1;
    start=now();
    for(size_t i=1;i<rows;i++){
        b->point=body+i*stride;e.last_command[0]=0;
        if(!editor_command(&e,"indent-for-tab-command",NULL,1,false))return 1;
    }
    double advancing=now()-start;
    if(text_size(&b->text)!=length || !text_check(&b->text))return 2;
    editor_destroy(&e);
    printf("{\"prefix_lines\":%zu,\"first_tab_ms\":%.6f,\"cycle_count\":%zu,"
           "\"cycles_ms\":%.6f,\"cycle_mean_us\":%.6f,\"advancing_rows\":%zu,"
           "\"advancing_ms\":%.6f,\"advancing_mean_us\":%.6f}\n",
           prefix_lines,first*1000,cycles,repeated*1000,repeated*1e6/(double)cycles,
           rows-1,advancing*1000,advancing*1e6/(double)(rows-1));
    return 0;
}
