#define _POSIX_C_SOURCE 200809L
/* Use the same harness and compiler flags with each version's own include/
 * and Release libraries. This measures native searches and a first jump to
 * line 100000, excluding startup, IPC, rendering and filesystem latency. */
#include "editor.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double seconds(void) {
    struct timespec now;if(clock_gettime(CLOCK_MONOTONIC,&now))abort();
    return (double)now.tv_sec+(double)now.tv_nsec*1e-9;
}
static double misses(Buffer *b,const char *needle,bool backward) {
    double before=seconds();
    for(int i=0;i<12;i++)if(editor_find(b,needle,backward?text_size(&b->text):0,backward)!=SIZE_MAX)abort();
    return (seconds()-before)*1000;
}
int main(void) {
    Editor e;editor_init(&e);Buffer *b=editor_buffer(&e);
    size_t n=8u*1024u*1024u;char *text=xmalloc(n);memset(text,'a',n);
    text_free(&b->text);text_init(&b->text,text,n);free(text);
    double forward=misses(b,"needle",false),backward=misses(b,"needle",true);
    double reverse_byte=misses(b,"z",true);
    double repeated_forward=misses(b,"aaaaaz",false),repeated_backward=misses(b,"zaaaaa",true);
    static const char line[]="def example(value): return str(value) if value is not None else False\n";
    size_t rows=100000,width=sizeof line-1;n=rows*width;text=xmalloc(n);
    for(size_t i=0;i<rows;i++)memcpy(text+i*width,line,width);
    text_free(&b->text);text_init(&b->text,text,n);free(text);
    free(b->syntax.name);free(b->syntax.keywords);free(b->syntax.builtins);
    b->syntax.name=xstrdup("python");b->syntax.kind=1;
    b->syntax.keywords=xstrdup("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield");
    b->syntax.builtins=xstrdup("abs all any bool bytes dict enumerate filter float int isinstance len list map max min object open print range repr reversed set sorted str sum super tuple type zip");
    double before=seconds();
    for(int i=0;i<3;i++) {
        b->lex_valid=0;editor_lex_destroy(b);
        json_object *spans=editor_line_spans(b,rows-1,NULL,width-1);
        if(json_object_array_length(spans)<3)abort();json_object_put(spans);
    }
    double syntax=(seconds()-before)*1000;
    printf("{\"input_bytes\":8388608,\"searches\":12,\"forward_miss_ms\":%.6f,"
           "\"backward_miss_ms\":%.6f,\"reverse_byte_miss_ms\":%.6f,"
           "\"repeated_forward_ms\":%.6f,\"repeated_backward_ms\":%.6f,"
           "\"syntax_rows\":100000,\"syntax_cold_jumps\":3,\"syntax_cold_ms\":%.6f}\n",
           forward,backward,reverse_byte,repeated_forward,repeated_backward,syntax);
    editor_destroy(&e);return 0;
}
