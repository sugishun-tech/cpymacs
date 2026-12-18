/* Exercise production request parsing and peer framing without a listening
 * socket. socketpair is also the transport used by the standalone editor. */
#define main cpymacs_cli_main
#include "../src/main.c"
#undef main

#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x);exit(1);} } while(0)

int tui_run(Connection *c,const char *colors,const char *cursor,const char *mouse) {
    (void)c;(void)colors;(void)cursor;(void)mouse;abort();
}

static json_object *parse(Editor *e,json_tokener *tok,const char *s) {
    return parse_request(e,tok,s,strlen(s));
}
static void parser_recovery(void) {
    Editor e;editor_init(&e);json_tokener *tok=request_parser();
    const char *invalid[]={"{", "{\"op\":\"insert\",\"text\":\"x\",}",
        "{\"op\":\"insert\",\"text\":\"x\"} garbage", "{\"text\":\"\xff\"}",
        "{\"op\":\"insert\",\"text\":\"\\é\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\日\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\🙂\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"prefix\\ud800suffix\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\udc00\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\ud800\\ud800\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\udfff\\ud800\",\"no_snapshot\":true}",
        "{\"op\\u0000hidden\":\"insert\",\"text\":\"x\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\\u0000hidden\":\"x\",\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"x\",\"id\":9223372036854775808,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"x\",\"id\":-9223372036854775809,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"x\",\"id\":18446744073709551616,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"x\",\"force\":null,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"日\",\"no_snapshot\":true,}",
        "{\"op\":\"insert\",\"text\":\"\\ud836\\udeb5\",\"no_snapshot\":true} false",
        "{/* comment */\"op\":\"insert\",\"text\":\"日\",\"no_snapshot\":true}"};
    for(size_t i=0;i<sizeof invalid/sizeof *invalid;i++) {
        json_object *r=parse(&e,tok,invalid[i]);CHECK(!jbool(r,"ok",true));json_object_put(r);
        r=parse(&e,tok,"{\"op\":\"insert\",\"text\":\"日🙂\",\"no_snapshot\":true}");
        CHECK(jbool(r,"ok",false));json_object_put(r);
    }
    char *s=text_slice(&editor_buffer(&e)->text,0,text_size(&editor_buffer(&e)->text));
    const char *unit="日🙂";size_t count=sizeof invalid/sizeof *invalid;
    CHECK(strlen(s)==count*strlen(unit));
    for(size_t i=0;i<count;i++)CHECK(!memcmp(s+i*strlen(unit),unit,strlen(unit)));
    free(s);
    json_object *r=parse(&e,tok,"{\"op\":\"insert\",\"text\":\"\\\\日🙂\",\"no_snapshot\":true}");
    CHECK(jbool(r,"ok",false));json_object_put(r);
    s=text_slice(&editor_buffer(&e)->text,count*strlen(unit),strlen(unit)+1);
    CHECK(!strcmp(s,"\\日🙂"));free(s);
    const char *valid[]={
        "{\"op\":\"insert\",\"text\":\"\\ud83d\\ude42\",\"id\":9223372036854775807,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\\\ud800\",\"id\":-9223372036854775808,\"no_snapshot\":true}",
        "{\"op\":\"insert\",\"text\":\"\\ufffd\",\"no_snapshot\":true}"
    };
    size_t before=text_size(&editor_buffer(&e)->text);
    for(size_t i=0;i<sizeof valid/sizeof *valid;i++) {
        r=parse(&e,tok,valid[i]);CHECK(jbool(r,"ok",false));json_object_put(r);
    }
    s=text_slice(&editor_buffer(&e)->text,before,text_size(&editor_buffer(&e)->text)-before);
    CHECK(!strcmp(s,"🙂\\ud800\xef\xbf\xbd"));free(s);
    json_tokener_free(tok);editor_destroy(&e);
}

static size_t scalar_bytes(uint32_t cp,char *out) {
    if(cp<0x80){out[0]=(char)cp;return 1;}
    if(cp<0x800){out[0]=(char)(0xc0+cp/64);out[1]=(char)(0x80+cp%64);return 2;}
    if(cp<0x10000){out[0]=(char)(0xe0+cp/4096);out[1]=(char)(0x80+cp/64%64);out[2]=(char)(0x80+cp%64);return 3;}
    out[0]=(char)(0xf0+cp/262144);out[1]=(char)(0x80+cp/4096%64);
    out[2]=(char)(0x80+cp/64%64);out[3]=(char)(0x80+cp%64);return 4;
}
static size_t scalar_escape(uint32_t cp,char *out) {
    static const char hex[]="0123456789abcdef";
    unsigned units[2]={cp,0};size_t count=1;
    if(cp>=0x10000){units[0]=0xd800+(cp-0x10000)/1024;units[1]=0xdc00+(cp-0x10000)%1024;count=2;}
    for(size_t i=0;i<count;i++) {
        out[6*i]='\\';out[6*i+1]='u';
        for(unsigned j=0;j<4;j++)out[6*i+2+j]=hex[(units[i]>>(12-4*j))&15];
    }
    return count*6;
}
static void every_unicode_scalar_roundtrips(void) {
    /* Enumerate all 1,112,063 non-NUL Unicode scalars, including noncharacters.
       This caught json-c's valid U+1D800..U+1DFFF (and every higher plane's
       corresponding range) being silently converted to U+FFFD. */
    const char *prefix="{\"op\":\"set_text\",\"text\":",*suffix=",\"no_snapshot\":true}";
    size_t capacity=12u*0x110000u+128u;
    char *raw=xmalloc(capacity),*escaped=xmalloc(capacity),*expected=xmalloc(4u*0x110000u+1u);
    size_t raw_n=strlen(prefix),escaped_n=raw_n,length=0;
    memcpy(raw,prefix,raw_n);memcpy(escaped,prefix,escaped_n);raw[raw_n++]='"';escaped[escaped_n++]='"';
    for(uint32_t cp=1;cp<=0x10ffff;cp++) {
        if(cp>=0xd800 && cp<=0xdfff)continue;
        length+=scalar_bytes(cp,expected+length);
        if(cp<32 || cp=='"' || cp=='\\')raw_n+=scalar_escape(cp,raw+raw_n);
        else raw_n+=scalar_bytes(cp,raw+raw_n);
        escaped_n+=scalar_escape(cp,escaped+escaped_n);
    }
    raw[raw_n++]='"';escaped[escaped_n++]='"';
    memcpy(raw+raw_n,suffix,strlen(suffix)+1);memcpy(escaped+escaped_n,suffix,strlen(suffix)+1);
    Editor e;editor_init(&e);json_tokener *tok=request_parser();
    const char *requests[]={raw,escaped};
    for(size_t i=0;i<sizeof requests/sizeof *requests;i++) {
        json_object *r=parse(&e,tok,requests[i]);CHECK(jbool(r,"ok",false));json_object_put(r);
        CHECK(text_size(&editor_buffer(&e)->text)==length);
        char *actual=text_slice(&editor_buffer(&e)->text,0,length);
        CHECK(!memcmp(actual,expected,length));free(actual);
    }
    free(raw);free(escaped);free(expected);json_tokener_free(tok);editor_destroy(&e);
}

static void unescaped_controls_are_rejected(void) {
    Editor e;editor_init(&e);json_tokener *tok=request_parser();
    const char *prefix="{\"op\":\"insert\",\"text\":\"wrong\",\"id\":\"";
    const char *suffix="bbbbbbbbbbbbbbbb\",\"no_snapshot\":true}";
    char request[256];size_t start=strlen(prefix);
    for(unsigned offset=0;offset<16;offset++)for(unsigned control=0;control<32;control++) {
        memcpy(request,prefix,start);memset(request+start,'a',offset);
        request[start+offset]=(char)control;memcpy(request+start+offset+1,suffix,strlen(suffix));
        size_t length=start+offset+1+strlen(suffix);
        json_object *r=parse_request(&e,tok,request,length);
        CHECK(!jbool(r,"ok",true));json_object_put(r);
    }
    CHECK(!text_size(&editor_buffer(&e)->text));json_tokener_free(tok);editor_destroy(&e);
}

static void frame_boundaries(void) {
    Editor e;editor_init(&e);json_tokener *tok=request_parser();Peer p={.fd=-1};
    const char *request="{\"op\":\"get_text\",\"no_snapshot\":true}";
    size_t width=strlen(request);char *frame=xmalloc(CP_MAX_FRAME+width+3);
    memcpy(frame,request,width);memset(frame+width,' ',CP_MAX_FRAME-width);
    frame[CP_MAX_FRAME]='\n';memcpy(frame+CP_MAX_FRAME+1,request,width);
    frame[CP_MAX_FRAME+1+width]='\n';
    /* Feed a maximum-sized line followed by another line in the same read. */
    size_t prefix=CP_MAX_FRAME-7;
    for(size_t at=0;at<prefix;) {
        size_t n=prefix-at;if(n>8192)n=8192;
        CHECK(peer_input(&e,&p,tok,frame+at,n));at+=n;
    }
    CHECK(peer_input(&e,&p,tok,frame+prefix,CP_MAX_FRAME+width+2-prefix));
    CHECK(p.in_len==0);
    const char *reply="{\"ok\":true,\"result\":\"\"}\n";
    CHECK(p.out_len==2*strlen(reply));
    CHECK(!memcmp(p.out,reply,strlen(reply)));
    CHECK(!memcmp(p.out+strlen(reply),reply,strlen(reply)));
    peer_close(&p);
    memset(frame,' ',CP_MAX_FRAME+1);
    CHECK(!peer_input(&e,&p,tok,frame,CP_MAX_FRAME+1));
    peer_close(&p);free(frame);json_tokener_free(tok);editor_destroy(&e);
}

static void pipeline_stops_at_quit(void) {
    Editor e;editor_init(&e);json_tokener *tok=request_parser();Peer p={.fd=-1};
    const char *requests=
        "{\"op\":\"quit\",\"force\":true,\"no_snapshot\":true}\n"
        "{\"op\":\"insert\",\"text\":\"too late\",\"no_snapshot\":true}\n";
    CHECK(peer_input(&e,&p,tok,requests,strlen(requests)));
    CHECK(e.quit);CHECK(text_size(&editor_buffer(&e)->text)==0);
    CHECK(p.out_len==strlen("{\"ok\":true}\n"));
    CHECK(p.in_len==0);peer_close(&p);json_tokener_free(tok);editor_destroy(&e);
}

static void half_closed_client_gets_response(void) {
    int fds[2];CHECK(socketpair(AF_UNIX,SOCK_STREAM,0,fds)==0);
    Editor e;editor_init(&e);json_tokener *tok=request_parser();Peer p={.fd=fds[0]};
    const char *request="{\"op\":\"get_text\",\"no_snapshot\":true}\n";
    CHECK(protocol_write(fds[1],request,strlen(request)));
    CHECK(shutdown(fds[1],SHUT_WR)==0);
    peer_receive(&e,&p,tok);CHECK(p.fd>=0);CHECK(p.out_len>0);
    peer_receive(&e,&p,tok);CHECK(p.fd>=0);CHECK(p.read_closed);
    peer_flush(&p);CHECK(p.fd<0);
    char response[128];ssize_t n=read(fds[1],response,sizeof response-1);
    CHECK(n>0);response[n]=0;CHECK(!strcmp(response,"{\"ok\":true,\"result\":\"\"}\n"));
    CHECK(read(fds[1],response,sizeof response)==0);
    close(fds[1]);json_tokener_free(tok);editor_destroy(&e);
}

static void truncated_response(void) {
    int fds[2];CHECK(socketpair(AF_UNIX,SOCK_STREAM,0,fds)==0);
    Connection c={.fd=fds[0]};
    CHECK(protocol_write(fds[1],"{",1));
    CHECK(shutdown(fds[1],SHUT_WR)==0);
    json_object *req=request_new("snapshot");
    CHECK(!connection_request(&c,req) && errno==EPROTO);
    json_object_put(req);connection_close(&c);close(fds[1]);
}

int main(void) {
    truncated_response();
    setlocale(LC_ALL,"C.UTF-8");signal(SIGPIPE,SIG_IGN);
    parser_recovery();every_unicode_scalar_roundtrips();unescaped_controls_are_rejected();frame_boundaries();pipeline_stops_at_quit();half_closed_client_gets_response();
    puts("PASS: all Unicode scalars in raw/escaped JSON, strict parser recovery, maximum frames, pipelined quit and half-close reply draining");
    return 0;
}
