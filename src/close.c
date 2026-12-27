#define _POSIX_C_SOURCE 200809L
#include "close.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>

enum { CLOSE_NONE, CLOSE_SAVE, CLOSE_EXIT, CLOSE_KILL };
static const char save_choices[]="(y, n, !, ., q, C-r, C-f, d or C-h) ";

static void clear_prompt(Editor *e) {
    e->prompt[0]=e->prompt_command[0]=e->input[0]=0;e->input_point=0;
}
static void set_prompt(Editor *e,const char *label,const char *command) {
    size_t n=strlen(label);if(n>=sizeof e->prompt)n=sizeof e->prompt-1;
    n=utf8_complete_prefix(label,n);memcpy(e->prompt,label,n);e->prompt[n]=0;
    snprintf(e->prompt_command,sizeof e->prompt_command,"%s",command);
    e->input[0]=0;e->input_point=0;e->history_index=0;
}
static void clear_query(Editor *e) {
    e->close_mode=CLOSE_NONE;e->close_count=e->close_index=0;
    e->close_all=e->close_stop=false;e->close_preview_pane=-1;
}
static void restore_origin(Editor *e) {
    Buffer *b=editor_by_id(e,e->close_origin_buffer);
    if(!b)b=editor_buffer(e);
    e->pane_count=e->close_origin_count;e->active_pane=e->close_origin_pane;
    e->layout=e->close_origin_layout;
    for(int i=0;i<e->pane_count;i++) {
        Pane pane=e->close_origin_views[i];Buffer *target=editor_by_id(e,pane.buffer);
        if(!target){target=b;pane=(Pane){.buffer=b->id,.point=b->point};}
        size_t size=text_size(&target->text);if(pane.point>size)pane.point=size;
        while(pane.point && !text_boundary(&target->text,pane.point))pane.point--;
        e->panes[i]=pane;
    }
    editor_switch(e,b);b->point=e->panes[e->active_pane].point;
    b->goal_valid=false;
}
void editor_close_cancel(Editor *e) {
    if(e->close_mode==CLOSE_NONE)return;
    restore_origin(e);clear_prompt(e);clear_query(e);
}
bool editor_close_blocks_paste(const Editor *e) {
    return !strcmp(e->prompt_command,"save-query-confirm") ||
           !strcmp(e->prompt_command,"quit-confirm") ||
           !strcmp(e->prompt_command,"kill-confirm");
}
static Buffer *query_buffer(Editor *e) {
    return e->close_index<e->close_count?
        editor_by_id(e,e->close_ids[e->close_index]):NULL;
}
static bool modified(const Buffer *b) {
    /* Generated buffers start clean. If the user makes one writable and
       edits or saves it as a file, those changes deserve the same query. */
    return b && b->state!=b->saved_state;
}
static bool any_modified(Editor *e) {
    for(size_t i=0;i<e->buffer_count;i++)if(modified(e->buffers[i]))return true;
    return false;
}
static void ask_save(Editor *e,Buffer *b) {
    char label[sizeof e->prompt];
    if(b->path)snprintf(label,sizeof label,"Save file %s? %s",b->path,save_choices);
    else snprintf(label,sizeof label,"Save buffer %s? %s",b->name,save_choices);
    set_prompt(e,label,"save-query-confirm");
}
static bool finish_query(Editor *e) {
    restore_origin(e);clear_prompt(e);
    if(e->close_mode==CLOSE_EXIT && any_modified(e)) {
        set_prompt(e,"Modified buffers exist; exit anyway? (yes or no) ","quit-confirm");
    }else {
        if(e->close_mode==CLOSE_EXIT)e->quit=true;
        clear_query(e);
    }
    return true;
}
static bool next_query(Editor *e);
static bool save_current(Editor *e,const char *path) {
    Buffer *b=query_buffer(e);
    if(!b){e->close_index++;return next_query(e);}
    editor_switch(e,b);
    if(!b->path && (!path || !*path)) {
        set_prompt(e,"File to save in: ","close-save-file");return true;
    }
    if(!editor_save(e,path,false)) {
        /* Keep the target selected so the failed save can be repaired. */
        restore_origin(e);editor_switch(e,b);clear_prompt(e);clear_query(e);return false;
    }
    if(e->close_mode==CLOSE_KILL) {
        if(modified(b)) {
            clear_prompt(e);clear_query(e);
            editor_message(e,"Buffer modified again after saving; not killed");return false;
        }
        clear_prompt(e);clear_query(e);editor_drop_buffer(e,b);return true;
    }
    e->close_index++;
    if(e->close_stop)return finish_query(e);
    return next_query(e);
}
static bool next_query(Editor *e) {
    while(e->close_index<e->close_count) {
        Buffer *b=query_buffer(e);
        if(!modified(b)){e->close_index++;continue;}
        if(!e->close_all){ask_save(e,b);return true;}
        editor_switch(e,b);
        if(!b->path){set_prompt(e,"File to save in: ","close-save-file");return true;}
        if(!editor_save(e,NULL,false)) {restore_origin(e);editor_switch(e,b);clear_prompt(e);clear_query(e);return false;}
        e->close_index++;
    }
    return finish_query(e);
}
static void begin_query(Editor *e,int mode) {
    editor_close_cancel(e);clear_prompt(e);clear_query(e);
    e->close_mode=mode;e->close_origin_buffer=editor_buffer(e)->id;
    e->close_origin_pane=e->active_pane;
    e->close_origin_count=e->pane_count;e->close_origin_layout=e->layout;
    memcpy(e->close_origin_views,e->panes,(size_t)e->pane_count*sizeof(Pane));
    e->close_origin_views[e->active_pane].point=editor_buffer(e)->point;
}
bool editor_save_query(Editor *e,bool quit_after,bool save_all) {
    begin_query(e,quit_after?CLOSE_EXIT:CLOSE_SAVE);e->close_all=save_all;
    /* Ask about the selected buffer first. Store identities, not indices:
       save hooks can create diagnostic buffers and names can change. */
    Buffer *current=editor_buffer(e);
    if(modified(current))e->close_ids[e->close_count++]=current->id;
    for(size_t i=0;i<e->buffer_count;i++)
        if(e->buffers[i]!=current && modified(e->buffers[i]))
            e->close_ids[e->close_count++]=e->buffers[i]->id;
    if(!e->close_count && !quit_after)editor_message(e,"(No files need saving)");
    return next_query(e);
}
bool editor_kill_query(Editor *e,Buffer *target) {
    if(!modified(target)){editor_drop_buffer(e,target);return true;}
    begin_query(e,CLOSE_KILL);e->close_ids[0]=target->id;e->close_count=1;
    char label[sizeof e->prompt];
    snprintf(label,sizeof label,"Buffer %s modified; kill anyway? (yes/no/save and then kill) ",target->name);
    set_prompt(e,label,"kill-confirm");return true;
}

/* Help/diff buffers never replace an editing buffer with the same name.
   They are generated without running text_changed hooks or retaining undo
   copies, so displaying a diff cannot mutate the buffer being considered. */
static Buffer *diagnostic(Editor *e,const char *name,const char *text,size_t length) {
    Buffer *b=NULL;
    for(size_t i=0;i<e->buffer_count;i++)if(!strcmp(e->buffers[i]->name,name))b=e->buffers[i];
    if(b && (!b->diagnostic || b->path || b->state!=b->saved_state)) {
        editor_message(e,"Cannot display %s: name belongs to an editing buffer",name);return NULL;
    }
    if(!b)b=editor_new_buffer(e,name);if(!b)return NULL;
    editor_lex_destroy(b);text_free(&b->text);text_init(&b->text,text,length);
    editor_clear_history(b);b->point=b->mark=0;b->mark_active=b->has_mark=false;
    b->column_cache.valid=b->seek_cache.valid=false;b->goal_valid=false;b->lex_valid=0;
    b->diagnostic=true;b->readonly=true;b->state=b->saved_state=++e->next_state;b->revision++;
    for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id)
        e->panes[i].point=e->panes[i].top=e->panes[i].left=0;
    return b;
}
static bool show_preview(Editor *e,Buffer *b) {
    if(!b)return false;
    int pane=-1;
    for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id){pane=i;break;}
    if(pane<0 && e->close_preview_pane>=0 && e->close_preview_pane!=e->active_pane)
        pane=e->close_preview_pane;
    if(pane<0 && e->pane_count<CP_MAX_PANES)pane=editor_split_window(e,false);
    if(pane<0) {
        /* A tiny one-window terminal cannot show another buffer without
           replacing the buffer whose save question is still active. */
        if(e->pane_count==1)return false;
        pane=(e->active_pane+1)%e->pane_count;
    }
    if(e->panes[pane].buffer!=b->id)e->panes[pane]=(Pane){.buffer=b->id,.point=b->point};
    e->close_preview_pane=pane;
    /* GNU Emacs 30 defaults enable-recursive-minibuffers to nil: C-r, d
       and help display another window while retaining the save question. */
    return true;
}
static bool show_help(Editor *e) {
    static const char help[]=
        "Save buffers\n\n"
        "y, Y, SPC   Save this buffer and ask about the remaining buffers.\n"
        "n, N, DEL   Skip this buffer and ask about the remaining buffers.\n"
        "!           Save this and all remaining buffers.\n"
        ".           Save this buffer and stop asking about other buffers.\n"
        "q, RET      Stop asking without saving any more buffers.\n"
        "C-r         View this buffer while keeping the save question.\n"
        "C-f         Visit this buffer and cancel the save/exit command.\n"
        "d           View the differences from its file.\n"
        "C-h, ?      Display this help.\n"
        "C-g         Cancel the save/exit command.\n\n"
        "After skipping modified buffers while exiting, Emacs asks:\n"
        "Modified buffers exist; exit anyway? (yes or no)\n"
        "Type the full word yes or no, followed by RET.\n";
    return show_preview(e,diagnostic(e,"*Save Help*",help,sizeof help-1));
}

typedef struct {char *data;size_t size,capacity;} Output;
static void append(Output *o,const char *s,size_t n) {
    if(n>SIZE_MAX-o->size-1)abort();
    size_t need=o->size+n+1;
    if(need>o->capacity) {
        size_t capacity=o->capacity?o->capacity:4096;
        while(capacity<need){if(capacity>SIZE_MAX/2){capacity=need;break;}capacity*=2;}
        o->data=xrealloc(o->data,capacity);o->capacity=capacity;
    }
    memcpy(o->data+o->size,s,n);o->size+=n;o->data[o->size]=0;
}
typedef struct {const char *data;size_t *offset,count;} Lines;
static Lines split_lines(const char *data,size_t size) {
    size_t count=0;
    for(size_t i=0;i<size;i++)if(data[i]=='\n')count++;
    if(size && data[size-1]!='\n')count++;
    if(count>SIZE_MAX/sizeof(size_t)-1)abort();
    Lines lines={.data=data,.offset=xmalloc((count+1)*sizeof(size_t)),.count=count};
    size_t n=0;lines.offset[n++]=0;
    for(size_t i=0;i<size;i++)if(data[i]=='\n')lines.offset[n++]=i+1;
    if(n<=count)lines.offset[n]=size;return lines;
}
static bool same_line(const Lines *a,size_t i,const Lines *b,size_t j) {
    size_t size=a->offset[i+1]-a->offset[i];
    return size==b->offset[j+1]-b->offset[j] && !memcmp(a->data+a->offset[i],b->data+b->offset[j],size);
}
static void append_line(Output *out,const Lines *lines,size_t index,char prefix) {
    size_t start=lines->offset[index],end=lines->offset[index+1];
    append(out,&prefix,1);append(out,lines->data+start,end-start);
    if(end>start && lines->data[end-1]!='\n') {
        static const char missing[]="\n\\ No newline at end of file\n";
        append(out,missing,sizeof missing-1);
    }
}
/* Offsets for newline-dense files can cost eight times the input.
 * Bound the optional preview independently of the actual save path. */
enum { DIFF_LIMIT=16*1024*1024 };
static char *read_for_diff(Editor *e,const char *path,size_t *length) {
    int fd=open(path,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0) {
        if(errno==ENOENT){*length=0;return xstrdup("");}
        editor_message(e,"Cannot read file for diff: %s",strerror(errno));return NULL;
    }
    struct stat st;
    if(fstat(fd,&st)!=0 || !S_ISREG(st.st_mode)) {
        editor_message(e,"Not a regular file");close(fd);return NULL;
    }
    if(st.st_size<0 || (uintmax_t)st.st_size>DIFF_LIMIT) {
        editor_message(e,"File is too large");close(fd);return NULL;
    }
    size_t capacity=(size_t)st.st_size+1,n=0;char *data=xmalloc(capacity);
    for(;;) {
        if(n==capacity){free(data);close(fd);editor_message(e,"File grew during diff");return NULL;}
        ssize_t got=read(fd,data+n,capacity-n);
        if(got<0) {
            if(errno==EINTR)continue;
            editor_message(e,"Cannot read file for diff: %s",strerror(errno));free(data);close(fd);return NULL;
        }
        if(!got)break;n+=(size_t)got;
    }
    close(fd);data[n]=0;
    if(n>=3 && !memcmp(data,"\xef\xbb\xbf",3)){memmove(data,data+3,n-3);n-=3;data[n]=0;}
    if(!utf8_valid(data,n)){free(data);editor_message(e,"File for diff is not valid UTF-8 text");return NULL;}
    *length=n;return data;
}
static bool show_diff(Editor *e,Buffer *b) {
    if(!b->path){editor_message(e,"Not applicable: no file");return true;}
    if(text_size(&b->text)>DIFF_LIMIT) {
        editor_message(e,"Save preview exceeds 16 MiB; save separately to compare");return false;
    }
    size_t old_size=0;char *old=read_for_diff(e,b->path,&old_size);if(!old)return false;
    size_t new_size=text_size(&b->text);char *current=text_slice(&b->text,0,new_size);
    Lines before=split_lines(old,old_size),after=split_lines(current,new_size);
    size_t head=0,tail=0;
    while(head<before.count && head<after.count && same_line(&before,head,&after,head))head++;
    while(tail<before.count-head && tail<after.count-head &&
          same_line(&before,before.count-tail-1,&after,after.count-tail-1))tail++;
    if(head==before.count && head==after.count) {
        free(before.offset);free(after.offset);free(old);free(current);
        editor_message(e,"No differences found");return true;
    }
    /* A single unified hunk spanning all edits is linear in input/output
       length, avoiding quadratic worst cases in interactive diff algorithms. */
    size_t start=head>3?head-3:0,context=tail>3?3:tail;
    size_t old_end=before.count-tail,new_end=after.count-tail;
    Output out={0};append(&out,"--- ",4);append(&out,b->path,strlen(b->path));
    append(&out,"\n+++ ",5);append(&out,b->name,strlen(b->name));append(&out,"\n",1);
    char header[160];size_t old_count=old_end+context-start,new_count=new_end+context-start;
    int n=snprintf(header,sizeof header,"@@ -%zu,%zu +%zu,%zu @@\n",
                   old_count?start+1:start,old_count,new_count?start+1:start,new_count);
    append(&out,header,(size_t)n);
    for(size_t i=start;i<head;i++)append_line(&out,&before,i,' ');
    for(size_t i=head;i<old_end;i++)append_line(&out,&before,i,'-');
    for(size_t i=head;i<new_end;i++)append_line(&out,&after,i,'+');
    for(size_t i=old_end;i<old_end+context;i++)append_line(&out,&before,i,' ');
    Buffer *view=diagnostic(e,"*Diff*",out.data,out.size);
    free(out.data);free(before.offset);free(after.offset);free(old);free(current);
    return show_preview(e,view);
}
static bool long_answer(Editor *e,const char *key,bool killing,bool *handled) {
    if(!strcmp(key,"TAB") && killing) {
        static const char *choices[]={"yes","no","save and then kill"};
        size_t n=strlen(e->input);const char *match=NULL;size_t matches=0;
        for(size_t i=0;i<3;i++)if(!strncmp(choices[i],e->input,n)){match=choices[i];matches++;}
        if(matches==1){strcpy(e->input,match);e->input_point=strlen(e->input);}
        else editor_message(e,"Possible completions are: yes, no, save and then kill");
        return true;
    }
    if(strcmp(key,"RET")){*handled=false;return true;}
    if(killing && *e->input) {
        /* The Emacs long-answer prompt uses completing-read: RET also
           completes an unambiguous prefix (unlike the final yes-or-no-p). */
        static const char *choices[]={"yes","no","save and then kill"};
        size_t length=strlen(e->input),matches=0;const char *match=NULL;
        for(size_t i=0;i<3;i++)if(!strncmp(choices[i],e->input,length)){match=choices[i];matches++;}
        if(matches==1)strcpy(e->input,match);
    }
    if(killing?!strcmp(e->input,"no"):!strcasecmp(e->input,"no")) {editor_close_cancel(e);return true;}
    if(killing?!strcmp(e->input,"yes"):!strcasecmp(e->input,"yes")) {
        Buffer *b=query_buffer(e);clear_prompt(e);
        if(killing){clear_query(e);if(b)editor_drop_buffer(e,b);}
        else{clear_query(e);e->quit=true;}
        return true;
    }
    /* completing-read permits an empty answer. GNU Emacs 30's
       kill-buffer--possibly-save treats that answer as save, then kill. */
    if(killing && (!*e->input || !strcmp(e->input,"save and then kill"))) {clear_prompt(e);return save_current(e,NULL);}
    if(killing)editor_message(e,"Please answer yes, no, or save and then kill");
    else editor_message(e,"Please answer yes or no.");
    e->input[0]=0;e->input_point=0;e->history_index=0;return true;
}
bool editor_close_key(Editor *e,const char *key,bool *handled) {
    *handled=true;
    if(!strcmp(key,"C-g")){*handled=false;return true;}
    if(!strcmp(e->prompt_command,"quit-confirm"))return long_answer(e,key,false,handled);
    if(!strcmp(e->prompt_command,"kill-confirm"))return long_answer(e,key,true,handled);
    if(!strcmp(e->prompt_command,"close-save-file")) {
        if(strcmp(key,"RET")){*handled=false;return true;}
        if(!*e->input){editor_message(e,"A file name is required");return true;}
        editor_remember_file(e);
        char path[CP_PROMPT_MAX];strcpy(path,e->input);clear_prompt(e);return save_current(e,path);
    }
    if(strcmp(e->prompt_command,"save-query-confirm")){*handled=false;return true;}
    Buffer *b=query_buffer(e);
    if(!modified(b)){e->close_index++;return next_query(e);}
    if(!strcmp(key,"y") || !strcmp(key,"Y") || !strcmp(key," ") || !strcmp(key,"SPC"))return save_current(e,NULL);
    if(!strcmp(key,"n") || !strcmp(key,"N") || !strcmp(key,"DEL") || !strcmp(key,"<backspace>")) {
        e->close_index++;return next_query(e);
    }
    if(!strcmp(key,"!")){e->close_all=true;return next_query(e);}
    if(!strcmp(key,".")){e->close_stop=true;return save_current(e,NULL);}
    if(!strcmp(key,"q") || !strcmp(key,"RET"))return finish_query(e);
    if(!strcmp(key,"C-r"))return show_preview(e,b);
    if(!strcmp(key,"C-f")) {
        restore_origin(e);clear_prompt(e);clear_query(e);editor_switch(e,b);editor_message(e,"Quit");return true;
    }
    if(!strcmp(key,"d"))return show_diff(e,b);
    if(!strcmp(key,"C-h") || !strcmp(key,"?") || !strcmp(key,"<f1>"))return show_help(e);
    bool preview_forward=!strcmp(key,"C-M-v") || !strcmp(key,"M-C-v");
    bool preview_backward=!strcmp(key,"C-M-S-v") || !strcmp(key,"M-C-S-v");
    if((preview_forward || preview_backward) && e->close_preview_pane>=0) {
        int selected=e->active_pane;Buffer *current=editor_buffer(e);
        size_t selected_point=current->point;
        e->active_pane=e->close_preview_pane;Buffer *shown=editor_by_id(e,e->panes[e->active_pane].buffer);
        if(shown) {
            editor_switch(e,shown);shown->point=e->panes[e->active_pane].point;
            bool ok=editor_command(e,preview_forward?"scroll-up-command":"scroll-down-command",NULL,1,false);
            e->panes[e->active_pane].point=shown->point;e->active_pane=selected;editor_switch(e,current);
            if(selected!=e->close_preview_pane)current->point=selected_point;
            return ok;
        }
        e->active_pane=selected;editor_switch(e,current);
    }
    editor_message(e,"Type C-h for help.");return true;
}
