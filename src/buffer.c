#define _POSIX_C_SOURCE 200809L
#define _XOPEN_SOURCE 700
#include "editor.h"
#include "indent.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <unistd.h>
#include <fcntl.h>
#include <wchar.h>
#include <limits.h>
#include <sys/types.h>

Buffer *editor_buffer(Editor *e) { return e->buffers[e->current]; }
Buffer *editor_by_id(Editor *e,int id) { for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]->id==id) return e->buffers[i]; return NULL; }
void editor_message(Editor *e,const char *fmt,...) {
    va_list ap;va_start(ap,fmt);int n=vsnprintf(e->message,sizeof e->message,fmt,ap);va_end(ap);
    size_t length=n<0?0:(size_t)n;if(length>=sizeof e->message)length=sizeof e->message-1;
    e->message[utf8_complete_prefix(e->message,length)]=0;
}
void editor_switch(Editor *e,Buffer *b) {
    for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]==b) { e->current=(int)i; e->panes[e->active_pane].buffer=b->id; return; }
}
Buffer *editor_new_buffer(Editor *e,const char *name) {
    if(e->buffer_count>=CP_MAX_BUFFERS) { editor_message(e,"Buffer limit reached"); return NULL; }
    Buffer *b=xmalloc(sizeof(*b)); memset(b,0,sizeof(*b)); text_init(&b->text,"",0);
    b->name=xstrdup(name); b->id=++e->next_id; b->tab_width=b->indent_width=4;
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
    editor_windows_init(e);
    editor_default_bindings(e);
    editor_message(e,"cpymacs | C-x C-f open | C-x C-s save | C-x C-c quit | M-x commands");
}
static void edit_free(Edit *d) { free(d->removed); free(d->added); }
static void free_buffer(Buffer *b) {
    editor_indent_destroy(b);
    editor_lex_destroy(b);
    text_free(&b->text);free(b->path);free(b->name);
    free(b->syntax.name);free(b->syntax.keywords);free(b->syntax.builtins);free(b->lex_states);
    for(size_t j=0;j<b->history_len;j++)edit_free(&b->history[j]);
    free(b->history);free(b);
}
void editor_drop_buffer(Editor *e,Buffer *b) {
    if(plugins_in_hook()){editor_message(e,"Cannot close buffers from an editor hook");return;}
    if(e->buffer_count==1)editor_new_buffer(e,"*scratch*");
    Buffer *fallback=NULL,*selected=editor_buffer(e);
    for(size_t i=0;i<e->buffer_count;i++)if(e->buffers[i]!=b){fallback=e->buffers[i];break;}
    if(!fallback)return;
    if(selected==b)selected=fallback;
    for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id){e->panes[i].buffer=fallback->id;e->panes[i].point=fallback->point;e->panes[i].top=e->panes[i].left=0;}
    for(size_t i=0;i<e->buffer_count;i++)if(e->buffers[i]==b){memmove(e->buffers+i,e->buffers+i+1,(e->buffer_count-i-1)*sizeof(Buffer*));e->buffer_count--;break;}
    free_buffer(b);editor_switch(e,selected);
}
void editor_destroy(Editor *e) {
    plugins_shutdown(e);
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
    for(size_t j=b->history_pos;j<b->history_len;j++) edit_free(&b->history[j]);
    b->history_len=b->history_pos;
    if(b->history_len==b->history_cap) { b->history_cap=b->history_cap ? b->history_cap*2 : 64; b->history=xrealloc(b->history,b->history_cap*sizeof(Edit)); }
    Edit *d=&b->history[b->history_len++]; memset(d,0,sizeof(*d));
    d->at=at; d->removed_len=count; d->added_len=n; d->removed=text_slice(&b->text,at,count);
    d->added=xmalloc(n+1); memcpy(d->added,s,n); d->added[n]=0;
    d->before_point=b->point; d->before_mark=b->mark; d->group=e->group;
    d->before_state=b->state; d->after_state=++e->next_state;
    checkpoint_before_edit(b,&b->column_cache,at,count);
    checkpoint_before_edit(b,&b->seek_cache,at,count);
    editor_lex_invalidate(b,at);
    text_delete(&b->text,at,count); text_insert(&b->text,at,d->added,n);
    editor_relocate_panes(e,b,at,count,n);
    b->point=relocate(b->point,at,count,n,true); b->mark=relocate(b->mark,at,count,n,false);
    d->after_point=b->point; d->after_mark=b->mark;
    b->state=d->after_state; b->revision++; b->history_pos=b->history_len;
    b->mark_active=false; b->goal_valid=false;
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
    /* Existing targets were already resolved by absolute_path. A symlink
       remaining at that pathname must never be replaced by an atomic save. */
    struct stat st;return lstat(path,&st)==0 && S_ISLNK(st.st_mode);
}
bool editor_open(Editor *e,const char *path) {
    if(plugins_in_hook()){editor_message(e,"Cannot switch files from an editor hook");return false;}
    if(!path || !*path) { editor_message(e,"No file name supplied"); return false; }
    char *p=absolute_path(path);
    if(unresolved_symlink(p)){editor_message(e,"Cannot open unresolved symbolic link; create its target first");free(p);return false;}
    for(size_t i=0;i<e->buffer_count;i++) if(e->buffers[i]->path && !strcmp(p,e->buffers[i]->path)) { editor_switch(e,e->buffers[i]); free(p); return true; }
    /* Check the opened descriptor before a blocking stdio read. In particular,
       opening a FIFO with fopen("rb") can otherwise freeze the whole editor. */
    int fd=open(p,O_RDONLY|O_NONBLOCK|O_CLOEXEC);char *s=NULL;size_t n=0;struct stat st;bool known=false;
    if(fd<0 && errno!=ENOENT) { editor_message(e,"Open failed: %s",strerror(errno)); free(p); return false; }
    if(fd>=0) {
        if(fstat(fd,&st)!=0 || !S_ISREG(st.st_mode)) { editor_message(e,"Not a regular file"); close(fd); free(p); return false; }
        if(st.st_size<0 || (uintmax_t)st.st_size>SIZE_MAX-1) { editor_message(e,"File is too large"); close(fd); free(p); return false; }
        FILE *f=fdopen(fd,"rb");if(!f){editor_message(e,"Open failed: %s",strerror(errno));close(fd);free(p);return false;}
        /* st_size is only an allocation hint: regular /proc files often
           report zero, and another process can append before the read. */
        size_t capacity=st.st_size?(size_t)st.st_size:4096;s=xmalloc(capacity+1);
        bool failed=false;
        for(;;) {
            n+=fread(s+n,1,capacity-n,f);
            if(ferror(f)){failed=true;break;}
            if(feof(f))break;
            int next=fgetc(f);
            if(next==EOF){failed=ferror(f)!=0;break;}
            if(capacity>SIZE_MAX/2-1){errno=EFBIG;failed=true;break;}
            capacity*=2;s=xrealloc(s,capacity+1);s[n++]=(char)next;
        }
        int read_error=errno;if(fclose(f)!=0){read_error=errno;failed=true;}
        if(failed){editor_message(e,"Read failed: %s",strerror(read_error));free(s);free(p);return false;}
        s[n]=0; known=true;
    } else s=xstrdup("");
    bool bom=n>=3 && !memcmp(s,"\xef\xbb\xbf",3); if(bom) { memmove(s,s+3,n-3); n-=3; s[n]=0; }
    if(!utf8_valid(s,n)) { editor_message(e,"Unsupported encoding: use UTF-8 text without NUL bytes"); free(s); free(p); return false; }
    bool crlf=false,any_lf=false,any_cr=false;
    /* LF-only files need no per-character newline classification. The libc
       search can skip ordinary source files in wide vectorized blocks; files
       containing CR retain the exact mixed/CRLF/CR detection below. */
    if(memchr(s,'\r',n))for(size_t i=0;i<n;i++) {
        if(s[i]=='\r') {
            if(i+1<n && s[i+1]=='\n'){crlf=true;i++;}else any_cr=true;
        } else if(s[i]=='\n')any_lf=true;
    }
    /* Keep the actual bytes, including mixed EOLs and literal CR before CRLF.
       This flag chooses the spelling of newly typed RET, never a save-time
       conversion of clipboard/file content. */
    bool cr_only=any_cr && !any_lf && !crlf;crlf=crlf && !any_lf && !any_cr;
    const char *base=strrchr(p,'/'); Buffer *b=editor_new_buffer(e,base ? base+1 : p);
    if(!b) { free(s); free(p); return false; }
    text_free(&b->text); text_init_take(&b->text,s,n); b->path=p; b->bom=bom; b->crlf=crlf;b->cr_only=cr_only;
    b->disk_known=known; if(known) { b->disk_stat=st; b->readonly=access(p,W_OK)!=0; }
    editor_switch(e,b); e->panes[e->active_pane].top=e->panes[e->active_pane].left=0;
    plugins_event(e,"after_open"); editor_message(e,"%s%s",known ? "Opened " : "New file: ",p); return true;
}
static bool same_file_state(const struct stat *a,const struct stat *b) {
    /* Copy/sync tools can restore mtime after replacing bytes in place.
       ctime still changes and prevents silently overwriting those edits. */
    return a->st_dev==b->st_dev && a->st_ino==b->st_ino && a->st_size==b->st_size
        && a->st_mtim.tv_sec==b->st_mtim.tv_sec && a->st_mtim.tv_nsec==b->st_mtim.tv_nsec
        && a->st_ctim.tv_sec==b->st_ctim.tv_sec && a->st_ctim.tv_nsec==b->st_ctim.tv_nsec;
}
bool editor_save(Editor *e,const char *path,bool force) {
    if(plugins_in_hook()){editor_message(e,"Cannot recursively save from an editor hook");return false;}
    Buffer *b=editor_buffer(e);
    if(b->readonly && !force) { editor_message(e,"Buffer is read-only"); return false; }
    if(!path || !*path) path=b->path;
    if(!path || !*path) { editor_message(e,"Buffer has no file name; use C-x C-w"); return false; }
    char *p=absolute_path(path);
    if(unresolved_symlink(p)){editor_message(e,"Refusing to replace an unresolved symbolic link; create its target first");free(p);return false;}
    struct stat now; bool exists=stat(p,&now)==0;
    bool same=b->path && !strcmp(b->path,p);
    if(!force && ((same && b->disk_known && (!exists || !same_file_state(&b->disk_stat,&now))) || (exists && (!same || !b->disk_known)))) {
        editor_message(e,"Refusing to overwrite an existing or externally changed file; use M-x force-save-buffer explicitly"); free(p); return false;
    }
    if(exists && !S_ISREG(now.st_mode)) { editor_message(e,"Not a regular file"); free(p); return false; }
    if(!plugins_before_save(e)) { free(p); return false; }
    /* A valid NAME_MAX-length filename must not become unsavable merely
       because the atomic-save suffix would exceed the directory limit. */
    const char *last_slash=strrchr(p,'/');size_t prefix=last_slash?(size_t)(last_slash-p)+1:0;
    char *temp=xmalloc(prefix+sizeof ".cpymacs-XXXXXX");memcpy(temp,p,prefix);strcpy(temp+prefix,".cpymacs-XXXXXX");
    int fd=mkstemp(temp);
    if(fd<0) { editor_message(e,"Save failed: %s",strerror(errno)); free(temp); free(p); return false; }
    if(exists) fchmod(fd,now.st_mode & 0777);
    else { mode_t m=umask(0); umask(m); fchmod(fd,0666 & ~m); }
    FILE *f=fdopen(fd,"wb"); bool ok=f!=NULL;
    if(f) {
        if(b->bom && fwrite("\xef\xbb\xbf",1,3,f)!=3) ok=false;
        if(ok) ok=text_write(&b->text,f,false);
        if(fflush(f)!=0 || fsync(fd)!=0) ok=false;
        if(fclose(f)!=0) ok=false;
    } else close(fd);
    if(ok && !force) {
        struct stat check; bool present=stat(p,&check)==0;
        if(present!=exists || (exists && !same_file_state(&now,&check))) { errno=EBUSY; ok=false; }
    }
    bool changed_to_symlink=ok && unresolved_symlink(p);
    if(changed_to_symlink){errno=ELOOP;ok=false;}
    if(ok && rename(temp,p)!=0) ok=false;
    if(!ok) { int err=errno; unlink(temp); editor_message(e,"Save failed: %s",changed_to_symlink?"destination became a symbolic link":strerror(err)); free(temp); free(p); return false; }
    free(temp);
    char *directory=xstrdup(p), *slash=strrchr(directory,'/');
    if(slash) { if(slash==directory) slash[1]=0; else *slash=0; int dirfd=open(directory,O_RDONLY|O_DIRECTORY); if(dirfd>=0) { fsync(dirfd); close(dirfd); } }
    free(directory);
    bool changed=!b->path || strcmp(b->path,p);
    free(b->path); b->path=p; free(b->name); const char *base=strrchr(p,'/'); b->name=xstrdup(base?base+1:p);
    b->saved_state=b->state; b->disk_known=stat(p,&b->disk_stat)==0;
    if(changed) plugins_event(e,"after_open");
    plugins_event(e,"after_save"); editor_message(e,"Wrote %s",p); return true;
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
