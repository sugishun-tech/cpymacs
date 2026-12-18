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
    puts("cpymacs " CPYMACS_VERSION "\nUsage: cpymacs [OPTIONS] [FILE ...]\n"
         "  --fast                      Fast mode (default): no automatic safety scans or copies\n"
         "  --safety                    Safety mode: save checks, verified backups and recovery\n"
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
         "Mode: CPYMACS_MODE=fast (default) or safety; explicit mode flags override it.\n"
         "Defaults: CPYMACS_TUI_COLORS=auto, CPYMACS_TUI_CURSOR=block,\n"
         "          CPYMACS_TUI_MOUSE=terminal (native selection/system clipboard).\n"
         "An existing backend owns its mode and configuration; --connect rejects those options.");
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
    bool installed=access(test,R_OK)==0;free(test);
    if(installed)return candidate;
    free(candidate);
    if(access(CPYMACS_PYTHON_DIR "/cpymacs.py",R_OK)==0)return xstrdup(CPYMACS_PYTHON_DIR);
    return xstrdup(CPYMACS_INSTALL_DATA);
}
static json_tokener *request_parser(void) {
    json_tokener *tok=json_tokener_new();
    if(!tok){fputs("cpymacs: out of memory\n",stderr);exit(1);}
    /* Syntax is validated before decoding below. json-c's strict mode rejects
       raw UTF-8 on some supported releases, so use its lossless UTF-8 decoder
       only after the independent, allocation-free grammar check succeeds. */
    return tok;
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
typedef struct {
    const char *line;
    size_t size,at,copied,written;
    char *decoded;
} JsonCheck;
static void json_space(JsonCheck *p) {
    while(p->at<p->size) {
        char c=p->line[p->at];if(c!=' ' && c!='\t' && c!='\r' && c!='\n')break;p->at++;
    }
}
static bool json_plain_word(uint64_t word) {
    const uint64_t ones=UINT64_C(0x0101010101010101),high=UINT64_C(0x8080808080808080);
    uint64_t quote=word^UINT64_C(0x2222222222222222),slash=word^UINT64_C(0x5c5c5c5c5c5c5c5c);
    /* A conservative byte test: any control, quote or backslash falls back to
       scalar checking. UTF-8 is already validated, so non-ASCII bytes can be
       skipped without decoding their code points a second time. */
    return !(((word-UINT64_C(0x2020202020202020))&~word&high)
             | ((quote-ones)&~quote&high) | ((slash-ones)&~slash&high));
}
static bool json_checked_string(JsonCheck *p) {
    if(p->at==p->size || p->line[p->at++]!='"')return false;
    while(p->at<p->size) {
        while(p->size-p->at>=sizeof(uint64_t)) {
            uint64_t word;memcpy(&word,p->line+p->at,sizeof word);
            if(!json_plain_word(word))break;p->at+=sizeof word;
        }
        if(p->at==p->size)break;
        unsigned char c=(unsigned char)p->line[p->at++];
        if(c=='"')return true;
        if(c<32)return false;
        if(c!='\\')continue;
        size_t escape=p->at-1;
        if(p->at==p->size)return false;c=(unsigned char)p->line[p->at++];
        if(c!='u') {if(!strchr("\"\\/bfnrt",c))return false;continue;}
        unsigned high;if(p->size-p->at<4 || !json_hex_quad(p->line+p->at,&high))return false;p->at+=4;
        if(!high || (high>=0xdc00 && high<=0xdfff))return false;
        if(high<0xd800 || high>0xdbff)continue;
        unsigned low;
        if(p->size-p->at<6 || p->line[p->at]!='\\' || p->line[p->at+1]!='u' ||
           !json_hex_quad(p->line+p->at+2,&low) || low<0xdc00 || low>0xdfff)return false;
        p->at+=6;
        /* json-c 0.18 corrupts some valid supplementary scalars when decoding
           surrogate pairs. Rewrite only these valid pairs to their raw UTF-8
           bytes, in the same pass as validation; raw UTF-8 needs no copy. */
        if(!p->decoded){p->decoded=malloc(p->size+1);if(!p->decoded)return false;}
        size_t unchanged=escape-p->copied;
        memcpy(p->decoded+p->written,p->line+p->copied,unchanged);p->written+=unchanged;
        uint32_t cp=0x10000+((high-0xd800)<<10)+(low-0xdc00);
        p->decoded[p->written++]=(char)(0xf0|(cp>>18));p->decoded[p->written++]=(char)(0x80|((cp>>12)&63));
        p->decoded[p->written++]=(char)(0x80|((cp>>6)&63));p->decoded[p->written++]=(char)(0x80|(cp&63));p->copied=p->at;
    }
    return false;
}
static bool json_checked_number(JsonCheck *p) {
    bool negative=p->line[p->at]=='-';if(negative && ++p->at==p->size)return false;
    unsigned char c=(unsigned char)p->line[p->at];
    if(c<'0' || c>'9')return false;
    uint64_t value=0,limit=negative?UINT64_C(9223372036854775808):INT64_MAX;bool overflow=false;
    if(c=='0')p->at++;
    else while(p->at<p->size && p->line[p->at]>='0' && p->line[p->at]<='9') {
        unsigned digit=(unsigned)(p->line[p->at++]-'0');
        if(value>(limit-digit)/10)overflow=true;else if(!overflow)value=value*10+digit;
    }
    bool real=false;
    if(p->at<p->size && p->line[p->at]=='.') {
        real=true;size_t first=++p->at;
        while(p->at<p->size && p->line[p->at]>='0' && p->line[p->at]<='9')p->at++;
        if(p->at==first)return false;
    }
    if(p->at<p->size && (p->line[p->at]=='e' || p->line[p->at]=='E')) {
        real=true;p->at++;
        if(p->at<p->size && (p->line[p->at]=='+' || p->line[p->at]=='-'))p->at++;
        size_t first=p->at;
        while(p->at<p->size && p->line[p->at]>='0' && p->line[p->at]<='9')p->at++;
        if(p->at==first)return false;
    }
    return real || !overflow;
}
static bool json_checked_value(JsonCheck *p,unsigned depth) {
    json_space(p);if(p->at==p->size)return false;
    char c=p->line[p->at];
    if(c=='"')return json_checked_string(p);
    if(c=='-' || (c>='0' && c<='9'))return json_checked_number(p);
    if(c=='{' || c=='[') {
        if(depth>=32)return false;
        bool object=c=='{';char close=object?'}':']';p->at++;json_space(p);
        if(p->at<p->size && p->line[p->at]==close){p->at++;return true;}
        for(;;) {
            if(object) {
                if(!json_checked_string(p))return false;json_space(p);
                if(p->at==p->size || p->line[p->at++]!=':')return false;
            }
            if(!json_checked_value(p,depth+1))return false;json_space(p);
            if(p->at==p->size)return false;c=p->line[p->at++];
            if(c==close)return true;
            if(c!=',')return false;json_space(p);
        }
    }
    const char *literal=c=='t'?"true":c=='f'?"false":c=='n'?"null":NULL;
    if(!literal)return false;size_t n=strlen(literal);
    if(p->size-p->at<n || memcmp(p->line+p->at,literal,n))return false;p->at+=n;return true;
}
/* Strict JSON grammar, non-NUL scalar strings and signed 64-bit integers.
 * This scan replaces the former ASCII conversion plus throwaway JSON parse.
 * It never edits application state or normalizes legitimate Unicode. */
static bool checked_json(const char *line,size_t n,char **decoded,size_t *length) {
    JsonCheck p={.line=line,.size=n};bool ok=json_checked_value(&p,0);json_space(&p);
    if(!ok || p.at!=n){free(p.decoded);*decoded=NULL;return false;}
    if(p.decoded) {
        size_t remaining=n-p.copied;memcpy(p.decoded+p.written,line+p.copied,remaining);p.written+=remaining;
        p.decoded[p.written]=0;
    }
    *decoded=p.decoded;*length=p.decoded?p.written:n;return true;
}
static json_object *parse_request(Editor *e,json_tokener *tok,const char *line,size_t n) {
    if(!utf8_valid(line,n)){json_object *bad=json_object_new_object();json_object_object_add(bad,"ok",json_object_new_boolean(false));json_set_string(bad,"error","Invalid UTF-8 request");return bad;}
    size_t parse_len;char *decoded=NULL;
    if(!checked_json(line,n,&decoded,&parse_len)){json_object *bad=json_object_new_object();json_object_object_add(bad,"ok",json_object_new_boolean(false));json_set_string(bad,"error","Invalid JSON syntax or value: use Unicode scalar strings without NUL and signed 64-bit integers");return bad;}
    json_tokener_reset(tok);
    json_object *request=json_tokener_parse_ex(tok,decoded?decoded:line,(int)parse_len);free(decoded);
    enum json_tokener_error err=json_tokener_get_error(tok);
    json_object *response;
    if(err!=json_tokener_success){response=json_object_new_object();json_object_object_add(response,"ok",json_object_new_boolean(false));json_set_string(response,"error",json_tokener_error_desc(err));}
    else response=editor_request(e,request);
    if(request)json_object_put(request);return response;
}
static void idle_checkpoint(void *context) {
    Editor *e=context;
    if(e->recovery && !editor_recovery_tick(e,false))editor_diagnostic(e->message);
}
/* Python's sys.stdout assignment cannot protect the wire from os.write,
 * native extensions or inherited subprocess descriptors. Keep protocol I/O
 * private even while site modules and configuration are being initialized. */
static bool reserve_protocol(int *reader,int *writer) {
    *reader=fcntl(STDIN_FILENO,F_DUPFD_CLOEXEC,3);
    if(*reader<0)return false;
    *writer=fcntl(STDOUT_FILENO,F_DUPFD_CLOEXEC,3);
    if(*writer<0){close(*reader);return false;}
    int sink=open("/dev/null",O_RDWR|O_CLOEXEC);
    if(sink>=0 && dup2(sink,STDIN_FILENO)>=0 &&
       dup2(STDERR_FILENO,STDOUT_FILENO)>=0) {
        if(sink!=STDERR_FILENO)close(sink);
        return true;
    }
    int error=errno;
    if(sink>=0)close(sink);
    close(*reader);close(*writer);errno=error;return false;
}
static int backend_stdio(Editor *e,int reader,int writer) {
    Connection input={.fd=reader,.interrupted=&interrupted};json_tokener *tok=request_parser();
    if(e->safety_mode){input.idle=idle_checkpoint;input.context=e;}
    int status=0;
    while(!e->quit && !interrupted) {
        char *line=protocol_read_line(&input);
        if(!line) {
            if(errno && !interrupted){perror("cpymacs: backend input");status=1;}
            break;
        }
        json_object *response=parse_request(e,tok,line,input.frame_length);free(line);
        const char *text=json_object_to_json_string_ext(response,JSON_C_TO_STRING_PLAIN);
        bool ok=protocol_write_line(writer,text,strlen(text),&interrupted);
        if(!ok && !interrupted){perror("cpymacs: backend output");status=1;}
        json_object_put(response);if(!ok)break;
    }
    json_tokener_free(tok);free(input.input);return status;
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
static void remove_listener(const char *path,const struct stat *bound) {
    struct stat st;
    if(lstat(path,&st)!=0){if(errno!=ENOENT)perror("cpymacs: stat socket");return;}
    if(!S_ISSOCK(st.st_mode) || st.st_ino!=bound->st_ino || st.st_dev!=bound->st_dev) {
        editor_diagnostic("Server socket path changed; leaving replacement alone");return;
    }
    if(unlink(path)!=0)perror("cpymacs: remove socket");
}
static int backend_server(Editor *e,const char *path) {
    struct sockaddr_un addr;memset(&addr,0,sizeof addr);addr.sun_family=AF_UNIX;
    if(strlen(path)>=sizeof addr.sun_path){fputs("cpymacs: socket path too long\n",stderr);return 1;}strcpy(addr.sun_path,path);
    struct stat st;if(lstat(path,&st)==0){editor_diagnostic("socket path already exists; refusing to replace it");return 1;}
    int listener=socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);if(listener<0){perror("socket");return 1;}
    mode_t old=umask(0177);int bound=bind(listener,(struct sockaddr*)&addr,sizeof addr);umask(old);
    if(bound<0){perror("bind");close(listener);return 1;}
    if(lstat(path,&st)!=0 || !S_ISSOCK(st.st_mode) || st.st_uid!=geteuid()) {
        editor_diagnostic("Cannot verify server socket");close(listener);return 1;
    }
    if(listen(listener,16)<0){perror("listen");close(listener);remove_listener(path,&st);return 1;}
    Peer peers[32];for(int i=0;i<32;i++){memset(&peers[i],0,sizeof peers[i]);peers[i].fd=-1;}
    char notice[192];snprintf(notice,sizeof notice,"listening on %s",path);editor_diagnostic(notice);json_tokener *tok=request_parser();
    while(!interrupted) {
        struct pollfd fds[33];fds[0]=(struct pollfd){listener,e->quit?0:POLLIN,0};bool pending=false;
        for(int i=0;i<32;i++){short events=e->quit||peers[i].read_closed?0:POLLIN;if(peers[i].out_len>peers[i].out_sent){events|=POLLOUT;pending=true;}fds[i+1]=(struct pollfd){peers[i].fd,events,0};}
        if(e->quit && !pending)break;
        int n=poll(fds,33,250);if(n<0){if(errno==EINTR)continue;break;}
        if(!n && e->safety_mode)idle_checkpoint(e);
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
    for(int i=0;i<32;i++)peer_close(&peers[i]);json_tokener_free(tok);close(listener);remove_listener(path,&st);return 0;
}
static int run_editor(int argc,char **argv,char **files,char **forward,char *exe) {
    if(!setlocale(LC_ALL,""))setlocale(LC_ALL,"C.UTF-8");
    if(MB_CUR_MAX==1)setlocale(LC_CTYPE,"C.UTF-8");
    bool backend=false,no_python=false,no_user=false;const char *server=NULL,*connect=NULL;
    bool safety_mode=false,mode_option=false;
    const char *color_policy=getenv("CPYMACS_TUI_COLORS");
    const char *cursor_policy=getenv("CPYMACS_TUI_CURSOR");
    const char *mouse_policy=getenv("CPYMACS_TUI_MOUSE");
    bool tui_option=false;
    char *configs[32];int config_count=0;int file_count=0;
    int forward_count=0;bool positional=false;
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
        else if(!positional && (!strcmp(s,"--fast")||!strcmp(s,"--safety"))) {
            bool selected=!strcmp(s,"--safety");
            if(mode_option && selected!=safety_mode){fputs("cpymacs: --fast and --safety are mutually exclusive\n",stderr);return 2;}
            mode_option=true;safety_mode=selected;forward[forward_count++]=argv[i];
        }
        else if(!positional && (!strcmp(s,"--backend")||!strcmp(s,"--batch")))backend=true;
        else if(!positional && (!strcmp(s,"--server")||!strcmp(s,"--connect")||!strcmp(s,"--config"))) {
            if(i+1==argc){fprintf(stderr,"cpymacs: %s requires a value\n",s);return 2;}
            if(!strcmp(s,"--server"))server=argv[++i];else if(!strcmp(s,"--connect"))connect=argv[++i];
            else{if(config_count==32){fputs("Too many configuration files\n",stderr);return 2;}forward[forward_count++]=argv[i];configs[config_count++]=argv[++i];forward[forward_count++]=argv[i];}
        }else if(!positional && (!strcmp(s,"--no-user-config")||!strcmp(s,"-q"))){no_user=true;forward[forward_count++]=argv[i];}
        else if(!positional && !strcmp(s,"--no-python")){no_python=true;forward[forward_count++]=argv[i];}
        else if(!positional && !strcmp(s,"--version")){puts("cpymacs " CPYMACS_VERSION);return 0;}
        else if(!positional && !strcmp(s,"--help")){usage();return 0;}
        else if(!positional && s[0]=='-'){editor_diagnostic("unknown option:");editor_diagnostic(s);return 2;}
        else{files[file_count++]=argv[i];forward[forward_count++]=argv[i];}
    }
    if(tui_option && (backend || server)) {fputs("cpymacs: terminal options are frontend-local\n",stderr);return 2;}
    if(backend && server) {fputs("cpymacs: --backend/--batch and --server are mutually exclusive\n",stderr);return 2;}
    if(connect && (backend||server||config_count||no_python||no_user||mode_option)){fputs("cpymacs: --connect cannot change backend configuration or mode\n",stderr);return 2;}
    if(!mode_option && !connect) {
        const char *mode=getenv("CPYMACS_MODE");
        if(mode && *mode) {
            if(!strcmp(mode,"safety"))safety_mode=true;
            else if(strcmp(mode,"fast")){fputs("cpymacs: CPYMACS_MODE must be fast or safety\n",stderr);return 2;}
        }
    }
    /* A file-size quota is an ordinary EFBIG failure, not a reason to
       terminate with unsaved buffers. Python subprocesses restore SIGXFSZ. */
    signal(SIGXFSZ,SIG_IGN);
    signal(SIGPIPE,SIG_IGN);
    if(backend||server) {
        int reader=STDIN_FILENO,writer=STDOUT_FILENO;
        if(backend && !no_python && !reserve_protocol(&reader,&writer)) {
            perror("cpymacs: reserve protocol descriptors");return 1;
        }
        Editor e;editor_init(&e);e.safety_mode=safety_mode;for(int i=0;i<config_count;i++)e.config_paths[e.config_count++]=configs[i];
        char *python=python_path(exe);if(!no_python && !plugins_init(&e,python,!no_user))editor_diagnostic(e.message);free(python);
        for(int i=0;i<file_count;i++)if(!editor_open(&e,files[i]))editor_diagnostic(e.message);
        struct sigaction action={0};action.sa_handler=stop_handler;sigemptyset(&action.sa_mask);
        sigaction(SIGTERM,&action,NULL);sigaction(SIGINT,&action,NULL);sigaction(SIGHUP,&action,NULL);
        int status=server?backend_server(&e,server):backend_stdio(&e,reader,writer);
        editor_recovery_finish(&e,e.quit);editor_destroy(&e);
        if(reader!=STDIN_FILENO){close(reader);close(writer);}
        return status;
    }
    TermColors checked_mode;
    if(!term_colors_parse(color_policy,&checked_mode)) {fputs("cpymacs: --tui-colors must be auto, truecolor, 256, or mono\n",stderr);return 2;}
    if(cursor_policy && strcmp(cursor_policy,"block") && strcmp(cursor_policy,"terminal")) {fputs("cpymacs: --tui-cursor must be block or terminal\n",stderr);return 2;}
    if(mouse_policy && strcmp(mouse_policy,"terminal") && strcmp(mouse_policy,"editor")) {fputs("cpymacs: --tui-mouse must be terminal or editor\n",stderr);return 2;}
    if(!isatty(STDIN_FILENO) || !isatty(STDOUT_FILENO)) {
        fputs("cpymacs: terminal frontend needs a TTY; use --batch for JSON Lines\n",stderr);
        return 2;
    }
    Connection connection;if(!connection_open(&connection,connect,exe,forward,forward_count)){perror("cpymacs connection");return 1;}
    if(connect)for(int i=0;i<file_count;i++){json_object *r=request_new("open");json_set_string(r,"path",files[i]);json_object *resp=connection_request(&connection,r);json_object_put(r);if(!resp || !jbool(resp,"ok",false)){
        editor_diagnostic(json_string(resp,"error","Cannot open file on backend"));
        if(resp)json_object_put(resp);
        connection_close(&connection);return 1;
    }json_object_put(resp);}
    int result=tui_run(&connection,color_policy,cursor_policy,mouse_policy);
    if(!connection_close(&connection) && !result)result=1;
    return result;
}

int main(int argc,char **argv) {
    char **files=xmalloc((size_t)argc*sizeof(*files));
    char **forward=xmalloc((size_t)argc*sizeof(*forward));
    char *exe=exe_path(argv[0]);
    int status=run_editor(argc,argv,files,forward,exe);
    free(files);free(forward);free(exe);
    return status;
}
