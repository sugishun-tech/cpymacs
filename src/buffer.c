#define _POSIX_C_SOURCE 200809L
#define _XOPEN_SOURCE 700
#include "editor.h"
#include "indent.h"
#include "safety.h"
#include "recovery.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <wchar.h>
#include <limits.h>
#include <sys/types.h>
#include <sys/file.h>
#include <time.h>
#include <openssl/evp.h>
#ifdef __linux__
#include <sys/xattr.h>
#endif

Buffer *editor_buffer(Editor *e) { return e->buffers[e->current]; }
Buffer *editor_by_id(Editor *e,int id) { for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]->id==id) return e->buffers[i]; return NULL; }
/* stderr may share the raw terminal with the frontend. Do not write
 * controls obtained from paths, arguments or Python exception messages. */
void editor_diagnostic(const char *message) {
    fputs("cpymacs: ",stderr);
    for(size_t i=0,n=strlen(message);i<n;) {
        size_t k;uint32_t cp=utf8_decode(message+i,n-i,&k);
        if(cp<32 || (cp>=127 && cp<=159) || (k==1 && cp>127))
            fprintf(stderr,"\\x%02x",(unsigned char)message[i]);
        else fwrite(message+i,1,k,stderr);
        i+=k;
    }
    fputc('\n',stderr);
}
void editor_message(Editor *e,const char *fmt,...) {
    va_list ap;va_start(ap,fmt);int n=vsnprintf(e->message,sizeof e->message,fmt,ap);va_end(ap);
    size_t length=n<0?0:(size_t)n;if(length>=sizeof e->message)length=sizeof e->message-1;
    e->message[utf8_complete_prefix(e->message,length)]=0;
}
void editor_switch(Editor *e,Buffer *b) {
    for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]==b) { Pane *pane=&e->panes[e->active_pane];
        if(pane->buffer!=b->id)*pane=(Pane){.buffer=b->id,.point=b->point,.previous_buffer=pane->buffer};
        if(!e->close_mode)b->last_selected=++e->selection_serial;
        e->current=(int)i;return; }
}
/* C-x b RET prefers a recent buffer that isn't already on screen. Keep
   creation order intact for next-buffer and for plugins enumerating buffers. */
Buffer *editor_other_buffer(Editor *e,const Buffer *skip) {
    Buffer *best=NULL;bool visible=false;
    for(size_t i=0;i<e->buffer_count;i++) {
        Buffer *candidate=e->buffers[i];if(candidate==skip)continue;
        bool shown=false;
        for(int j=0;j<e->pane_count;j++)if(e->panes[j].buffer==candidate->id){shown=true;break;}
        if(best && !best->completion_list && candidate->completion_list)continue;
        if(!best || (best->completion_list && !candidate->completion_list) ||
           (visible && !shown) || (visible==shown && candidate->last_selected>best->last_selected)) {
            best=candidate;visible=shown;
        }
    }
    return best;
}
/* Commands and completion identify buffers by display name. Keep names
 * unique even for an unsaved scratch buffer and a file with the same leaf. */
static char *unique_name(Editor *e,const Buffer *self,const char *base) {
    size_t capacity=strlen(base)+24;
    char *name=xmalloc(capacity);strcpy(name,base);
    for(unsigned n=2;;n++) {
        size_t i=0;
        while(i<e->buffer_count && (e->buffers[i]==self || strcmp(e->buffers[i]->name,name)))i++;
        if(i==e->buffer_count)return name;
        snprintf(name,capacity,"%s<%u>",base,n);
    }
}
Buffer *editor_new_buffer(Editor *e,const char *name) {
    if(e->buffer_count>=CP_MAX_BUFFERS) { editor_message(e,"Buffer limit reached"); return NULL; }
    Buffer *b=xmalloc(sizeof(*b)); memset(b,0,sizeof(*b)); text_init(&b->text,"",0);
    b->name=unique_name(e,NULL,name); b->id=++e->next_id; b->tab_width=b->indent_width=4;
    strcpy(b->mode,"fundamental-mode"); b->syntax.name=xstrdup("text");
    b->syntax.keywords=xstrdup(""); b->syntax.builtins=xstrdup("");
    e->buffers[e->buffer_count++]=b; return b;
}
void editor_init(Editor *e) {
    memset(e,0,sizeof(*e)); e->rows=24; e->cols=80; e->show_highlight=true;
    strcpy(e->theme,"cyberpunk");
    unsigned long c[]=CP_CYBERPUNK_COLORS;
    memcpy(e->colors,c,sizeof c); e->pane_count=1;
    Buffer *b=editor_new_buffer(e,"*scratch*"); e->panes[0].buffer=b->id;
    b->last_selected=++e->selection_serial;
    editor_windows_init(e);
    editor_default_bindings(e);
    editor_message(e,"cpymacs | C-x C-f open | C-x C-s save | C-x C-c quit | M-x commands");
}
void editor_clear_history(Buffer *b) {
    for(size_t j=0;j<b->history_len;j++)text_discard(b->history[j].inactive);
    b->history_len=b->history_pos=0;
}
unsigned char editor_selection(const Buffer *b) {
    return (unsigned char)(b->has_mark | (b->mark_active<<1) |
                           ((b->selection_origin==CP_SELECTION_MOUSE)<<2));
}
static void free_buffer(Buffer *b) {
    editor_safety_destroy(b);
    editor_indent_destroy(b);
    editor_lex_destroy(b);
    text_free(&b->text);free(b->path);free(b->name);free(b->directory);
    free(b->syntax.name);free(b->syntax.keywords);free(b->syntax.builtins);free(b->lex_states);
    editor_clear_history(b);
    free(b->completion_list);free(b->history);free(b);
}
void editor_drop_buffer(Editor *e,Buffer *b) {
    if(plugins_in_hook()){editor_message(e,"Cannot close buffers from an editor hook");return;}
    if(e->buffer_count==1)editor_new_buffer(e,"*scratch*");
    Buffer *fallback=editor_other_buffer(e,b),*selected=editor_buffer(e);
    if(!fallback)return;
    for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id) {
        Buffer *previous=editor_by_id(e,e->panes[i].previous_buffer);
        if(!previous || previous==b)previous=fallback;
        e->panes[i]=(Pane){.buffer=previous->id,.point=previous->point};
        if(i==e->active_pane)selected=previous;
    }
    for(size_t i=0;i<e->buffer_count;i++)if(e->buffers[i]==b){memmove(e->buffers+i,e->buffers+i+1,(e->buffer_count-i-1)*sizeof(Buffer*));e->buffer_count--;break;}
    editor_recovery_forget(e,b);free_buffer(b);editor_switch(e,selected);
}
void editor_destroy(Editor *e) {
    editor_recovery_destroy(e);
    plugins_shutdown(e);
    editor_clear_completions(e);
    for(size_t i=0;i<e->history_count;i++)free(e->file_history[i]);
    for(size_t i=0;i<e->buffer_count;i++)free_buffer(e->buffers[i]);
    for(int i=0;i<e->kill_count;i++)free(e->kill_ring[i]);
    for(size_t i=0;i<e->macro_len;i++)free(e->macro_keys[i]);free(e->macro_keys);
    free(e->bindings);
}
static size_t relocate(size_t point,size_t at,size_t removed,size_t added,bool right) {
    if(point<at || (point==at && !right)) return point;
    if(point<=at+removed) return at+added;
    return point-removed+added;
}
void editor_relocate_panes(Editor *e,Buffer *b,size_t at,size_t removed,size_t added) {
    /* Inactive windows keep independent insertion points, but these are still
       markers in the same text. Leaving raw byte offsets behind can place a
       later window switch inside a newly inserted UTF-8 code point. */
    for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id)
        e->panes[i].point=relocate(e->panes[i].point,at,removed,added,true);
    for(int i=0;i<e->completion.saved_count;i++){
        Pane *saved=&e->completion.original[i];
        if(saved->buffer==b->id)saved->point=relocate(saved->point,at,removed,added,true);
    }
    /* Save hooks may edit while the original layout is parked behind a
       confirmation or diff preview. Its points remain text markers too. */
    if(e->close_mode)for(int i=0;i<e->close_origin_count;i++)
        if(e->close_origin_views[i].buffer==b->id)
            e->close_origin_views[i].point=relocate(e->close_origin_views[i].point,at,removed,added,true);
}
/* Reverse a nearby width checkpoint without rescanning a very long line.
   Tab widths depend on their starting column, so they deliberately use the
   existing forward scanner instead of guessing. */
static bool column_before_checkpoint(Buffer *b,const ColumnCache *cache,size_t point,size_t *column) {
    if(!cache->valid || point<cache->line_start || point>cache->point || cache->point-point>4096)return false;
    char chunk[4096];size_t length=cache->point-point,width=0;text_copy(&b->text,point,length,chunk);
    for(size_t i=0;i<length;) {
        if((unsigned char)chunk[i]>=32 && (unsigned char)chunk[i]<127){width++;i++;continue;}
        size_t used;uint32_t c=utf8_decode(chunk+i,length-i,&used);if(c=='\t' || c=='\n' || c=='\r')return false;
        int w=wcwidth((wchar_t)c);if(w<0)w=c<32 || c==127?2:1;width+=(size_t)w;i+=used;
    }
    if(width>cache->column)return false;*column=cache->column-width;return true;
}
static void checkpoint_before_edit(Buffer *b,ColumnCache *cache,size_t at,size_t removed) {
    size_t column;
    if(removed && cache->point>at && cache->point-at<=removed && column_before_checkpoint(b,cache,at,&column)) {
        cache->point=at;cache->column=column;
    }
}
static bool replace_text(Editor *e,size_t at,size_t count,const char *s,size_t n,bool notify) {
    Buffer *b=editor_buffer(e); size_t size=text_size(&b->text);
    if(b->readonly) { editor_message(e,"Buffer is read-only"); return false; }
    if(at>size || count>size-at || !text_boundary(&b->text,at) || !text_boundary(&b->text,at+count) || !utf8_valid(s,n)) { editor_message(e,"Invalid UTF-8 edit or byte boundary"); return false; }
    if(!count && !n) return true;
    /* All appends on the abandoned redo branch form a suffix. No live
       piece before that branch refers to it. Keep capacity for reuse. */
    Text *t=&b->text;
    size_t append_start=b->history_pos<b->history_len?
        b->history[b->history_pos].append_start:t->added_len;
    if(n>SIZE_MAX-append_start-1 || n>SIZE_MAX-(size-count)-1) {
        editor_message(e,"Edit exceeds the text size limit");return false;
    }
    for(size_t j=b->history_pos;j<b->history_len;j++)text_discard(b->history[j].inactive);
    t->added_len=append_start;
    b->history_len=b->history_pos;
    if(b->history_len==b->history_cap) { b->history_cap=b->history_cap ? b->history_cap*2 : 64; b->history=xrealloc(b->history,b->history_cap*sizeof(Edit)); }
    Edit *d=&b->history[b->history_len++]; memset(d,0,sizeof(*d));
    d->at=at;d->removed_len=count;d->added_len=n;d->append_start=append_start;
    d->before_selection=editor_selection(b);
    d->before_point=b->point; d->before_mark=b->mark; d->group=e->group;
    d->before_state=b->state; d->after_state=++e->next_state;
    checkpoint_before_edit(b,&b->column_cache,at,count);
    checkpoint_before_edit(b,&b->seek_cache,at,count);
    editor_lex_invalidate(b,at);
    if(count)text_exchange(t,at,count,&d->inactive);
    /* Boundaries, size and UTF-8 were checked before detaching anything. */
    if(n && !text_insert(t,at,s,n)) {
        if(count)text_exchange(t,at,0,&d->inactive);
        b->history_len--;editor_message(e,"Insertion failed");return false;
    }
    editor_relocate_panes(e,b,at,count,n);
    b->point=relocate(b->point,at,count,n,true); b->mark=relocate(b->mark,at,count,n,false);
    d->after_point=b->point; d->after_mark=b->mark;
    b->state=d->after_state; b->revision++; b->history_pos=b->history_len;
    b->mark_active=false; b->goal_valid=false;
    d->after_selection=editor_selection(b);
    if(notify)plugins_event(e,"text_changed"); return true;
}
bool editor_replace(Editor *e,size_t at,size_t count,const char *s,size_t n) {
    return replace_text(e,at,count,s,n,true);
}
bool editor_replace_deferred(Editor *e,size_t at,size_t count,const char *s,size_t n) {
    return replace_text(e,at,count,s,n,false);
}
bool editor_insert(Editor *e,const char *s,size_t n) {
    Buffer *b=editor_buffer(e);size_t at=b->point,removed=0;
    /* Mouse selections follow ordinary text-field typing semantics. Keyboard
       marks remain available to the Emacs commands and are not delete-on-type. */
    if(n && b->selection_origin==CP_SELECTION_MOUSE && b->has_mark && b->mark_active) {
        at=b->point<b->mark?b->point:b->mark;
        removed=(b->point>b->mark?b->point:b->mark)-at;
    }
    return editor_replace(e,at,removed,s,n);
}
static bool set_text(Editor *e,const char *s,size_t n,bool notify) {
    Buffer *b=editor_buffer(e); size_t size=text_size(&b->text),head=0,tail=0;
    if(!utf8_valid(s,n)) { editor_message(e,"Text must be UTF-8 without NUL bytes"); return false; }
    /* Formatters commonly return almost unchanged large files. Compare in
       bounded blocks without allocating a second full copy of the old text. */
    char old[32768];size_t common=size<n?size:n;
    while(head<common) {
        size_t count=common-head;if(count>sizeof old)count=sizeof old;
        text_copy(&b->text,head,count,old);
        if(!memcmp(old,s+head,count)){head+=count;continue;}
        size_t i=0;while(i<count && old[i]==s[head+i])i++;head+=i;break;
    }
    while(head && head<n && ((unsigned char)s[head]&0xc0)==0x80) head--;
    while(tail<common-head) {
        size_t count=common-head-tail;if(count>sizeof old)count=sizeof old;
        text_copy(&b->text,size-tail-count,count,old);
        if(!memcmp(old,s+n-tail-count,count)){tail+=count;continue;}
        size_t i=0;while(i<count && old[count-i-1]==s[n-tail-i-1])i++;tail+=i;break;
    }
    while(tail && ((unsigned char)s[n-tail]&0xc0)==0x80) tail--;
    if(head==size && head==n) return true;
    return replace_text(e,head,size-head-tail,s+head,n-head-tail,notify);
}
bool editor_set_text(Editor *e,const char *s,size_t n) {
    return set_text(e,s,n,true);
}
bool editor_set_text_deferred(Editor *e,const char *s,size_t n) {
    return set_text(e,s,n,false);
}
static char *expand_path(const char *path) {
    if(path[0]=='~' && (path[1]=='/' || !path[1])) {
        const char *home=getenv("HOME"); if(!home) home=".";
        size_t n=strlen(home)+strlen(path)+2; char *s=xmalloc(n); snprintf(s,n,"%s%s",home,path+1); return s;
    }
    return xstrdup(path);
}
static char *absolute_path(const char *path) {
    char *s=expand_path(path); char *resolved=realpath(s,NULL);
    if(resolved) { free(s); return resolved; }
    /* realpath cannot resolve a not-yet-created final component. Resolve its
       directory so ./name, dir/../name and symlinked parents still identify
       the same unsaved buffer, including after the first successful save. */
    char *slash=strrchr(s,'/'),*parent;
    const char *base=slash?slash+1:s;
    if(slash) {
        size_t n=(size_t)(slash-s);parent=xmalloc(n+2);
        if(n){memcpy(parent,s,n);parent[n]=0;}else strcpy(parent,"/");
    } else parent=xstrdup(".");
    resolved=realpath(parent,NULL);free(parent);
    if(resolved && *base) {
        size_t n=strlen(resolved)+strlen(base)+2;char *out=xmalloc(n);
        snprintf(out,n,"%s%s%s",resolved,!strcmp(resolved,"/")?"":"/",base);
        free(resolved);free(s);return out;
    }
    free(resolved);
    if(s[0]=='/') return s;
    char cwd[PATH_MAX]; if(!getcwd(cwd,sizeof cwd)) return s;
    size_t n=strlen(s)+strlen(cwd)+2; char *out=xmalloc(n); snprintf(out,n,"%s/%s",cwd,s); free(s); return out;
}
static bool unresolved_symlink(const char *path) {
    /* Canonical names must never become replacement symlinks on save. */
    struct stat st;return lstat(path,&st)==0 && S_ISLNK(st.st_mode);
}
/* A new buffer can predate its parent directory. Once that parent exists,
 * different spellings (including ../) may name the same directory entry.
 * Compare parents only for matching leaves, without following the leaf. */
static bool same_destination(const char *a,const char *b) {
    if(!strcmp(a,b))return true;
    const char *left=strrchr(a,'/'),*right=strrchr(b,'/');
    if(!left || !right || strcmp(left,right))return false;
    char *first=xstrdup(a),*second=xstrdup(b);
    first[left-a+1]=0;second[right-b+1]=0;
    struct stat x,y;
    bool same=stat(first,&x)==0 && stat(second,&y)==0 &&
              x.st_dev==y.st_dev && x.st_ino==y.st_ino;
    free(first);free(second);return same;
}
/* Installing a verified temporary with rename/link can change ctime. */
static bool same_except_ctime(const struct stat *a,const struct stat *b) {
    return a->st_dev==b->st_dev && a->st_ino==b->st_ino && a->st_size==b->st_size
        && a->st_mode==b->st_mode && a->st_uid==b->st_uid && a->st_gid==b->st_gid
        && a->st_nlink==b->st_nlink
        && a->st_mtim.tv_sec==b->st_mtim.tv_sec && a->st_mtim.tv_nsec==b->st_mtim.tv_nsec;
}
static bool same_file_state(const struct stat *a,const struct stat *b) {
    return same_except_ctime(a,b)
        && a->st_ctim.tv_sec==b->st_ctim.tv_sec && a->st_ctim.tv_nsec==b->st_ctim.tv_nsec;
}
static bool digest_bytes(const void *data,size_t length,unsigned char digest[32]) {
    if(EVP_Digest(data,length,digest,NULL,EVP_sha256(),NULL)==1)return true;
    errno=EIO;return false;
}
static bool write_bytes(int fd,const char *s,size_t n) {
    while(n) {
        ssize_t done=write(fd,s,n);
        if(done<0 && errno==EINTR)continue;
        if(done<=0){if(!done)errno=EIO;return false;}
        s+=(size_t)done;n-=(size_t)done;
    }
    return true;
}
/* A bounded streaming pass can fingerprint an old file and make its backup
 * simultaneously. No second in-memory copy of the file is kept. */
static bool copy_digest(int source,int destination,unsigned char digest[32]) {
    if(lseek(source,0,SEEK_SET)<0)return false;
    EVP_MD_CTX *ctx=EVP_MD_CTX_new();
    if(!ctx){errno=ENOMEM;return false;}
    bool ok=EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1;int error=ok?0:EIO;
    char block[65536];
    while(ok) {
        ssize_t n=read(source,block,sizeof block);
        if(n<0 && errno==EINTR)continue;
        if(n<0){error=errno;ok=false;break;}
        if(!n)break;
        if(EVP_DigestUpdate(ctx,block,(size_t)n)!=1){error=EIO;ok=false;break;}
        if(destination>=0 && !write_bytes(destination,block,(size_t)n)){error=errno;ok=false;}
    }
    if(ok && EVP_DigestFinal_ex(ctx,digest,NULL)!=1){error=EIO;ok=false;}
    EVP_MD_CTX_free(ctx);if(!ok)errno=error;return ok;
}
/* Byte-for-byte verification uses the piece table independently of text_write;
 * corruption, missing BOMs, partial writes and extra trailing bytes all fail. */
static bool verify_text_file(int fd,Buffer *b,unsigned char digest[32]) {
    if(lseek(fd,0,SEEK_SET)<0)return false;
    EVP_MD_CTX *ctx=digest?EVP_MD_CTX_new():NULL;
    if(digest && !ctx){errno=ENOMEM;return false;}
    bool ok=!ctx || EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1;int error=ok?0:EIO;
    char actual[65536],wanted[65536];size_t at=0,size=text_size(&b->text),prefix=b->bom?3:0;
    if(size>SIZE_MAX-prefix){ok=false;error=EFBIG;}
    size_t total=size+prefix;
    while(ok) {
        ssize_t got=read(fd,actual,sizeof actual);
        if(got<0 && errno==EINTR)continue;
        if(got<0){ok=false;error=errno;break;}
        if(!got){if(at!=total){ok=false;error=EIO;}break;}
        size_t n=(size_t)got;
        if(at>total || n>total-at){ok=false;error=EIO;break;}
        size_t bom_bytes=at<prefix?prefix-at:0;if(bom_bytes>n)bom_bytes=n;
        if(bom_bytes)memcpy(wanted,"\xef\xbb\xbf"+at,bom_bytes);
        if(n>bom_bytes)text_copy(&b->text,at+bom_bytes-prefix,n-bom_bytes,wanted+bom_bytes);
        if(memcmp(actual,wanted,n) || (ctx && EVP_DigestUpdate(ctx,actual,n)!=1)){ok=false;error=EIO;break;}
        at+=n;
    }
    if(ok && ctx && EVP_DigestFinal_ex(ctx,digest,NULL)!=1){ok=false;error=EIO;}
    EVP_MD_CTX_free(ctx);if(!ok)errno=error;return ok;
}
/* Descriptor-relative O_EXCL creation pins all transaction files to the same
 * already-open directory even if its pathname is concurrently moved. Names
 * need not be secret: O_NOFOLLOW|O_EXCL prevents precreated-link attacks. */
static int transaction_file(int directory,char name[96],mode_t mode) {
    static unsigned long serial;
    struct timespec stamp;if(clock_gettime(CLOCK_MONOTONIC,&stamp)!=0)return -1;
    for(unsigned attempt=0;attempt<128;attempt++) {
        snprintf(name,96,".cpymacs-%lu-%lx-%lx-%lx",(unsigned long)getpid(),
                 (unsigned long)stamp.tv_sec,(unsigned long)stamp.tv_nsec,++serial);
        int fd=openat(directory,name,O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,mode);
        if(fd>=0)return fd;
        name[0]=0; /* Never clean up an entry we did not create. */
        if(errno!=EEXIST)return -1;
    }
    errno=EEXIST;return -1;
}
static bool single_link_matches(int directory,const char *name,const struct stat *st) {
    struct stat named;
    if(fstatat(directory,name,&named,AT_SYMLINK_NOFOLLOW)!=0)return false;
    if(named.st_nlink!=1 || !same_file_state(st,&named)){errno=EBUSY;return false;}
    return true;
}
static bool preserve_metadata(int source,int target,const struct stat *original) {
    struct stat created;if(fstat(target,&created)!=0)return false;
    if((created.st_uid!=original->st_uid || created.st_gid!=original->st_gid)
       && fchown(target,original->st_uid,original->st_gid)!=0)return false;
    if(fchmod(target,original->st_mode & 07777)!=0)return false;
#ifdef __linux__
    /* Linux ACLs live in extended attributes as well. Fail closed if any
     * attribute cannot be preserved instead of silently changing access. */
    ssize_t length=flistxattr(source,NULL,0);
    if(length<0) {
        if(errno==ENOTSUP || errno==EOPNOTSUPP)return true;
        return false;
    }
    /* Remove attributes inherited from the directory but absent from the old
     * file, notably a newly introduced default POSIX ACL. */
    ssize_t inherited=flistxattr(target,NULL,0);
    if(inherited<0)return false;
    if(inherited) {
        char *extra=xmalloc((size_t)inherited);
        ssize_t received=flistxattr(target,extra,(size_t)inherited);
        if(received<0){int error=errno;free(extra);errno=error;return false;}
        bool ok=true;size_t at=0;
        while(ok && at<(size_t)received) {
            const char *name=extra+at,*end=memchr(name,0,(size_t)received-at);
            if(!end){errno=EIO;ok=false;break;}
            if(fgetxattr(source,name,NULL,0)<0) {
                if(errno!=ENODATA || fremovexattr(target,name)!=0){ok=false;break;}
            }
            at+=(size_t)(end-name)+1;
        }
        int error=errno;free(extra);if(!ok){errno=error;return false;}
    }
    if(length) {
        char *names=xmalloc((size_t)length);
        ssize_t received=flistxattr(source,names,(size_t)length);
        if(received<0){int error=errno;free(names);errno=error;return false;}
        size_t at=0;bool ok=true;
        while(ok && at<(size_t)received) {
            size_t remaining=(size_t)received-at;
            const char *name=names+at;const char *end=memchr(name,0,remaining);
            if(!end){errno=EIO;ok=false;break;}
            ssize_t n=fgetxattr(source,name,NULL,0);
            if(n<0){ok=false;break;}
            void *value=xmalloc(n?(size_t)n:1);
            ssize_t count=fgetxattr(source,name,value,(size_t)n);
            if(count!=n){if(count>=0)errno=EBUSY;ok=false;}
            else if(fsetxattr(target,name,value,(size_t)n,0)!=0)ok=false;
            free(value);at+=(size_t)(end-name)+1;
        }
        int error=errno;free(names);if(!ok){errno=error;return false;}
    }
#else
    (void)source;
#endif
    return true;
}
static bool directory_still_named(int fd,const char *path) {
    struct stat opened,named;
    if(fstat(fd,&opened)!=0 || lstat(path,&named)!=0)return false;
    if(!S_ISDIR(named.st_mode) || opened.st_dev!=named.st_dev || opened.st_ino!=named.st_ino) {
        errno=EBUSY;return false;
    }
    return true;
}
static bool source_unchanged(int source,const struct stat *before) {
    struct stat after;if(fstat(source,&after)!=0)return false;
    if(!same_file_state(before,&after)){errno=EBUSY;return false;}return true;
}
typedef struct {
    char name[176];
    struct stat file;
} BackupRecord;
static int open_backup_directory(int directory) {
    int backup=openat(directory,".cpymacs-backups",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if(backup<0)return -1;
    struct stat permissions;
    if(fstat(backup,&permissions)!=0 || permissions.st_uid!=geteuid() || (permissions.st_mode&0077)) {
        close(backup);errno=EPERM;return -1;
    }
    return backup;
}
static bool backup_still_named(int directory,const BackupRecord *record) {
    int backup=open_backup_directory(directory);
    if(backup<0)return false;
    bool ok=single_link_matches(backup,record->name,&record->file);
    int error=errno;
    if(close(backup)!=0 && ok)return false;
    if(!ok)errno=error;
    return ok;
}
static bool backup_previous(int directory,const char *path,int source,
                            const struct stat *original,const unsigned char *expected,
                            BackupRecord *record) {
    if(editor_private_mkdirat(directory,".cpymacs-backups")!=0 && errno!=EEXIST)return false;
    int backup=open_backup_directory(directory);
    if(backup<0)return false;
    unsigned char digest[32];
    char temporary[96]="";int target=transaction_file(backup,temporary,0600);bool ok=target>=0;
    int error=ok?0:errno;
    if(ok && fchmod(target,0600)!=0){error=errno;ok=false;}
    if(ok && !copy_digest(source,target,digest)){error=errno;ok=false;}
    if(ok && (!source_unchanged(source,original) || (expected && memcmp(expected,digest,32)))) {
        error=EBUSY;ok=false;
    }
    unsigned char backup_digest[32];
    if(ok && (!copy_digest(target,-1,backup_digest) || memcmp(backup_digest,digest,32))){error=EIO;ok=false;}
    struct stat snapshot;
    if(ok && (fsync(target)!=0 || fstat(target,&snapshot)!=0)){error=errno;ok=false;}
    if(target>=0 && close(target)!=0 && ok){error=errno;ok=false;}
    unsigned char identifier[32];char stem[168],older[176],newer[176];
    if(ok && !digest_bytes(path,strlen(path),identifier)){error=errno;ok=false;}
    if(ok) {
        const char *base=strrchr(path,'/');base=base?base+1:path;
        size_t length=strlen(base);if(length>96)length=utf8_complete_prefix(base,96);
        memcpy(stem,base,length);stem[length++]='-';
        for(size_t i=0;i<32;i++)snprintf(stem+length+i*2,3,"%02x",identifier[i]);
        /* Failed primary saves can be retried repeatedly. Do not let identical
         * snapshots consume all three older generations during those retries. */
        snprintf(newer,sizeof newer,"%s.1",stem);
        int latest=openat(backup,newer,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);bool duplicate=false;
        if(latest<0 && errno!=ENOENT){error=errno;ok=false;}
        if(latest>=0) {
            struct stat previous;
            if(fstat(latest,&previous)!=0){error=errno;ok=false;}
            else if(!S_ISREG(previous.st_mode) || previous.st_uid!=geteuid() || (previous.st_mode&0077)) {
                error=EPERM;ok=false;
            } else if(previous.st_size==original->st_size) {
                unsigned char prior_digest[32];
                if(!copy_digest(latest,-1,prior_digest) || !source_unchanged(latest,&previous)){error=errno;ok=false;}
                else duplicate=!memcmp(prior_digest,digest,32);
            }
            if(duplicate) {
                record->file=previous;
                if(fsync(latest)!=0){error=errno;ok=false;}
            }
            if(close(latest)!=0 && ok){error=errno;ok=false;}
        }
        if(ok && !single_link_matches(backup,temporary,&snapshot)) {
            error=errno;ok=false;temporary[0]=0;
        }
        /* Three distinct previous on-disk versions, newest .1; never follow a
         * leaf symlink while rotating. A failed rotation aborts the save. */
        for(int generation=2;ok && !duplicate && generation>=1;generation--) {
            snprintf(older,sizeof older,"%s.%d",stem,generation);
            snprintf(newer,sizeof newer,"%s.%d",stem,generation+1);
            if(renameat(backup,older,backup,newer)!=0 && errno!=ENOENT){error=errno;ok=false;}
        }
        snprintf(record->name,sizeof record->name,"%s.1",stem);
        if(ok && !duplicate) {
            if(renameat(backup,temporary,backup,record->name)!=0){error=errno;ok=false;}
            else {
                temporary[0]=0;
                if(fstatat(backup,record->name,&record->file,AT_SYMLINK_NOFOLLOW)!=0){error=errno;ok=false;}
                else if(!same_except_ctime(&snapshot,&record->file)){error=EBUSY;ok=false;}
            }
        }
        if(ok && (fsync(backup)!=0 || fsync(directory)!=0)){error=errno;ok=false;}
    }
    if(*temporary && unlinkat(backup,temporary,0)!=0 && errno!=ENOENT) {
        if(ok){error=errno;ok=false;}
        else perror("cpymacs: backup cleanup");
    }
    if(close(backup)!=0 && ok){error=errno;ok=false;}
    if(!ok)errno=error;return ok;
}
bool editor_open(Editor *e,const char *path) {
    if(plugins_in_hook()){editor_message(e,"Cannot switch files from an editor hook");return false;}
    if(!path || !*path) { editor_message(e,"No file name supplied"); return false; }
    char *p=absolute_path(path);
    if(!utf8_valid(p,strlen(p))){editor_message(e,"File name must be valid UTF-8");free(p);return false;}
    if(unresolved_symlink(p)){editor_message(e,"Cannot open unresolved symbolic link; create its target first");free(p);return false;}
    for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]->path && same_destination(p,e->buffers[i]->path)) { editor_switch(e,e->buffers[i]); free(p); return true; }
    int fd=open(p,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);char *s=NULL;size_t n=0;struct stat st;bool known=false;
    unsigned char digest[32]={0};
    if(fd<0 && errno!=ENOENT) { editor_message(e,"Open failed: %s",strerror(errno)); free(p); return false; }
    if(fd<0 && path[strlen(path)-1]=='/') {
        editor_message(e,"Directory does not exist");free(p);return false;
    }
    if(fd>=0) {
        if(fstat(fd,&st)!=0) { editor_message(e,"Open failed: %s",strerror(errno)); close(fd);free(p);return false; }
        if(S_ISDIR(st.st_mode)) {
            close(fd);
            bool ok=false;
            if(e->python_enabled)ok=editor_command(e,"dired",p,1,false);
            else editor_message(e,"Opening a directory requires Python and Dired");
            free(p);return ok;
        }
        if(!S_ISREG(st.st_mode)) { editor_message(e,"Not a regular file"); close(fd); free(p); return false; }
        if(st.st_size<0 || (uintmax_t)st.st_size>SIZE_MAX-1) { editor_message(e,"File is too large"); close(fd); free(p); return false; }
        FILE *f=fdopen(fd,"rb");if(!f){editor_message(e,"Open failed: %s",strerror(errno));close(fd);free(p);return false;}
        size_t capacity=st.st_size?(size_t)st.st_size:4096;s=malloc(capacity+1);
        if(!s){editor_message(e,"Not enough memory to open file");fclose(f);free(p);return false;}
        bool failed=false;int read_error=0;
        for(;;) {
            n+=fread(s+n,1,capacity-n,f);
            if(ferror(f)){read_error=errno;failed=true;break;}
            if(feof(f))break;
            int next=fgetc(f);
            if(next==EOF){if(ferror(f)){read_error=errno;failed=true;}break;}
            if(capacity>SIZE_MAX/2-1){read_error=EFBIG;failed=true;break;}
            capacity*=2;char *larger=realloc(s,capacity+1);
            if(!larger){read_error=ENOMEM;failed=true;break;}
            s=larger;s[n++]=(char)next;
        }
        struct stat current;
        if(!failed && (!source_unchanged(fd,&st) || lstat(p,&current)!=0 || !same_file_state(&st,&current))) {
            read_error=EBUSY;failed=true;
        }
        if(!failed && e->safety_mode && !digest_bytes(s,n,digest)){read_error=errno;failed=true;}
        if(fclose(f)!=0){read_error=errno;failed=true;}
        if(failed){editor_message(e,"Read failed: %s",strerror(read_error?read_error:EIO));free(s);free(p);return false;}
        s[n]=0; known=true;
    } else s=xstrdup("");
    bool bom=n>=3 && !memcmp(s,"\xef\xbb\xbf",3); if(bom) { memmove(s,s+3,n-3); n-=3; s[n]=0; }
    if(!utf8_valid(s,n)) { editor_message(e,"Unsupported encoding: use UTF-8 text without NUL bytes"); free(s); free(p); return false; }
    bool crlf=false,any_lf=false,any_cr=false;
    if(memchr(s,'\r',n))for(size_t i=0;i<n;i++) {
        if(s[i]=='\r') {
            if(i+1<n && s[i+1]=='\n'){crlf=true;i++;}else any_cr=true;
        } else if(s[i]=='\n')any_lf=true;
    }
    bool cr_only=any_cr && !any_lf && !crlf;crlf=crlf && !any_lf && !any_cr;
    const char *base=strrchr(p,'/'); Buffer *b=editor_new_buffer(e,base ? base+1 : p);
    if(!b) { free(s); free(p); return false; }
    text_free(&b->text); text_init_take(&b->text,s,n); b->path=p; b->bom=bom; b->crlf=crlf;b->cr_only=cr_only;
    b->disk_known=known;b->disk_digest_known=known && e->safety_mode;
    if(known) { b->disk_stat=st;if(e->safety_mode)memcpy(b->disk_digest,digest,32);b->readonly=access(p,W_OK)!=0; }
    if(e->safety_mode)editor_safety_baseline(b);
    editor_switch(e,b); e->panes[e->active_pane].top=e->panes[e->active_pane].left=0;
    plugins_event(e,"after_open"); editor_message(e,"%s%s",known ? "Opened " : "New file: ",p); return true;
}
bool editor_save(Editor *e,const char *path,bool force) {
    if(plugins_in_hook()){editor_message(e,"Cannot recursively save from an editor hook");return false;}
    Buffer *b=editor_buffer(e);bool safety=e->safety_mode;
    if(b->directory){editor_message(e,"Cannot save a directory listing");return false;}
    if(b->completion_list){editor_message(e,"Completion lists are read-only");return false;}
    if(b->readonly && !force) { editor_message(e,"Buffer is read-only"); return false; }
    if(!path || !*path) path=b->path;
    if(!path || !*path) { editor_message(e,"Buffer has no file name; use C-x C-w"); return false; }
    /* An already canonical buffer path must not be re-resolved through a new
     * symlink installed while the buffer was open. Explicit Save As paths may
     * resolve an existing symlink's target, preserving the link itself. */
    char *p=b->path && !strcmp(path,b->path)?xstrdup(b->path):absolute_path(path);
    if(!utf8_valid(p,strlen(p))){editor_message(e,"File name must be valid UTF-8");free(p);return false;}
    if(unresolved_symlink(p)){editor_message(e,"Refusing to replace a symbolic link changed since open; create its target first");free(p);return false;}
    for(size_t i=0;i<e->buffer_count;i++) {
        Buffer *other=e->buffers[i];
        if(other!=b && other->path && same_destination(other->path,p)) {
            editor_message(e,"Destination already belongs to buffer %s",other->name);free(p);return false;
        }
    }
    char *directory=xstrdup(p),*slash=strrchr(directory,'/');
    if(!slash || !slash[1]){editor_message(e,"Invalid save path");free(directory);free(p);return false;}
    const char *base=strrchr(p,'/')+1;if(slash==directory)slash[1]=0;else *slash=0;
    int dirfd=open(directory,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if(dirfd<0){editor_message(e,"Cannot open save directory: %s",strerror(errno));free(directory);free(p);return false;}
    struct stat now;bool exists=false;
    int source=-1,fd=-1,error=0;char temporary[96]="";const char *stage="Save";bool committed=false;
    bool same=b->path && same_destination(b->path,p);unsigned char digest[32],old_digest[32];
    BackupRecord backup;
    mode_t new_mode=0;void *new_acl=NULL;
#ifdef __linux__
    ssize_t new_acl_length=-1;
#endif
    /* Nonblocking advisory coordination keeps cpymacs save transactions and
     * their backup rotations from interleaving. Other writers must cooperate. */
    if(flock(dirfd,LOCK_EX|LOCK_NB)!=0){error=errno;stage="Save directory is locked by another writer";goto failed;}
    if(!directory_still_named(dirfd,directory)){error=errno;stage="Save directory changed";goto failed;}
    exists=fstatat(dirfd,base,&now,AT_SYMLINK_NOFOLLOW)==0;
    if(!exists && errno!=ENOENT){error=errno;goto failed;}
    if(exists && S_ISLNK(now.st_mode)){error=ELOOP;stage="Destination became a symbolic link";goto failed;}
    if(exists && !S_ISREG(now.st_mode)){error=EINVAL;stage="Not a regular file";goto failed;}
    if(!force && ((same && b->disk_known && (!exists || !same_file_state(&b->disk_stat,&now))) || (exists && (!same || !b->disk_known)))) {
        editor_message(e,"Refusing to overwrite an existing or externally changed file; use M-x force-save-buffer explicitly");goto rejected;
    }
    if(exists && now.st_nlink>1) {
        editor_message(e,"Refusing atomic save of a hard-linked file; use C-x C-w to save a separate copy");goto rejected;
    }
    if(!plugins_before_save(e) || (safety && !editor_safety_before_save(e,b)))goto rejected;
    if(!directory_still_named(dirfd,directory)){error=errno;stage="Save directory changed";goto failed;}
    /* Fast mode's clean save is metadata-only. A forced save after an external
     * change must still write the buffer: "clean" does not mean the new disk
     * version matches this buffer. Hooks run before deciding this is a no-op. */
    bool clean=same && exists && b->state==b->saved_state;
    if(clean && !safety && b->disk_known && same_file_state(&b->disk_stat,&now)) {
        struct stat check;
        if(fstatat(dirfd,base,&check,AT_SYMLINK_NOFOLLOW)!=0 || !same_file_state(&now,&check)
           || !directory_still_named(dirfd,directory)){error=EBUSY;goto failed;}
        b->disk_stat=now;editor_message(e,"No changes to save: %s",p);
        close(dirfd);free(directory);free(p);return true;
    }
    if(exists) {
        /* The descriptor pins the metadata source even in fast mode; reading
         * the old file contents is reserved for safety mode. */
        source=openat(dirfd,base,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
        if(source<0){error=errno;stage="Cannot open original for metadata";goto failed;}
        if(!source_unchanged(source,&now)){error=errno;goto failed;}
    }
    if(clean && safety && b->disk_digest_known) {
        if(!copy_digest(source,-1,old_digest) || !source_unchanged(source,&now)){error=errno;goto failed;}
        if(!memcmp(old_digest,b->disk_digest,32)) {
            struct stat check;
            if(fstatat(dirfd,base,&check,AT_SYMLINK_NOFOLLOW)!=0 || !same_file_state(&now,&check)
               || !directory_still_named(dirfd,directory)){error=EBUSY;goto failed;}
            b->disk_stat=now;editor_message(e,"No changes to save: %s",p);close(source);close(dirfd);free(directory);free(p);return true;
        }
        if(!force){error=EBUSY;stage="File contents changed externally";goto failed;}
    }
    if(safety && exists) {
        const unsigned char *expected=!force && same && b->disk_digest_known?b->disk_digest:NULL;
        if(!backup_previous(dirfd,p,source,&now,expected,&backup)){error=errno;stage="Backup or disk-content verification";goto failed;}
    }
    fd=transaction_file(dirfd,temporary,exists?0600:0666);
    if(fd<0){error=errno;stage="Creating save temporary";goto failed;}
    if(!exists) {
        /* Let the kernel derive the intended new-file mode and ACL at create
         * time. Keep the still-empty temporary private while writing, then
         * restore that exact policy; chmod(0666 & ~umask) can widen a default
         * ACL's inherited mask and grant access the directory never allowed. */
        struct stat policy;
        if(fstat(fd,&policy)!=0){error=errno;stage="Reading new-file policy";goto failed;}
        new_mode=policy.st_mode & 07777;
#ifdef __linux__
        new_acl_length=fgetxattr(fd,"system.posix_acl_access",NULL,0);
        if(new_acl_length<0 && errno!=ENODATA && errno!=ENOTSUP && errno!=EOPNOTSUPP) {
            error=errno;stage="Reading inherited ACL";goto failed;
        }
        if(new_acl_length>=0) {
            new_acl=xmalloc(new_acl_length?(size_t)new_acl_length:1);
            if(fgetxattr(fd,"system.posix_acl_access",new_acl,(size_t)new_acl_length)!=new_acl_length) {
                error=errno;stage="Reading inherited ACL";goto failed;
            }
        }
#endif
        if(fchmod(fd,0600)!=0){error=errno;stage="Protecting save temporary";goto failed;}
    }
    FILE *f=fdopen(fd,"w+b");
    if(!f){error=errno;goto failed;}
    /* Fold full 4 KiB pieces into fewer kernel writes. */
    char io_buffer[65536];
    if(text_size(&b->text)>=sizeof io_buffer)setvbuf(f,io_buffer,_IOFBF,sizeof io_buffer);
    bool written=true;
    if(b->bom && fwrite("\xef\xbb\xbf",1,3,f)!=3)written=false;
    if(written && !text_write(&b->text,f,false))written=false;
    if(fflush(f)!=0)written=false;
    if(!written){error=errno?errno:EIO;stage="Writing save temporary";}
    if(written && safety && !verify_text_file(fd,b,digest)){written=false;error=errno;stage="Saved-byte verification";}
    if(written && exists && !preserve_metadata(source,fd,&now)){written=false;error=errno;stage="Preserving file metadata";}
    if(written && !exists) {
        if(fchmod(fd,new_mode)!=0){written=false;error=errno;stage="Setting file permissions";}
#ifdef __linux__
        if(written && new_acl_length>=0 && fsetxattr(fd,"system.posix_acl_access",new_acl,(size_t)new_acl_length,0)!=0) {
            written=false;error=errno;stage="Restoring inherited ACL";
        }
#endif
    }
    if(written && fsync(fd)!=0){written=false;error=errno;stage="Syncing save temporary";}
    struct stat replacement;
    if(written && fstat(fd,&replacement)!=0){written=false;error=errno;stage="Checking save temporary";}
    /* Constant-time length and access-policy checks remain common to both
     * modes. Successful I/O calls must not install a truncated or mis-moded
     * file merely because full readback is disabled. */
    if(written) {
        size_t bytes=text_size(&b->text),prefix=b->bom?3:0;
        if(bytes>SIZE_MAX-prefix || replacement.st_size<0 || (uintmax_t)replacement.st_size!=(uintmax_t)bytes+prefix) {
            written=false;error=EIO;stage="Saved-length verification";
        } else if((replacement.st_mode & 07777)!=(exists?(now.st_mode & 07777):new_mode)
                  || (exists && (replacement.st_uid!=now.st_uid || replacement.st_gid!=now.st_gid))) {
            written=false;error=EIO;stage="Saved-permissions verification";
        }
    }
    if(fclose(f)!=0 && written){written=false;error=errno;stage="Closing save temporary";}fd=-1;
    if(!written)goto failed;
    /* Writing and syncing a large replacement can take time. The verified
     * previous version must still be reachable by its advertised name. */
    if(safety && exists && !backup_still_named(dirfd,&backup)){error=errno;stage="Backup changed during save";goto failed;}
    /* force authorizes the version observed at entry, never an edit that raced
     * this save. The remaining final-check/rename race requires writer locking
     * outside the editor; no POSIX replace operation is compare-and-swap. */
    if(!directory_still_named(dirfd,directory)){error=errno;stage="Save directory changed";goto failed;}
    struct stat check;bool present=fstatat(dirfd,base,&check,AT_SYMLINK_NOFOLLOW)==0;
    if((!present && errno!=ENOENT) || present!=exists || (exists && !same_file_state(&now,&check))) {
        error=EBUSY;stage="Destination changed during save";goto failed;
    }
    if(!single_link_matches(dirfd,temporary,&replacement)) {
        error=errno;stage="Save temporary changed";temporary[0]=0;goto failed;
    }
    if(exists) {
        if(renameat(dirfd,temporary,dirfd,base)!=0){error=errno;stage="Replacing destination";goto failed;}
        temporary[0]=0;committed=true;
    } else {
        /* Atomic exclusive installation: an independently created file cannot
         * be overwritten in the final check/install gap. */
        if(linkat(dirfd,temporary,dirfd,base,0)!=0){error=errno;stage="Creating destination without overwrite";goto failed;}
        committed=true;
        if(unlinkat(dirfd,temporary,0)!=0){error=errno;stage="Removing installed temporary link";goto failed;}
        temporary[0]=0;
    }
    if(fsync(dirfd)!=0){error=errno;stage="Directory sync after replacement";goto failed;}
    if(!directory_still_named(dirfd,directory)){error=errno;stage="Save directory changed after replacement";goto failed;}
    if(fstatat(dirfd,base,&check,AT_SYMLINK_NOFOLLOW)!=0) {
        error=errno;stage="Destination verification after replacement";goto failed;
    }
    /* rename/link may update ctime. The other metadata and the file bytes must
     * still identify precisely the verified replacement. */
    if(check.st_nlink!=1 || !same_except_ctime(&replacement,&check)) {
        error=EBUSY;stage="Destination verification after replacement";goto failed;
    }
    if(safety) {
        fd=openat(dirfd,base,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
        /* Byte-for-byte comparison preserves the post-install check. Its SHA
         * was already computed before commit; hashing these identical bytes
         * a second time would add no additional detection. */
        if(fd<0 || !source_unchanged(fd,&check) || !verify_text_file(fd,b,NULL) || !source_unchanged(fd,&check)) {
            error=errno;stage="Saved-byte verification after replacement";goto failed;
        }
        if(close(fd)!=0){fd=-1;error=errno;stage="Closing verified destination";goto failed;}fd=-1;
        if(exists && !backup_still_named(dirfd,&backup)){error=errno;stage="Backup verification after replacement";goto failed;}
        /* An open descriptor can still provide the right bytes after a
         * directory move or a replacement of its directory entry. */
        if(!directory_still_named(dirfd,directory) || !single_link_matches(dirfd,base,&check)) {
            error=errno;stage="Destination changed during readback";goto failed;
        }
    }
    {
        bool changed=!b->path || strcmp(b->path,p);
        free(b->path);b->path=p;p=NULL;if(changed) {
            char *name=unique_name(e,b,base);free(b->name);b->name=name;
        }
        b->saved_state=b->state;b->disk_known=true;b->disk_stat=check;b->disk_digest_known=safety;
        if(safety){memcpy(b->disk_digest,digest,32);editor_safety_baseline(b);}
        else memset(b->disk_digest,0,sizeof b->disk_digest);
        editor_recovery_forget(e,b);
        if(source>=0)close(source);close(dirfd);free(directory);free(new_acl);
        if(changed)plugins_event(e,"after_open");
        plugins_event(e,"after_save");
        if(b->state!=b->saved_state)editor_message(e,"Wrote file, but hook edits remain unsaved: %s",b->path);
        else editor_message(e,"Wrote %s%s",b->path,safety && exists?" (backup verified)":"");
        return true;
    }
failed:
    if(committed) {
        /* The rename has already happened: do not lie that the old file is
         * intact or mark the buffer clean when durability is unconfirmed. */
        b->disk_known=false;b->disk_digest_known=false;b->saved_state=++e->next_state;
        const char *hint="";
        if(safety && exists)hint=directory_still_named(dirfd,directory) && backup_still_named(dirfd,&backup)?
            "; previous bytes are in .cpymacs-backups":"; backup location unconfirmed";
        editor_message(e,"%s failed: %s; file may already contain new data; buffer remains unsaved%s",stage,strerror(error?error:EIO),hint);
    } else editor_message(e,"%s failed: %s; original file kept",stage,strerror(error?error:EIO));
rejected:
    if(fd>=0 && close(fd)!=0)perror("cpymacs: close temporary");
    if(*temporary && unlinkat(dirfd,temporary,0)!=0 && errno!=ENOENT)
        perror("cpymacs: temporary cleanup");
    if(source>=0)close(source);close(dirfd);free(directory);free(new_acl);free(p);return false;
}
/* Width scans use bounded stack storage. Checkpoints make repeated typing and
 * horizontal scrolling in a very long line incremental instead of copying the
 * entire line on every frame. Edits before a checkpoint invalidate it. */
static size_t scan_columns(Buffer *b,size_t at,size_t end,size_t *column,
                           size_t target,bool limit) {
    char chunk[4096];
    while(at<end) {
        size_t n=end-at;if(n>sizeof chunk)n=sizeof chunk;
        while(n && !text_boundary(&b->text,at+n))n--;
        if(!n)return at; /* Never spin on an invalid/stale endpoint. */
        text_copy(&b->text,at,n,chunk);size_t i=0;
        while(i<n) {
            if((unsigned char)chunk[i]>=32 && (unsigned char)chunk[i]<127) {
                size_t first=i;
                do{i++;}while(i<n && (unsigned char)chunk[i]>=32 && (unsigned char)chunk[i]<127);
                size_t run=i-first;
                if(limit && run>target-*column){size_t advance=target-*column;*column=target;return at+first+advance;}
                *column+=run;continue;
            }
            size_t k;uint32_t c=utf8_decode(chunk+i,n-i,&k);
            int width=wcwidth((wchar_t)c);
            if(width<0)width=c<32||c==127?2:1;
            size_t next=*column+(c=='\t'?(size_t)b->tab_width-*column%(size_t)b->tab_width:(size_t)width);
            if(limit && next>target)return at+i;
            *column=next;i+=k;
        }
        at+=n;
    }
    return at;
}
size_t editor_column(Buffer *b,size_t point) {
    if(point && text_byte(&b->text,point)=='\n' && text_byte(&b->text,point-1)=='\r')point--;
    size_t line=text_line_of(&b->text,point),start=text_line_start(&b->text,line),at=start,col=0;
    ColumnCache *cache=&b->column_cache;
    if(cache->valid && cache->line_start==start) {
        if(cache->point<=point){at=cache->point;col=cache->column;}
        else if(column_before_checkpoint(b,cache,point,&col))at=point;
    }
    scan_columns(b,at,point,&col,0,false);
    if(point-start>4096)*cache=(ColumnCache){point,col,start,true};
    return col;
}
static bool seek_before_checkpoint(Buffer *b,const ColumnCache *cache,size_t target,size_t *at,size_t *column) {
    size_t start=cache->point-cache->line_start>4096?cache->point-4096:cache->line_start;
    while(start<cache->point && !text_boundary(&b->text,start))start++;
    char chunk[4096];size_t length=cache->point-start,i=length,col=cache->column;
    text_copy(&b->text,start,length,chunk);
    while(col>target && i) {
        if((unsigned char)chunk[i-1]>=32 && (unsigned char)chunk[i-1]<127){col--;i--;continue;}
        size_t previous=i-1;while(previous && ((unsigned char)chunk[previous]&0xc0)==0x80)previous--;
        size_t used;uint32_t c=utf8_decode(chunk+previous,i-previous,&used);if(c=='\t' || c=='\n' || c=='\r')return false;
        int width=wcwidth((wchar_t)c);if(width<0)width=c<32 || c==127?2:1;
        if((size_t)width>col)return false;col-=(size_t)width;i=previous;
    }
    if(col>target)return false;*at=start+i;*column=col;return true;
}
size_t editor_at_column_ex(Buffer *b,size_t line,size_t column,size_t *actual) {
    size_t start=text_line_start(&b->text,line),end=text_line_end(&b->text,line),at=start,col=0;
    ColumnCache *cache=&b->seek_cache;
    if(cache->valid && cache->line_start==start) {
        if(cache->column<=column){at=cache->point;col=cache->column;}
        else seek_before_checkpoint(b,cache,column,&at,&col);
    }
    at=scan_columns(b,at,end,&col,column,true);
    if(at-start>4096)*cache=(ColumnCache){at,col,start,true};
    if(actual)*actual=col;return at;
}
size_t editor_at_column(Buffer *b,size_t line,size_t column) {
    return editor_at_column_ex(b,line,column,NULL);
}
size_t editor_find(Buffer *b,const char *needle,size_t start,bool backward) {
    return text_find(&b->text,needle,start,backward);
}
