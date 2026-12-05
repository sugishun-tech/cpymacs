#define _POSIX_C_SOURCE 200809L
/* Native raw serialization only: no fsync, disk, editor startup or painting.
 * Compare the exact harness with each version's text.c and identical flags:
 * cc -O3 -DNDEBUG -std=c11 -Iinclude src/text.c bench/bench_write.c -o bench_write
 */
#include "text.h"
#include <time.h>
#include <string.h>
#include <stdlib.h>
static double now(clockid_t clock) {
    struct timespec t;if(clock_gettime(clock,&t))abort();
    return (double)t.tv_sec+(double)t.tv_nsec/1e9;
}
static void measure(Text *t,const char *name) {
    FILE *f=fopen("/dev/null","wb");if(!f)abort();
    double wall=now(CLOCK_MONOTONIC),cpu=now(CLOCK_PROCESS_CPUTIME_ID);
    for(size_t i=0;i<100;i++)if(!text_write(t,f,false) || fflush(f))abort();
    double cpu_ms=1000*(now(CLOCK_PROCESS_CPUTIME_ID)-cpu),wall_ms=1000*(now(CLOCK_MONOTONIC)-wall);
    if(fclose(f))abort();
    printf("\"%s\":{\"bytes\":%zu,\"passes\":100,\"cpu_ms\":%.6f,\"wall_ms\":%.6f}",name,text_size(t),cpu_ms,wall_ms);
}
int main(void) {
    size_t size=2*1024*1024;char *s=xmalloc(size);memset(s,'a',size);
    Text t;text_init(&t,s,size);free(s);putchar('{');measure(&t,"unfragmented");putchar(',');
    for(size_t i=0;i<30000;i++)if(!text_insert(&t,20+i*51,"日\r\n",5))abort();
    if(!text_check(&t))abort();measure(&t,"fragmented");puts("}");text_free(&t);return 0;
}
