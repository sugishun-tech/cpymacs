#define _POSIX_C_SOURCE 200809L
/* Pass the bundled python/ directory. Compile this same source against each
 * revision's Release libraries. Setup and Python startup are outside timing. */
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
    Editor editor;editor_init(&editor);
    if(!plugins_init(&editor,argv[1],false) || !editor_command(&editor,"python-mode",NULL,1,false))return 2;
    Buffer *buffer=editor_buffer(&editor);
    static const char line[]="result = sorted(set(values)) if values is not None else list(range(10))\n";
    size_t rows=20000,length=sizeof line-1,bytes=rows*length;
    char *text=xmalloc(bytes+1);
    for(size_t i=0;i<rows;i++)memcpy(text+i*length,line,length);
    text[bytes]=0;text_free(&buffer->text);text_init_take(&buffer->text,text,bytes);
    double before=seconds();size_t spans=0;
    for(int pass=0;pass<3;pass++){
        buffer->lex_valid=0;editor_lex_destroy(buffer);
        for(size_t row=0;row<rows;row++){
            json_object *value=editor_line_spans(buffer,row,NULL,length-1);
            spans+=json_object_array_length(value);json_object_put(value);
        }
    }
    double elapsed=1000*(seconds()-before);
    if(spans!=rows*3*10)abort();
    printf("{\"rows\":%zu,\"passes\":3,\"bytes\":%zu,\"spans\":%zu,\"syntax_words_ms\":%.6f}\n",rows,bytes,spans,elapsed);
    editor_destroy(&editor);return 0;
}
