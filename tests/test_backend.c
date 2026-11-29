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
        "{\"op\":\"insert\",\"text\":\"\\🙂\",\"no_snapshot\":true}"};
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
    json_tokener_free(tok);editor_destroy(&e);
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

int main(void) {
    setlocale(LC_ALL,"C.UTF-8");signal(SIGPIPE,SIG_IGN);
    parser_recovery();frame_boundaries();pipeline_stops_at_quit();half_closed_client_gets_response();
    puts("PASS: strict parser recovery, maximum frames, pipelined quit and half-close reply draining");
    return 0;
}
