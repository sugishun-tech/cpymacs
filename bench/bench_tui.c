#define _GNU_SOURCE
/* Build from the project root:
 *   cc -O3 -DNDEBUG -Iinclude bench/bench_tui.c src/term_style.c \
 *      src/transport.c src/text.c $(pkg-config --cflags --libs json-c) -lm \
 *      -o bench_tui
 *   ./bench_tui >/dev/null
 *   ./bench_tui --syntax >/dev/null
 * To compare a saved old frontend with the same harness, add
 *   -DCPYMACS_TUI_SOURCE='"/absolute/path/to/old/src/tui.c"'
 * This measures terminal painting only: 3000 frames, 50 rows by 160 columns,
 * ASCII code and padding, with a moving software cursor. Each frame owns a
 * distinct snapshot, as after decoding an actual protocol response. Deep copies
 * happen outside the accumulated draw timings. This excludes backend editing,
 * transport, JSON decoding, terminal emulation and real display latency.
 */
#ifndef CPYMACS_TUI_SOURCE
#define CPYMACS_TUI_SOURCE "../src/tui.c"
#endif
#include CPYMACS_TUI_SOURCE
#include <time.h>
static double now(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return (double)t.tv_sec+(double)t.tv_nsec/1e9;}
int main(int argc,char **argv){
    bool syntax=argc==2 && !strcmp(argv[1],"--syntax");
    if(argc>1 && !syntax){fputs("Usage: bench_tui [--syntax]\n",stderr);return 2;}
    setlocale(LC_ALL,"C.UTF-8");
    software_cursor=true;terminal_colors=TERM_COLORS_RGB;
    Terminal t={0};t.state=request_new("snapshot");json_set_int(t.state,"rows",50);json_set_int(t.state,"cols",160);
    json_object *panes=json_object_new_array(),*pane=json_object_new_object(),*lines=json_object_new_array();
    json_set_int(pane,"width",160);json_set_int(pane,"height",49);json_set_int(pane,"gutter",0);json_object_object_add(pane,"active",json_object_new_boolean(true));
    json_set_string(pane,"modeline","-- > benchmark.py  Python  LF");
    const char *code="def render_example(items): return [(item.value * 3 + index) for index, item in enumerate(items)]";
    for(int i=0;i<48;i++){
        json_object *line=json_object_new_object();json_set_string(line,"text",code);json_set_int(line,"line",i);
        if(syntax){
            static const int ranges[][3]={{0,3,CP_FACE_KEYWORD},{4,18,CP_FACE_FUNCTION},
                {27,33,CP_FACE_KEYWORD},{49,50,CP_FACE_CONSTANT},{60,63,CP_FACE_KEYWORD},
                {76,78,CP_FACE_KEYWORD},{79,88,CP_FACE_BUILTIN}};
            json_object *spans=json_object_new_array();
            for(size_t j=0;j<sizeof ranges/sizeof *ranges;j++){
                json_object *span=json_object_new_array();
                for(int k=0;k<3;k++)json_object_array_add(span,json_object_new_int(ranges[j][k]));
                json_object_array_add(spans,span);
            }
            json_object_object_add(line,"spans",spans);
        }
        json_object_array_add(lines,line);
    }
    json_object_object_add(pane,"lines",lines);json_object_array_add(panes,pane);json_object_object_add(t.state,"panes",panes);
    char *cache[200]={0};int rows=0,cols=0;double elapsed=0;
    json_object *template=t.state;
    for(int i=0;i<3000;i++){
        t.state=NULL;if(json_object_deep_copy(template,&t.state,NULL)!=0)abort();
        json_object *active=json_object_array_get_idx(json_field(t.state,"panes"),0);
        json_set_int(active,"cursor_col",i%80);json_set_int(active,"cursor_row",i%48);
        double start=now();draw_state(&t,cache,&rows,&cols);elapsed+=now()-start;
        json_object_put(t.state);t.state=NULL;
    }
    fprintf(stderr,"{\"benchmark\":\"tui-render\",\"frames\":3000,\"rows\":50,\"cols\":160,\"distinct_snapshots\":true,\"syntax_spans\":%s,\"seconds\":%.9f}\n",syntax?"true":"false",elapsed);
    for(int i=0;i<200;i++)free(cache[i]);json_object_put(template);
#ifdef CPYMACS_TUI_ROW_CACHE
    if(t.painted_panes)json_object_put(t.painted_panes);
#endif
    return 0;
}
