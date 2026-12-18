/* Exercise the same streaming decoder as the TUI without wall-clock sleeps. */
#include "../src/tui.c"

static uint32_t rng=0xd3153a11u;
static unsigned trial;
#define EXPECT(x) do { if(!(x)) { fprintf(stderr,"trial %u line %d: %s\n",trial,__LINE__,#x);exit(1); } } while(0)
static unsigned pick(unsigned n) {
    rng^=rng<<13;rng^=rng>>17;rng^=rng<<5;return rng%n;
}
static void check_paste(void) {
    static const char *const tokens[]={"x"," ","\t","\r","\n","\r\n","日","😀","e\xcc\x81",
        "\x18\x13","\x07","\x1b[19~","\x1b[<0;4;6M","\x1b[20","\xc2\x9b" "201~","\xe2\x80\x8b"};
    unsigned char stream[2048];
    bool manual=pick(2)!=0,bad=pick(12)==0;
    size_t n=0;
#define ADD(s) do { const char *part=(s);size_t k=strlen(part);EXPECT(n+k<sizeof stream);memcpy(stream+n,part,k);n+=k; }while(0)
    /* Every delimiter combination also runs byte-by-byte. */
    if(manual)ADD(trial&4?"\23319~":"\033[19~");
    ADD(trial&8?"\233200~":"\033[200~");
    size_t start=n;
    for(unsigned j=pick(100);j;j--)ADD(tokens[pick(sizeof tokens/sizeof *tokens)]);
    if(bad)stream[n++]=pick(2)?0:(trial&32?0xe6:0xff);
    size_t len=n-start;
    ADD(pick(2)?"\033[201~":"\x9b" "201~");
    if(manual)ADD(trial&16?"\23319~":"\033[19~");
    ADD("z");
#undef ADD
    Input in={.bytes=stream,.escape_timeout=2000};
    unsigned events=0;
    for(size_t i=0;i<n;) {
        size_t k=trial%4?1+pick(32):1;
        if(k>n-i)k=n-i;
        in.start=i-in.length;in.length+=k;i+=k;
        InputEvent event;
        while(next_event(&in,&event)) {
            switch(events++) {
            case 0: EXPECT(event.type==EVENT_PASTE_START && event.paste_manual==manual);break;
            case 1:
                EXPECT(event.paste_end);
                if(bad)EXPECT(event.type==EVENT_NOTICE && !event.request);
                else {
                    EXPECT(event.type==EVENT_REQUEST && event.request);
                    const char *value=json_string(event.request,"text",NULL);
                    EXPECT(value && strlen(value)==len && !memcmp(value,stream+start,len));
                    json_object_put(event.request);
                }
                break;
            case 2: EXPECT(event.type==EVENT_KEY && !strcmp(event.key,"z"));break;
            default: EXPECT(false);
            }
        }
    }
    EXPECT(events==3 && !in.length && !in.capture && !in.paste);
    free(in.paste_text);
}
int main(void) {
    for(trial=0;trial<100000;trial++)check_paste();
    printf("%u fragmented paste streams, seed 0xd3153a11\n",trial);
    return 0;
}
