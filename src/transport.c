#define _POSIX_C_SOURCE 200809L
#include "transport.h"
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <sys/uio.h>
#include <poll.h>
#include <unistd.h>
#include <errno.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>

json_object *json_field(json_object *o,const char *key){json_object *v=NULL;if(o)json_object_object_get_ex(o,key,&v);return v;}
const char *json_string(json_object *o,const char *key,const char *fallback){json_object *v=json_field(o,key);return v && json_object_is_type(v,json_type_string)?json_object_get_string(v):fallback;}
int64_t json_int(json_object *o,const char *key,int64_t fallback){json_object *v=json_field(o,key);return v && json_object_is_type(v,json_type_int)?json_object_get_int64(v):fallback;}
bool jbool(json_object *o,const char *key,bool fallback){json_object *v=json_field(o,key);return v && json_object_is_type(v,json_type_boolean)?json_object_get_boolean(v)!=0:fallback;}
void json_set_string(json_object *o,const char *key,const char *value){json_object_object_add(o,key,json_object_new_string(value?value:""));}
void json_set_int(json_object *o,const char *key,int64_t value){json_object_object_add(o,key,json_object_new_int64(value));}
json_object *request_new(const char *op){json_object *r=json_object_new_object();json_set_string(r,"op",op);return r;}
bool protocol_write(int fd,const char *s,size_t n){while(n){ssize_t k=write(fd,s,n);if(k<0 && errno==EINTR)continue;if(k<=0)return false;s+=k;n-=(size_t)k;}return true;}
/* A signal can interrupt a large write after some bytes have already been
 * accepted. Check the flag on short writes as well as EINTR, before retrying.
 * Frontend sends must stay cancellable even when the backend stops reading. */
static bool write_frame(int fd,const char *s,size_t n,const volatile sig_atomic_t *stop,bool socket_output) {
    struct iovec parts[2]={{(void *)s,n},{(void *)"\n",1}};
    for(;;) {
        if(stop && *stop){errno=EINTR;return false;}
        ssize_t written;
        if(socket_output) {
            struct msghdr msg={.msg_iov=parts,.msg_iovlen=2};
            written=sendmsg(fd,&msg,MSG_DONTWAIT);
        } else written=writev(fd,parts,2);
        if(written<0 && errno==EINTR)continue;
        if(written<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) {
            struct pollfd ready={.fd=fd,.events=POLLOUT};
            if(poll(&ready,1,250)<0 && errno!=EINTR)return false;
            continue;
        }
        if(written<=0)return false;
        if((size_t)written>parts[0].iov_len)return true;
        parts[0].iov_base=(char *)parts[0].iov_base+written;
        parts[0].iov_len-=(size_t)written;
    }
}
bool protocol_write_line(int fd,const char *s,size_t n,const volatile sig_atomic_t *stop) {
    return write_frame(fd,s,n,stop,false);
}
char *protocol_read_line(Connection *c) {
    size_t searched=0;
    for(;;) {
        if(c->interrupted && *c->interrupted){errno=EINTR;return NULL;}
        if(c->length>searched){char *lf=memchr(c->input+c->start+searched,'\n',c->length-searched);if(lf){size_t n=(size_t)(lf-c->input-c->start);if(n>CP_MAX_FRAME){errno=EMSGSIZE;return NULL;}char *line=malloc(n+1);if(!line)return NULL;memcpy(line,c->input+c->start,n);line[n]=0;c->frame_length=n;c->start+=n+1;c->length-=n+1;if(!c->length)c->start=0;return line;}searched=c->length;}
        if(c->length>CP_MAX_FRAME){errno=EMSGSIZE;return NULL;}
        /* Consume queued frames by advancing an offset. Compact only when
         * reading more bytes, rather than moving the tail after every frame. */
        if(c->start){memmove(c->input,c->input+c->start,c->length);c->start=0;}
        if(c->capacity-c->length<4096){size_t cap=c->capacity?c->capacity*2:8192;if(cap>CP_MAX_FRAME+1)cap=CP_MAX_FRAME+1;char *buf=realloc(c->input,cap);if(!buf)return NULL;c->input=buf;c->capacity=cap;}
        if(c->interrupted){
            /* A signal can arrive between checking its flag and waiting for
             * input. Bound that wait so an idle backend still stops promptly. */
            struct pollfd ready={.fd=c->fd,.events=POLLIN};
            int status=poll(&ready,1,250);
            if(*c->interrupted){errno=EINTR;return NULL;}
            if(status==0){if(c->idle)c->idle(c->context);continue;}
            if(status<0 && errno==EINTR)continue;
            if(status<0)return NULL;
            if(ready.revents&POLLNVAL){errno=EBADF;return NULL;}
        }
        ssize_t n=read(c->fd,c->input+c->length,c->capacity-c->length);
        if(n<0 && errno==EINTR)continue;
        if(n<0)return NULL;
        if(!n){errno=c->length?EPROTO:0;return NULL;}
        c->length+=(size_t)n;
    }
}
bool connection_open(Connection *c,const char *path,const char *executable,char **args,int argc) {
    memset(c,0,sizeof(*c));c->fd=-1;signal(SIGPIPE,SIG_IGN);
    if(path) {
        struct sockaddr_un address;memset(&address,0,sizeof address);address.sun_family=AF_UNIX;
        if(strlen(path)>=sizeof address.sun_path){errno=ENAMETOOLONG;return false;}strcpy(address.sun_path,path);
        c->fd=socket(AF_UNIX,SOCK_STREAM,0);if(c->fd<0)return false;
        if(connect(c->fd,(struct sockaddr *)&address,sizeof address)!=0){close(c->fd);c->fd=-1;return false;}fcntl(c->fd,F_SETFD,FD_CLOEXEC);return true;
    }
    int fds[2];if(socketpair(AF_UNIX,SOCK_STREAM,0,fds)!=0)return false;
    pid_t child=fork();if(child<0){close(fds[0]);close(fds[1]);return false;}
    if(child==0) {
        close(fds[0]);if(dup2(fds[1],STDIN_FILENO)<0 || dup2(fds[1],STDOUT_FILENO)<0)_exit(126);if(fds[1]>2)close(fds[1]);
        char **argv=calloc((size_t)argc+3,sizeof(char*));if(!argv)_exit(126);argv[0]=(char*)executable;argv[1]="--backend";for(int i=0;i<argc;i++)argv[i+2]=args[i];execv(executable,argv);perror("cpymacs backend");_exit(127);
    }
    close(fds[1]);c->fd=fds[0];c->child=child;fcntl(c->fd,F_SETFD,FD_CLOEXEC);return true;
}
json_object *connection_request(Connection *c,json_object *request) {
    const char *s=json_object_to_json_string_ext(request,JSON_C_TO_STRING_PLAIN);size_t n=strlen(s);
    if(n>CP_MAX_FRAME){errno=EMSGSIZE;return NULL;}
    if(!write_frame(c->fd,s,n,c->interrupted,true))return NULL;
    char *line=protocol_read_line(c);
    c->pending_reply=!line && errno==EINTR;
    if(!line){if(!errno)errno=ECONNRESET;return NULL;}
    json_object *response=json_tokener_parse(line);free(line);
    if(!response || !json_object_is_type(json_field(response,"ok"),json_type_boolean)) {
        if(response)json_object_put(response);
        errno=EPROTO;return NULL;
    }
    return response;
}
bool connection_close(Connection *c) {
    if(c->child>0 && c->fd>=0 && c->pending_reply) {
        /* A signal interrupted the frontend after a complete request. Stop
         * sending, but let the private backend finish the in-flight response
         * and run normal EOF recovery without a spurious broken pipe. */
        if(shutdown(c->fd,SHUT_WR)==0) {
            char data[8192];
            for(;;) {
                ssize_t n=read(c->fd,data,sizeof data);
                if(n<0 && errno==EINTR)continue;
                if(n<=0 || memchr(data,'\n',(size_t)n))break;
            }
        }
    }
    if(c->fd>=0)close(c->fd);
    free(c->input);c->input=NULL;c->fd=-1;
    if(c->child<=0)return true;
    int status;
    pid_t child;
    do{child=waitpid(c->child,&status,0);}while(child<0 && errno==EINTR);
    c->child=0;
    if(child<0){perror("cpymacs: wait for backend");return false;}
    if(WIFEXITED(status) && WEXITSTATUS(status)==0)return true;
    if(WIFEXITED(status))fprintf(stderr,"cpymacs: backend exited with status %d\n",WEXITSTATUS(status));
    else if(WIFSIGNALED(status))fprintf(stderr,"cpymacs: backend terminated by signal %d\n",WTERMSIG(status));
    return false;
}
