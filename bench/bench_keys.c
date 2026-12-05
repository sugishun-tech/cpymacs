#define _POSIX_C_SOURCE 200809L
/* Native key dispatch and text editing; excludes Python, protocol and display.
 * Compile this exact source against each version's headers and Release libraries.
 */
#include "editor.h"
#include <locale.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static double seconds(clockid_t clock) {
    struct timespec t;if(clock_gettime(clock,&t))abort();
    return (double)t.tv_sec+(double)t.tv_nsec/1e9;
}
static void measure(const char *name,const char *key) {
    const size_t count=100000;
    Editor e;editor_init(&e);Buffer *b=editor_buffer(&e);
    double wall=seconds(CLOCK_MONOTONIC),cpu=seconds(CLOCK_PROCESS_CPUTIME_ID);
    for(size_t i=0;i<count;i++)if(!editor_key(&e,key))abort();
    double cpu_ms=1000*(seconds(CLOCK_PROCESS_CPUTIME_ID)-cpu);
    double wall_ms=1000*(seconds(CLOCK_MONOTONIC)-wall);
    if(text_size(&b->text)!=count*strlen(key) || text_chars(&b->text)!=count || !text_check(&b->text))abort();
    if(!editor_command(&e,"undo",NULL,1,false) || text_chars(&b->text)!=count-1)abort();
    if(!editor_command(&e,"redo",NULL,1,false) || text_chars(&b->text)!=count)abort();
    printf("\"%s\":{\"keys\":%zu,\"cpu_ms\":%.6f,\"wall_ms\":%.6f}",name,count,cpu_ms,wall_ms);
    editor_destroy(&e);
}
int main(void) {
    setlocale(LC_ALL,"C.UTF-8");
    putchar('{');measure("ascii","a");putchar(',');measure("unicode","日");puts("}");
    return 0;
}
