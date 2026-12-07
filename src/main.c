#define _GNU_SOURCE
#include "editor.h"
#include "recovery.h"
#include "transport.h"
#include "term_style.h"
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/stat.h>
#include <poll.h>
#include <unistd.h>
#include <fcntl.h>
#include <signal.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <limits.h>
#include <locale.h>

#ifndef CPYMACS_PYTHON_DIR
#define CPYMACS_PYTHON_DIR "python"
#endif
#ifndef CPYMACS_INSTALL_DATA
#define CPYMACS_INSTALL_DATA "/usr/local/share/cpymacs/python"
#endif
static volatile sig_atomic_t interrupted;
static void stop_handler(int signal_number){(void)signal_number;interrupted=1;}
static void usage(void) {
    puts("cpymacs 0.2.9\nUsage: cpymacs [OPTIONS] [FILE ...]\n"
         "  --tui-colors MODE           Terminal colours: auto (default), truecolor, 256, mono\n"
         "  --tui-cursor MODE           Terminal cursor: block (default), terminal\n"
         "  --tui-mouse MODE            Mouse owner: terminal (default), editor\n"
         "  --backend, --batch          JSON Lines backend on stdin/stdout\n"
         "  --server SOCKET             Persistent local backend (Unix socket, mode 0600)\n"
         "  --connect SOCKET            Attach frontend to an existing backend\n"
         "  --config FILE               Load trusted Python configuration (repeatable)\n"
         "  -q, --no-user-config        Skip ~/.config/cpymacs/init.py\n"
         "  --no-python                 Disable Python and all plugins\n"
         "  --help                      Show this help\n"
         "  --version                   Show version\n\n"
         "Starts the native terminal editor by default.\n"
         "Defaults: CPYMACS_TUI_COLORS=auto, CPYMACS_TUI_CURSOR=block,\n"
         "          CPYMACS_TUI_MOUSE=terminal (native selection/system clipboard).\n"
         "An existing backend owns its configuration; --connect rejects config options.");
}
static char *exe_path(const char *argv0) {
    char path[PATH_MAX];ssize_t n=readlink("/proc/self/exe",path,sizeof path-1);
    if(n>0){path[n]=0;return xstrdup(path);}char *r=realpath(argv0,NULL);return r?r:xstrdup(argv0);
}
static char *python_path(const char *exe) {
    const char *override=getenv("CPYMACS_PYTHON_DIR");if(override && *override)return xstrdup(override);
    char *dir=xstrdup(exe),*slash=strrchr(dir,'/');if(slash)*slash=0;size_t n=strlen(dir)+100;char *candidate=xmalloc(n);
    snprintf(candidate,n,"%s/../share/cpymacs/python",dir);free(dir);
    char *test=xmalloc(n+30);snprintf(test,n+30,"%s/cpymacs.py",candidate);
    if(access(test,R_OK)==0){free(test);return candidate;}free(candidate);
    snprintf(test,n+30,"%s/cpymacs.py",CPYMACS_PYTHON_DIR);
    if(access(test,R_OK)==0){free(test);return xstrdup(CPYMACS_PYTHON_DIR);}free(test);return xstrdup(CPYMACS_INSTALL_DATA);
}
/* Some supported json-c releases reject raw UTF-8 in strict mode. This ASCII
 * copy is used only to validate JSON syntax, never as the source of Unicode
 * editor contents: those releases can also corrupt valid surrogate pairs. */
static char *strict_json_ascii(const char *line,size_t n,size_t *length,bool *valid) {
    *valid=true;
    bool nonascii=false;for(size_t i=0;i<n;i++)if((unsigned char)line[i]>=128){nonascii=true;break;}
    if(!nonascii){*length=n;return NULL;}
    static const char hex[]="0123456789abcdef";
    char *out=xmalloc(n*3+1);size_t j=0;bool escaped=false;
    for(size_t i=0;i<n;) {
        if((unsigned char)line[i]<128){char c=line[i++];out[j++]=c;escaped=c=='\\'?!escaped:false;continue;}
        /* A raw non-ASCII character cannot be a JSON escape. Adding a second
           backslash here would turn malformed \\é into legal \\\\u00e9. */
        if(escaped){free(out);*valid=false;return NULL;}
        size_t k;uint32_t c=utf8_decode(line+i,n-i,&k);i+=k;
        unsigned units[2];int count=1;
        if(c>0xffff){c-=0x10000;units[0]=0xd800+(c>>10);units[1]=0xdc00+(c&1023);count=2;}
        else units[0]=c;
        for(int u=0;u<count;u++){out[j++]='\\';out[j++]='u';for(int shift=12;shift>=0;shift-=4)out[j++]=hex[(units[u]>>shift)&15];}
    }
    out[j]=0;*length=j;return out;
}
static json_tokener *request_parser(void) {
    json_tokener *tok=json_tokener_new();
    if(!tok){fputs("cpymacs: out of memory\n",stderr);exit(1);}
    json_tokener_set_flags(tok,JSON_TOKENER_STRICT);return tok;
}
static bool json_hex_quad(const char *s,unsigned *value) {
    unsigned n=0;
    for(unsigned i=0;i<4;i++) {
        unsigned char c=(unsigned char)s[i];unsigned digit;
        if(c>='0' && c<='9')digit=c-'0';
        else if(c>='a' && c<='f')digit=c-'a'+10;
        else if(c>='A' && c<='F')digit=c-'A'+10;
        else return false;
        n=(n<<4)|digit;
    }
    *value=n;return true;
}
/* json-c can replace unpaired UTF-16 escapes with U+FFFD, truncate an object
 * key at an escaped NUL, and saturate overflowing integers. Those conversions
 * must not turn malformed input into a different edit. Validate the original
 * spelling before parsing; legitimate U+FFFD and literal "\\ud800" text still
 * round-trip unchanged. The ordinary request path requires no allocation. */
static bool exact_json_values(const char *line,size_t n,bool *surrogates) {
    *surrogates=false;
    for(size_t i=0;i<n;) {
        if(line[i]=='"') {
            bool closed=false;i++;
            while(i<n) {
                unsigned char c=(unsigned char)line[i++];
                if(c=='"'){closed=true;break;}
                if(c<32)return false;
                if(c!='\\')continue;
                if(i==n)return false;
                c=(unsigned char)line[i++];
                if(c!='u') {
                    if(!strchr("\"\\/bfnrt",c))return false;
                    continue;
                }
                unsigned value;if(n-i<4 || !json_hex_quad(line+i,&value))return false;i+=4;
                if(!value || (value>=0xdc00 && value<=0xdfff))return false;
                if(value>=0xd800 && value<=0xdbff) {
                    unsigned low;
                    if(n-i<6 || line[i]!='\\' || line[i+1]!='u' ||
                       !json_hex_quad(line+i+2,&low) || low<0xdc00 || low>0xdfff)return false;
                    i+=6;*surrogates=true;
                }
            }
            if(!closed)return false;
        } else if(line[i]=='-' || (line[i]>='0' && line[i]<='9')) {
            bool negative=line[i]=='-';size_t start=i;if(negative)i++;
            uint64_t value=0,limit=negative?UINT64_C(9223372036854775808):INT64_MAX;
            bool overflow=false;
            while(i<n && line[i]>='0' && line[i]<='9') {
                unsigned digit=(unsigned)(line[i++]-'0');
                if(value>(limit-digit)/10)overflow=true;
                else if(!overflow)value=value*10+digit;
            }
            if(i<n && (line[i]=='.' || line[i]=='e' || line[i]=='E')) {
                /* Nonintegral JSON values remain json-c's responsibility;
                   typed editor fields reject doubles after parsing. */
                while(i<n && ((line[i]>='0' && line[i]<='9') || strchr(".eE+-",line[i])))i++;
            } else if(overflow)return false;
            if(i==start)i++;
        } else i++;
    }
    return true;
}
/* Called only after exact_json_values and strict syntax validation succeeded.
 * Decode paired UTF-16 escapes ourselves: json-c 0.18 can incorrectly replace
 * supplementary scalars whose low 16 bits are D800..DFFF with U+FFFD. Their
 * four UTF-8 bytes cannot introduce JSON punctuation or change its structure.
 * Copy other escapes as pairs so literal "\\ud836\\udeb5" stays literal. */
static char *decode_json_pairs(const char *line,size_t n,size_t *length) {
    char *out=xmalloc(n+1);size_t j=0;
    for(size_t i=0;i<n;) {
        if(line[i]=='\\' && i+1<n) {
            unsigned high=0,low=0;
            if(line[i+1]=='u' && n-i>=12 && json_hex_quad(line+i+2,&high) && high>=0xd800 && high<=0xdbff &&
               line[i+6]=='\\' && line[i+7]=='u' && json_hex_quad(line+i+8,&low) && low>=0xdc00 && low<=0xdfff) {
                uint32_t cp=0x10000+((high-0xd800)<<10)+(low-0xdc00);
                out[j++]=(char)(0xf0|(cp>>18));out[j++]=(char)(0x80|((cp>>12)&63));
                out[j++]=(char)(0x80|((cp>>6)&63));out[j++]=(char)(0x80|(cp&63));i+=12;continue;
            }
            out[j++]=line[i++];out[j++]=line[i++];continue;
        }
        out[j++]=line[i++];
    }
    out[j]=0;*length=j;return out;
}
static json_object *parse_request(Editor *e,json_tokener *tok,const char *line,size_t n) {
    if(!utf8_valid(line,n)){json_object *bad=json_object_new_object();json_object_object_add(bad,"ok",json_object_new_boolean(false));json_set_string(bad,"error","Invalid UTF-8 request");return bad;}
    bool surrogates;
    if(!exact_json_values(line,n,&surrogates)){json_object *bad=json_object_new_object();json_object_object_add(bad,"ok",json_object_new_boolean(false));json_set_string(bad,"error","Invalid JSON value: use Unicode scalar strings without NUL and signed 64-bit integers");return bad;}
    json_tokener_reset(tok);
    size_t parse_len;bool valid;char *ascii=strict_json_ascii(line,n,&parse_len,&valid);
    if(!valid){json_object *bad=json_object_new_object();json_object_object_add(bad,"ok",json_object_new_boolean(false));json_set_string(bad,"error","Invalid JSON escape");return bad;}
    bool unicode=ascii!=NULL || surrogates;
    json_object *request=json_tokener_parse_ex(tok,ascii?ascii:line,(int)parse_len);free(ascii);
    enum json_tokener_error err=json_tokener_get_error(tok);
    if(err==json_tokener_success && unicode) {
        /* Strict validation has already rejected comments, trailing commas,
           malformed escapes and extra data. Discard its decoded values in
           their entirety, then decode the same structure with literal UTF-8.
           The ASCII-only interactive command path remains a single parse. */
        if(request)json_object_put(request);
        size_t decoded_len=n;char *decoded=surrogates?decode_json_pairs(line,n,&decoded_len):NULL;
        json_tokener_reset(tok);json_tokener_set_flags(tok,0);
        request=json_tokener_parse_ex(tok,decoded?decoded:line,(int)decoded_len);
        err=json_tokener_get_error(tok);json_tokener_set_flags(tok,JSON_TOKENER_STRICT);free(decoded);
    }
    json_object *response;
    if(err!=json_tokener_success){response=json_object_new_object();json_object_object_add(response,"ok",json_object_new_boolean(false));json_set_string(response,"error",json_tokener_error_desc(err));}
    else response=editor_request(e,request);
    if(request)json_object_put(request);return response;
}
static int backend_stdio(Editor *e) {
    Connection input={.fd=STDIN_FILENO,.interrupted=&interrupted};json_tokener *tok=request_parser();
    while(!e->quit && !interrupted) {
        char *line=protocol_read_line(&input);if(!line)break;
        json_object *response=parse_request(e,tok,line,input.frame_length);free(line);
        const char *text=json_object_to_json_string_ext(response,JSON_C_TO_STRING_PLAIN);
        bool ok=protocol_write_line(STDOUT_FILENO,text,strlen(text));json_object_put(response);if(!ok)break;
    }
    json_tokener_free(tok);free(input.input);return 0;
}
typedef struct {
    int fd;char *in,*out;
    size_t in_len,in_cap,in_scanned,out_len,out_sent,out_cap;
    bool read_closed;
} Peer;
static void peer_close(Peer *p){if(p->fd>=0)close(p->fd);free(p->in);free(p->out);memset(p,0,sizeof(*p));p->fd=-1;}
static bool peer_queue(Peer *p,json_object *response) {
    const char *s=json_object_to_json_string_ext(response,JSON_C_TO_STRING_PLAIN);size_t n=strlen(s);
    size_t pending=p->out_len-p->out_sent;if(pending+n+1>CP_MAX_FRAME*4u)return false;
    if(p->out_len+n+1>p->out_cap && p->out_sent){memmove(p->out,p->out+p->out_sent,pending);p->out_len=pending;p->out_sent=0;}
    if(p->out_len+n+1>p->out_cap){
        size_t cap=p->out_cap?p->out_cap:8192;
        while(cap<p->out_len+n+1)cap*=2;
        p->out=xrealloc(p->out,cap);p->out_cap=cap;
    }
    memcpy(p->out+p->out_len,s,n);p->out[p->out_len+n]='\n';p->out_len+=n+1;return true;
}
/* Consume complete frames before enforcing the limit on the unfinished frame.
 * A read may contain the end of a maximum-size request plus later requests. */
static bool peer_input(Editor *e,Peer *p,json_tokener *tok,const char *data,size_t n) {
    if(p->in_len+n+1>p->in_cap){
        size_t cap=p->in_cap?p->in_cap:8192;
        while(cap<p->in_len+n+1)cap*=2;
        p->in=xrealloc(p->in,cap);p->in_cap=cap;
    }
    memcpy(p->in+p->in_len,data,n);p->in_len+=n;
    size_t consumed=0,scanned=p->in_scanned;char *lf;
    while((lf=memchr(p->in+scanned,'\n',p->in_len-scanned))!=NULL) {
        size_t end=(size_t)(lf-p->in),length=end-consumed;
        if(length>CP_MAX_FRAME)return false;
        json_object *response=parse_request(e,tok,p->in+consumed,length);
        bool ok=peer_queue(p,response);json_object_put(response);if(!ok)return false;
        consumed=end+1;scanned=consumed;
        if(e->quit){p->in_len=p->in_scanned=0;return true;}
    }
    if(consumed){p->in_len-=consumed;memmove(p->in,p->in+consumed,p->in_len);}
    p->in_scanned=p->in_len;return p->in_len<=CP_MAX_FRAME;
}
static void peer_receive(Editor *e,Peer *p,json_tokener *tok) {
    char buffer[8192];ssize_t got=read(p->fd,buffer,sizeof buffer);
    if(got>0){if(!peer_input(e,p,tok,buffer,(size_t)got))peer_close(p);}
    else if(got==0){p->read_closed=true;if(p->out_len==p->out_sent)peer_close(p);}
    else if(errno!=EINTR && errno!=EAGAIN)peer_close(p);
}
static void peer_flush(Peer *p) {
    ssize_t sent=write(p->fd,p->out+p->out_sent,p->out_len-p->out_sent);
    if(sent>0){
        p->out_sent+=(size_t)sent;
        if(p->out_sent==p->out_len){
            p->out_len=p->out_sent=0;
            if(p->out_cap>65536){free(p->out);p->out=NULL;p->out_cap=0;}
            if(p->read_closed)peer_close(p);
        }
    }else if(sent<0 && errno!=EINTR && errno!=EAGAIN)peer_close(p);
}
static int backend_server(Editor *e,const char *path) {
    struct sockaddr_un addr;memset(&addr,0,sizeof addr);addr.sun_family=AF_UNIX;
    if(strlen(path)>=sizeof addr.sun_path){fputs("cpymacs: socket path too long\n",stderr);return 1;}strcpy(addr.sun_path,path);
    struct stat st;if(lstat(path,&st)==0){fprintf(stderr,"cpymacs: socket path already exists; refusing to replace it: %s\n",path);return 1;}
    int listener=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);if(listener<0){perror("socket");return 1;}
    mode_t old=umask(0177);int bound=bind(listener,(struct sockaddr*)&addr,sizeof addr);umask(old);
    if(bound<0){perror("bind");close(listener);return 1;}
    if(listen(listener,16)<0){perror("listen");close(listener);unlink(path);return 1;}
    Peer peers[32];for(int i=0;i<32;i++){memset(&peers[i],0,sizeof peers[i]);peers[i].fd=-1;}
    fprintf(stderr,"cpymacs: listening on %s\n",path);json_tokener *tok=request_parser();
    while(!interrupted) {
        struct pollfd fds[33];fds[0]=(struct pollfd){listener,e->quit?0:POLLIN,0};bool pending=false;
        for(int i=0;i<32;i++){short events=e->quit||peers[i].read_closed?0:POLLIN;if(peers[i].out_len>peers[i].out_sent){events|=POLLOUT;pending=true;}fds[i+1]=(struct pollfd){peers[i].fd,events,0};}
        if(e->quit && !pending)break;
        int n=poll(fds,33,250);if(n<0){if(errno==EINTR)continue;break;}
        if(fds[0].revents&POLLIN){
            int fd=accept4(listener,NULL,NULL,SOCK_NONBLOCK|SOCK_CLOEXEC);if(fd>=0){
                struct ucred cred;socklen_t len=sizeof cred;bool valid=getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&cred,&len)==0 && cred.uid==geteuid();int slot=-1;
                for(int i=0;i<32;i++)if(peers[i].fd<0){slot=i;break;}
                if(valid && slot>=0)peers[slot].fd=fd;else close(fd);
            }
        }
        for(int i=0;i<32;i++) {
            Peer *p=&peers[i];short events=fds[i+1].revents;if(p->fd<0)continue;
            if(!e->quit && !p->read_closed && (events&(POLLIN|POLLHUP)))peer_receive(e,p,tok);
            if(p->fd>=0 && (events&POLLOUT) && p->out_len>p->out_sent)peer_flush(p);
            if(p->fd>=0 && (events&(POLLERR|POLLNVAL)))peer_close(p);
        }
    }
    for(int i=0;i<32;i++)peer_close(&peers[i]);json_tokener_free(tok);close(listener);unlink(path);return 0;
}
int main(int argc,char **argv) {
    if(!setlocale(LC_ALL,""))setlocale(LC_ALL,"C.UTF-8");
    bool backend=false,no_python=false,no_user=false;const char *server=NULL,*connect=NULL;
    const char *color_policy=getenv("CPYMACS_TUI_COLORS");
    const char *cursor_policy=getenv("CPYMACS_TUI_CURSOR");
    const char *mouse_policy=getenv("CPYMACS_TUI_MOUSE");
    bool tui_option=false;
    char *configs[32];int config_count=0;char **files=xmalloc((size_t)argc*sizeof(char*));int file_count=0;
    char **forward=xmalloc((size_t)argc*sizeof(char*));int forward_count=0;bool positional=false;
    for(int i=1;i<argc;i++) {
        const char *s=argv[i];
        if(!positional && !strcmp(s,"--")){positional=true;forward[forward_count++]=argv[i];continue;}
        if(!positional && (!strcmp(s,"--tui-colors") || !strcmp(s,"--tui-cursor") || !strcmp(s,"--tui-mouse") ||
                                !strncmp(s,"--tui-colors=",13) || !strncmp(s,"--tui-cursor=",13) || !strncmp(s,"--tui-mouse=",12))) {
            bool colors=!strncmp(s,"--tui-colors",12),mouse=!strncmp(s,"--tui-mouse",11); const char *value=strchr(s,'=');
            if(value)++value;
            else {if(i+1==argc){fprintf(stderr,"cpymacs: %s requires a value\n",s);return 2;}value=argv[++i];}
            if(colors)color_policy=value;else if(mouse)mouse_policy=value;else cursor_policy=value;
            tui_option=true;
        }
        else if(!positional && (!strcmp(s,"--backend")||!strcmp(s,"--batch")))backend=true;
        else if(!positional && (!strcmp(s,"--server")||!strcmp(s,"--connect")||!strcmp(s,"--config"))) {
            if(i+1==argc){fprintf(stderr,"cpymacs: %s requires a value\n",s);return 2;}
            if(!strcmp(s,"--server"))server=argv[++i];else if(!strcmp(s,"--connect"))connect=argv[++i];
            else{if(config_count==32){fputs("Too many configuration files\n",stderr);return 2;}forward[forward_count++]=argv[i];configs[config_count++]=argv[++i];forward[forward_count++]=argv[i];}
        }else if(!positional && (!strcmp(s,"--no-user-config")||!strcmp(s,"-q"))){no_user=true;forward[forward_count++]=argv[i];}
        else if(!positional && !strcmp(s,"--no-python")){no_python=true;forward[forward_count++]=argv[i];}
        else if(!positional && !strcmp(s,"--version")){puts("cpymacs 0.2.9");return 0;}
        else if(!positional && !strcmp(s,"--help")){usage();return 0;}
        else if(!positional && s[0]=='-'){fprintf(stderr,"cpymacs: unknown option: %s\n",s);return 2;}
        else{files[file_count++]=argv[i];forward[forward_count++]=argv[i];}
    }
    if(tui_option && (backend || server)) {fputs("cpymacs: terminal options are frontend-local\n",stderr);return 2;}
    if(backend && server) {fputs("cpymacs: --backend/--batch and --server are mutually exclusive\n",stderr);return 2;}
    if(connect && (backend||server||config_count||no_python||no_user)){fputs("cpymacs: --connect cannot change backend configuration\n",stderr);return 2;}
    signal(SIGPIPE,SIG_IGN);char *exe=exe_path(argv[0]);
    if(backend||server) {
        Editor e;editor_init(&e);for(int i=0;i<config_count;i++)e.config_paths[e.config_count++]=configs[i];
        char *python=python_path(exe);if(!no_python && !plugins_init(&e,python,!no_user))fprintf(stderr,"cpymacs: %s\n",e.message);free(python);
        for(int i=0;i<file_count;i++)if(!editor_open(&e,files[i]))fprintf(stderr,"cpymacs: %s\n",e.message);
        struct sigaction action={0};action.sa_handler=stop_handler;sigemptyset(&action.sa_mask);
        sigaction(SIGTERM,&action,NULL);sigaction(SIGINT,&action,NULL);sigaction(SIGHUP,&action,NULL);
        int status=server?backend_server(&e,server):backend_stdio(&e);editor_recovery_finish(&e,e.quit);editor_destroy(&e);free(files);free(forward);free(exe);return status;
    }
    TermColors checked_mode;
    if(!term_colors_parse(color_policy,&checked_mode)) {fputs("cpymacs: --tui-colors must be auto, truecolor, 256, or mono\n",stderr);return 2;}
    if(cursor_policy && strcmp(cursor_policy,"block") && strcmp(cursor_policy,"terminal")) {fputs("cpymacs: --tui-cursor must be block or terminal\n",stderr);return 2;}
    if(mouse_policy && strcmp(mouse_policy,"terminal") && strcmp(mouse_policy,"editor")) {fputs("cpymacs: --tui-mouse must be terminal or editor\n",stderr);return 2;}
    if(!isatty(STDIN_FILENO) || !isatty(STDOUT_FILENO)) {
        fputs("cpymacs: terminal frontend needs a TTY; use --batch for JSON Lines\n",stderr);
        free(files);free(forward);free(exe);return 2;
    }
    Connection connection;if(!connection_open(&connection,connect,exe,forward,forward_count)){perror("cpymacs connection");return 1;}
    if(connect)for(int i=0;i<file_count;i++){json_object *r=request_new("open");json_set_string(r,"path",files[i]);json_object *resp=connection_request(&connection,r);json_object_put(r);if(resp)json_object_put(resp);}
    int result=tui_run(&connection,color_policy,cursor_policy,mouse_policy);connection_close(&connection);free(files);free(forward);free(exe);return result;
}
