/* The state-only path used for a cold viewport jump must agree with the full
   scanner used when every preceding line was displayed. Exercise every entry
   state, dialect, truncation boundary, and non-NUL-terminated input. */
#include "../src/syntax.c"
#include <stdio.h>

#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x);exit(1);} } while(0)

static uint32_t seed=UINT32_C(0x79ac942d);
static uint32_t random32(void) {
    seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;return seed;
}
static void compare(Buffer *buffer,const char *text,size_t length,unsigned initial) {
    /* Deliberately omit the trailing NUL: the length, not a sentinel in an
       adjacent chunk, must bound both paths. ASan checks their final byte. */
    char *bounded=xmalloc(length);if(length)memcpy(bounded,text,length);
    json_object *faces=json_object_new_array();
    SpanWindow all={faces,0,length};
    unsigned full=scan(buffer,bounded,length,initial,&all);
    unsigned state_only=scan(buffer,bounded,length,initial,NULL);
    if(full!=state_only) {
        fprintf(stderr,"dialect=%s kind=%d initial=%u length=%zu full=%u cold=%u\n",
                buffer->syntax.name,buffer->syntax.kind,initial,length,full,state_only);
    }
    CHECK(full==state_only);
    /* Offscreen tokens still affect declarations and the following line.
       A clipped scan must return exactly the overlapping full tokens. */
    SpanWindow visible={json_object_new_array(),length/3,length-length/3};
    CHECK(full==scan(buffer,bounded,length,initial,&visible));
    size_t kept=0;
    for(size_t i=0;i<json_object_array_length(faces);i++) {
        json_object *token=json_object_array_get_idx(faces,i);
        size_t start=(size_t)json_object_get_int64(json_object_array_get_idx(token,0));
        size_t end=(size_t)json_object_get_int64(json_object_array_get_idx(token,1));
        if(start>=visible.limit || end<=visible.first)continue;
        CHECK(json_object_equal(token,json_object_array_get_idx(visible.spans,kept++)));
    }
    CHECK(kept==json_object_array_length(visible.spans));
    json_object_put(visible.spans);json_object_put(faces);free(bounded);
}
int main(void) {
    static const struct {const char *name;int kind;} dialects[]={
        {"text",0},{"python",1},{"shell",1},{"javascript",2},
        {"php",2},{"html",3},{"css",4},{"jinja",5}
    };
    static const char *fixtures[]={
        "", "plain_identifier = 123.4 + other_name ",
        "def example(x): return str(x) if x is not None else False",
        "'short\\\"quoted' tail # comment \"ignored\"",
        "\"\"\"triple \\\" string\"\"\" + 'second' # end",
        "'''triple single''' tail \\\\",
        "/* comment */ x = \"value\"; // comment \\",
        "<!-- comment --> <tag attr='value'>{# comment #}{{variable}}",
        "# comment \"\"\" /* <!-- {# ` ' ",
        "`template ${value}` next /* unfinished",
        "\xe6\x97\xa5\xe6\x9c\xac\xe8\xaa\x9e = 3; \"\xe6\x96\x87\xe5\xad\x97\""
    };
    static const char alphabet[]="abcdefghijklmnopqrstuvwxyz0123456789_ \t'\"`/\\*#<>{}()[]!$:=+-.,;";
    size_t comparisons=0;
    for(size_t dialect=0;dialect<sizeof dialects/sizeof dialects[0];dialect++) {
        Buffer buffer={0};
        buffer.syntax.name=xstrdup(dialects[dialect].name);
        buffer.syntax.kind=dialects[dialect].kind;
        buffer.syntax.keywords=xstrdup("def class return if else True False None");
        buffer.syntax.builtins=xstrdup("str list int range");
        for(unsigned initial=NORMAL;initial<=BACKTICK;initial++) {
            for(size_t fixture=0;fixture<sizeof fixtures/sizeof fixtures[0];fixture++) {
                size_t length=strlen(fixtures[fixture]);
                for(size_t prefix=0;prefix<=length;prefix++) {
                    compare(&buffer,fixtures[fixture],prefix,initial);comparisons++;
                }
            }
            for(size_t trial=0;trial<1000;trial++) {
                char line[257];size_t length=random32()%sizeof line;
                for(size_t i=0;i<length;i++)line[i]=alphabet[random32()%(sizeof alphabet-1)];
                compare(&buffer,line,length,initial);comparisons++;
            }
        }
        char *long_line=xmalloc(65539);memset(long_line,'a',65539);
        const size_t boundaries[]={1,2,3,4095,4096,8191,8192,32767,32768,65539};
        for(size_t j=0;j<sizeof boundaries/sizeof boundaries[0];j++) {
            size_t length=boundaries[j];long_line[length-1]='\'';
            for(unsigned initial=NORMAL;initial<=BACKTICK;initial++) {
                compare(&buffer,long_line,length,initial);comparisons++;
            }
            long_line[length-1]='a';
        }
        free(long_line);editor_lex_destroy(&buffer);
        free(buffer.syntax.name);free(buffer.syntax.keywords);free(buffer.syntax.builtins);
    }
    printf("PASS: %zu cold/full/clipped lexer comparisons across 8 dialects\n",comparisons);
    return 0;
}
