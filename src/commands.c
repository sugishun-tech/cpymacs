#define _DEFAULT_SOURCE
#define _XOPEN_SOURCE 700
#include "editor.h"
#include "indent.h"
#include "close.h"
#include "safety.h"
#include "recovery.h"
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <wctype.h>
#include <wchar.h>
#include <errno.h>
#include <limits.h>
#include <dirent.h>
#include <unistd.h>
#include <sys/stat.h>

static const char *builtin_names[]={
 "backward-char","backward-delete-char-untabify","backward-kill-word","backward-word",
 "beginning-of-buffer","beginning-of-line","copy-region-as-kill","delete-char",
 "delete-horizontal-space","delete-other-windows","delete-window","display-line-numbers-mode",
 "downcase-word","end-of-buffer","end-of-line","exchange-point-and-mark",
 "execute-extended-command","find-file","force-save-buffer","forward-char","forward-word",
 "goto-char","goto-line","indent-for-tab-command","isearch-backward","isearch-forward",
 "keyboard-quit","kill-buffer","kill-emacs","kill-line","kill-region","kill-word",
 "list-buffers","mark-whole-buffer","newline","newline-and-indent","next-buffer","next-line",
 "open-line","other-window","previous-buffer","previous-line","query-replace",
 "recenter-top-bottom","redo","replace-string","save-buffer","save-buffers-kill-terminal",
 "save-buffers-kill-emacs","save-some-buffers",
 "scroll-down-command","scroll-up-command","set-mark-command","split-window-below",
 "split-window-right","switch-to-buffer",
 "toggle-read-only","transpose-chars","undo","undo-only","undo-redo","universal-argument",
 "upcase-word","write-file","yank","yank-pop","start-kbd-macro","end-kbd-macro",
 "call-last-kbd-macro","describe-bindings","describe-mode","detach-client",
 "capitalize-word","set-line-ending","safety-check","safety-approve","safety-next","recovery-checkpoint",NULL
};
json_object *editor_command_names(Editor *e) {
    json_object *a=json_object_new_array(); for(int i=0;builtin_names[i];i++) json_object_array_add(a,json_object_new_string(builtin_names[i]));
    json_object *p=plugins_commands(e); if(p) { for(size_t i=0;i<json_object_array_length(p);i++) json_object_array_add(a,json_object_get(json_object_array_get_idx(p,i))); json_object_put(p); } return a;
}
/* Prefixes and full sequences must select the same chain. Use indices so
 * reallocating the binding array cannot invalidate the links. */
static unsigned binding_bucket(const char *key) {
    /* Keep literal ASCII isolated from named keys and their prefixes. */
    unsigned first=(unsigned char)*key;
    if(first<128 && (!first || first==' ' || !key[1] || key[1]==' '))return first;
    unsigned hash=0;
    while(*key && *key!=' ')hash=hash*33u+(unsigned char)*key++;
    return 128u+(hash&127u);
}
void editor_bind(Editor *e,const char *key,const char *command,const char *mode) {
    if(strlen(key)>=100 || strlen(command)>=100 || (mode && strlen(mode)>=80)) return;
    size_t *head=&e->binding_heads[binding_bucket(key)];
    for(size_t i=*head;i;i=e->bindings[i-1].previous) {
        Binding *k=&e->bindings[i-1];
        if(!strcmp(k->key,key) && !strcmp(k->mode,mode?mode:"")) {
            strcpy(k->command,command);return;
        }
    }
    if(e->binding_count==e->binding_cap) { e->binding_cap=e->binding_cap?e->binding_cap*2:128; e->bindings=xrealloc(e->bindings,e->binding_cap*sizeof(Binding)); }
    Binding *b=&e->bindings[e->binding_count++]; strcpy(b->key,key); strcpy(b->command,command); strcpy(b->mode,mode?mode:"");
    b->previous=*head;*head=e->binding_count;
}
void editor_default_bindings(Editor *e) {
    static const char *pairs[][2]={
        {"C-f","forward-char"},{"C-b","backward-char"},{"C-p","previous-line"},{"C-n","next-line"},
        {"C-a","beginning-of-line"},{"C-e","end-of-line"},{"M-f","forward-word"},{"M-b","backward-word"},
        {"M-<","beginning-of-buffer"},{"M->","end-of-buffer"},{"C-d","delete-char"},
        {"DEL","backward-delete-char-untabify"},{"<delete>","delete-char"},{"M-d","kill-word"},
        {"M-DEL","backward-kill-word"},{"C-k","kill-line"},{"C-w","kill-region"},{"M-w","copy-region-as-kill"},
        {"C-y","yank"},{"M-y","yank-pop"},{"C-SPC","set-mark-command"},{"C-@","set-mark-command"},
        {"C-x h","mark-whole-buffer"},{"C-x C-x","exchange-point-and-mark"},
        {"RET","newline"},{"TAB","indent-for-tab-command"},{"C-o","open-line"},
        {"C-j","newline-and-indent"},{"C-t","transpose-chars"},{"M-\\","delete-horizontal-space"},
        {"C-/","undo"},{"C-_","undo"},{"C-x u","undo"},{"C-?","undo-redo"},
        {"C-s","isearch-forward"},{"C-r","isearch-backward"},{"M-%","query-replace"},
        {"M-g g","goto-line"},{"M-g M-g","goto-line"},{"M-x","execute-extended-command"},
        {"C-x C-f","find-file"},{"C-x C-s","save-buffer"},{"C-x C-w","write-file"},
        {"C-x C-c","save-buffers-kill-terminal"},{"C-x s","save-some-buffers"},{"C-x b","switch-to-buffer"},{"C-x k","kill-buffer"},
        {"C-x C-b","list-buffers"},{"C-x <right>","next-buffer"},{"C-x <left>","previous-buffer"},
        {"C-x 2","split-window-below"},{"C-x 3","split-window-right"},{"C-x 0","delete-window"},
        {"C-x 1","delete-other-windows"},{"C-x o","other-window"},{"C-x C-q","toggle-read-only"},
        {"C-v","scroll-up-command"},{"M-v","scroll-down-command"},{"C-l","recenter-top-bottom"},
        {"C-g","keyboard-quit"},{"C-u","universal-argument"},{"M-u","upcase-word"},
        {"M-l","downcase-word"},{"M-c","capitalize-word"},{"<left>","backward-char"},
        {"<right>","forward-char"},{"<up>","previous-line"},{"<down>","next-line"},
        {"<home>","beginning-of-line"},{"<end>","end-of-line"},{"<prior>","scroll-down-command"},
        {"<next>","scroll-up-command"},{"C-x (","start-kbd-macro"},{"C-x )","end-kbd-macro"},
        {"C-x e","call-last-kbd-macro"},{"C-h b","describe-bindings"},{"C-h m","describe-mode"},
        {NULL,NULL}
    };
    for(int i=0;pairs[i][0];i++) editor_bind(e,pairs[i][0],pairs[i][1],NULL);
}
static size_t eol(Buffer *b,size_t at) {
    return text_line_end(&b->text,text_line_of(&b->text,at));
}
/* Repeated motion reads contiguous chunks instead of walking the piece tree
 * several times per character. Chunks may start inside UTF-8; decoding always
 * starts at a known character boundary and has up to four bytes available. */
typedef struct {
    const Text *text;
    size_t start,end,size;
    bool backward;
    char bytes[4096];
} MotionReader;
static const char *motion_bytes(MotionReader *r,size_t at) {
    size_t need=r->size-at;if(need>4)need=4;
    if(at<r->start || at+need>r->end){
        r->start=r->backward && at>sizeof r->bytes-4?at-(sizeof r->bytes-4):r->backward?0:at;
        size_t n=r->size-r->start;if(n>sizeof r->bytes)n=sizeof r->bytes;
        text_copy(r->text,r->start,n,r->bytes);r->end=r->start+n;
    }
    return r->bytes+at-r->start;
}
static size_t motion_prev(MotionReader *r,size_t at) {
    if(at){do{at--;}while(at && ((unsigned char)*motion_bytes(r,at)&0xc0)==0x80);}return at;
}
static bool motion_word(MotionReader *r,size_t at,size_t *width) {
    const char *s=motion_bytes(r,at);unsigned char first=(unsigned char)*s;
    if(first<128){*width=1;return (first>='a' && first<='z') || (first>='A' && first<='Z') || (first>='0' && first<='9');}
    uint32_t c=utf8_decode(s,r->end-at,width);
    /* Programming modes treat '_' as a symbol constituent, not an Emacs word. */
    return iswalnum((wint_t)c)!=0;
}
static size_t move_word(Buffer *b,size_t at,long n) {
    MotionReader r={.text=&b->text,.size=text_size(&b->text),.backward=n<0};
    bool inside=false;
    while(n>0 && at<r.size){
        size_t width;bool word=motion_word(&r,at,&width);
        if(word)inside=true;else if(inside){if(!--n)break;inside=false;}
        at+=width;
    }
    while(n<0 && at){
        size_t previous=motion_prev(&r,at),width;bool word=motion_word(&r,previous,&width);
        if(word)inside=true;else if(inside){if(!++n)break;inside=false;}
        at=previous;
    }
    return at;
}
static size_t move_char(Buffer *b,size_t at,long n) {
    /* A single key needs only a few tree lookups, not a 4 KiB read. */
    if(n>=-8 && n<=8){
        if(n>0)while(n-- && at<text_size(&b->text)){
            if(text_byte(&b->text,at)=='\r' && text_byte(&b->text,at+1)=='\n')at+=2;
            else at=text_next(&b->text,at);
        }
        else while(n++<0 && at){
            if(at>=2 && text_byte(&b->text,at-1)=='\n' && text_byte(&b->text,at-2)=='\r')at-=2;
            else at=text_prev(&b->text,at);
        }
        return at;
    }
    MotionReader r={.text=&b->text,.size=text_size(&b->text),.backward=n<0};
    if(n>0) while(n-- && at<r.size) {
        const char *s=motion_bytes(&r,at);
        if(*s=='\r' && at+1<r.size && s[1]=='\n')at+=2;
        else if((unsigned char)*s<128)at++;
        else {size_t width;utf8_decode(s,r.end-at,&width);at+=width;}
    }
    else while(n++<0 && at) {
        if(at>=2 && *motion_bytes(&r,at-1)=='\n' && *motion_bytes(&r,at-2)=='\r')at-=2;
        else at=motion_prev(&r,at);
    }
    return at;
}
static void push_kill(Editor *e,char *s,bool backwards,bool append) {
    if(append && e->kill_count) {
        size_t a=strlen(e->kill_ring[0]),b=strlen(s); char *out=xmalloc(a+b+1);
        if(backwards) { memcpy(out,s,b); memcpy(out+b,e->kill_ring[0],a+1); }
        else { memcpy(out,e->kill_ring[0],a); memcpy(out+a,s,b+1); }
        free(e->kill_ring[0]); free(s); e->kill_ring[0]=out;
    } else {
        if(e->kill_count==CP_KILL_RING) free(e->kill_ring[--e->kill_count]);
        memmove(e->kill_ring+1,e->kill_ring,(size_t)e->kill_count*sizeof(char*)); e->kill_count++; e->kill_ring[0]=s;
    }
    e->yank_index=0;e->kill_generation++;
}
void editor_copy(Editor *e,const char *s) {
    if(*s)push_kill(e,xstrdup(s),false,false);
}
static bool kill_range(Editor *e,size_t a,size_t z,bool backward,bool only_copy,bool append) {
    Buffer *b=editor_buffer(e); if(z<a) { size_t t=a;a=z;z=t; }
    if(a==z) return true;
    char *s=text_slice(&b->text,a,z-a);
    if(!only_copy && !editor_replace_deferred(e,a,z-a,"",0)) { free(s); return false; }
    push_kill(e,s,backward,append); b->mark_active=false;
    if(!only_copy){b->point=a;plugins_event(e,"text_changed");} return true;
}
static void clear_completions(Editor *e) {
    if(e->completions)json_object_put(e->completions);
    e->completions=NULL;e->completion_index=0;e->completion_focus=e->completion_pending=false;
}
static bool default_directory_prompt(const char *cmd) {
    return !strcmp(cmd,"find-file") || !strcmp(cmd,"plugin-file") || !strcmp(cmd,"plugin-directory");
}
void editor_prompt(Editor *e,const char *label,const char *cmd,const char *initial) {
    clear_completions(e);
    snprintf(e->prompt,sizeof e->prompt,"%s",label); snprintf(e->prompt_command,sizeof e->prompt_command,"%s",cmd);
    e->prompt[utf8_complete_prefix(e->prompt,strlen(e->prompt))]=0;
    if(!initial)initial="";size_t n=strlen(initial);if(n>=sizeof e->input)n=sizeof e->input-1;
    while(n && ((unsigned char)initial[n]&0xc0)==0x80)n--;
    memcpy(e->input,initial,n);e->input[n]=0;e->input_point=n;
    /* Keep the original base if the user clears the visible directory
       with C-a C-k and types a relative path. */
    e->prompt_directory[0]=0;
    if(default_directory_prompt(cmd) && e->input[0]=='/') {
        size_t base=(size_t)(strrchr(e->input,'/')-e->input)+1;
        memcpy(e->prompt_directory,e->input,base);e->prompt_directory[base]=0;
    }
}
static void prompt_clear(Editor *e) {
    clear_completions(e);
    e->prompt_directory[0]=0;
    e->prompt[0]=e->prompt_command[0]=e->input[0]=0;e->input_point=0;
}
static void search_update(Editor *e,bool repeat);
static char *normalize_eols(const char *s,size_t length,bool crlf,bool cr_only);
static size_t normalized_point(const char *s,size_t at,size_t newline_width) {
    size_t result=0;
    for(size_t i=0;i<at;i++) {
        if(s[i]=='\r' || s[i]=='\n') {
            if(s[i]=='\r' && i+1<at && s[i+1]=='\n')i++;
            result+=newline_width;
        } else result++;
    }
    return result;
}
static bool set_line_ending(Editor *e,const char *argument) {
    Buffer *b=editor_buffer(e);
    if(!argument){editor_prompt(e,"Line ending (lf/crlf/cr): ","set-line-ending","");return true;}
    bool crlf=!strcmp(argument,"crlf") || !strcmp(argument,"CRLF");
    bool cr_only=!strcmp(argument,"cr") || !strcmp(argument,"CR");
    if(!crlf && !cr_only && strcmp(argument,"lf") && strcmp(argument,"LF")) {
        editor_message(e,"Expected lf, crlf, or cr");return false;
    }
    if(b->readonly){editor_message(e,"Buffer is read-only");return false;}
    size_t length=text_size(&b->text);char *original=text_slice(&b->text,0,length);
    char *converted=normalize_eols(original,length,crlf,cr_only);
    bool changed=converted!=NULL;
    if(converted) {
        size_t point=normalized_point(original,b->point,crlf?2:1);
        size_t mark=normalized_point(original,b->mark,crlf?2:1);
        size_t pane_points[CP_MAX_PANES];
        for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id)
            pane_points[i]=normalized_point(original,i==e->active_pane?b->point:e->panes[i].point,crlf?2:1);
        unsigned char before=b->crlf?2:b->cr_only?3:1;
        bool ok=editor_set_text_deferred(e,converted,strlen(converted));free(converted);
        if(!ok){free(original);return false;}
        b->point=point;b->mark=mark;
        for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id)e->panes[i].point=pane_points[i];
        Edit *d=&b->history[b->history_pos-1];
        d->after_point=point;d->after_mark=mark;d->before_eol=before;d->after_eol=crlf?2:cr_only?3:1;
    }
    free(original);b->crlf=crlf;b->cr_only=cr_only;
    editor_message(e,"Line endings: %s",crlf?"CRLF":cr_only?"CR":"LF");
    /* Hooks can edit or undo. Publish only after all cursor/history/EOL
       metadata is complete, and never overwrite their resulting state. */
    if(changed)plugins_event(e,"text_changed");return true;
}
void editor_finish_search(Editor *e,bool cancel) {
    if(strncmp(e->prompt_command,"isearch-",8))return;
    Buffer *b=editor_by_id(e,e->search_buffer);
    if(b){
        size_t origin=e->search_origin,size=text_size(&b->text);
        if(origin>size)origin=size;
        while(origin && !text_boundary(&b->text,origin))origin--;
        if(cancel)b->point=origin;
        else if(*e->input){b->mark=origin;b->has_mark=true;b->selection_origin=CP_SELECTION_KEYBOARD;}
        b->mark_active=false;
    }
    if(!cancel && *e->input)snprintf(e->last_search,sizeof e->last_search,"%s",e->input);
    prompt_clear(e);e->search_has_match=false;e->search_failed=e->search_wrapped=false;
}
static bool undo(Editor *e,bool redo,long n) {
    Buffer *b=editor_buffer(e); if(b->readonly) { editor_message(e,"Buffer is read-only"); return false; }
    if(n<0) { redo=!redo;n=-n; }
    bool changed=false;const char *failure=NULL;
    while(n--) {
        if((!redo && !b->history_pos)||(redo && b->history_pos==b->history_len)) { failure=redo?"No further redo information":"No further undo information";break; }
        uint64_t group=b->history[redo?b->history_pos:b->history_pos-1].group;
        do {
            Edit *d=&b->history[redo?b->history_pos:b->history_pos-1];
            size_t pane_rows[CP_MAX_PANES],pane_offsets[CP_MAX_PANES];
            /* EOL conversion replaces a large span without changing line
               contents. Preserve live pane markers by line and in-line byte
               offset, including panes created or moved since the edit. */
            if(d->before_eol)for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id) {
                size_t point=e->panes[i].point;
                pane_rows[i]=text_line_of(&b->text,point);
                pane_offsets[i]=point-text_line_start(&b->text,pane_rows[i]);
            }
            editor_lex_invalidate(b,d->at);
            text_exchange(&b->text,d->at,redo?d->removed_len:d->added_len,&d->inactive);
            unsigned char selection=redo?d->after_selection:d->before_selection;
            b->has_mark=(selection&1)!=0;
            /* Keyboard marks stay inactive after history motion, so C-SPC
               starts a fresh region. Restore the visible mouse selection. */
            b->mark_active=(selection&6)==6;
            b->selection_origin=(selection&4)?CP_SELECTION_MOUSE:CP_SELECTION_KEYBOARD;
            if(d->before_eol) {
                for(int i=0;i<e->pane_count;i++)if(e->panes[i].buffer==b->id) {
                    size_t start=text_line_start(&b->text,pane_rows[i]),end=text_line_end(&b->text,pane_rows[i]);
                    e->panes[i].point=start+(pane_offsets[i]>end-start?end-start:pane_offsets[i]);
                }
            } else editor_relocate_panes(e,b,d->at,redo?d->removed_len:d->added_len,redo?d->added_len:d->removed_len);
            b->point=redo?d->after_point:d->before_point; b->mark=redo?d->after_mark:d->before_mark;
            b->state=redo?d->after_state:d->before_state;
            if(d->before_eol){unsigned char ending=redo?d->after_eol:d->before_eol;b->crlf=ending==2;b->cr_only=ending==3;}
            if(redo) b->history_pos++; else b->history_pos--;
            b->revision++;changed=true;
        } while((redo?b->history_pos<b->history_len:b->history_pos>0) && b->history[redo?b->history_pos:b->history_pos-1].group==group);
    }
    if(changed){b->goal_valid=false;plugins_event(e,"text_changed");}
    editor_message(e,"%s",failure?failure:redo?"Redo":"Undo");return !failure;
}
static bool show_text(Editor *e,const char *name,const char *s) {
    Buffer *b=NULL;
    for(size_t i=0;i<e->buffer_count;i++) if(!strcmp(e->buffers[i]->name,name)) b=e->buffers[i];
    if(b && (!b->diagnostic || b->path || b->state!=b->saved_state)) {
        editor_message(e,"Cannot display %s: name belongs to an editing buffer",name);return false;
    }
    if(!b) b=editor_new_buffer(e,name); if(!b) return false;
    editor_switch(e,b);b->diagnostic=true;b->readonly=false;
    bool ok=editor_set_text_deferred(e,s,strlen(s));b->point=0;b->saved_state=b->state;b->readonly=true;return ok;
}
static void query_next(Editor *e) {
    Buffer *b=editor_buffer(e); size_t at=editor_find(b,e->replace_from,b->point,false);
    b->mark_active=false;
    if(at==SIZE_MAX) { prompt_clear(e); editor_message(e,"Query replace finished (%zu replaced)",e->replace_count); return; }
    e->replace_at=at; b->point=at+strlen(e->replace_from);
    size_t n=strlen(e->replace_to);if(n>24)n=24;n=utf8_complete_prefix(e->replace_to,n);
    char label[100];snprintf(label,sizeof label,"Replace with \"%.*s%s\"? y/n/!/q: ",(int)n,e->replace_to,e->replace_to[n]?"...":"");
    editor_prompt(e,label,"query-step","");
}
static int window_text_rows(const Editor *e) {
    PaneRect rects[CP_MAX_PANES];editor_window_rects(e,e->rows,e->cols,rects);
    int height=rects[e->active_pane].height;
    return height>1?height-1:height;
}
static bool dispatch(Editor *e,const char *cmd,const char *arg,long count,bool explicit_count) {
    Buffer *b=editor_buffer(e); size_t size=text_size(&b->text); int previous_kind=e->last_kind;
    e->last_kind=0; bool line_motion=!strcmp(cmd,"next-line") || !strcmp(cmd,"previous-line");
    if(!line_motion) b->goal_valid=false;
#define CMD(name) (!strcmp(cmd,name))
    if(plugins_in_hook() && (CMD("find-file") || CMD("switch-to-buffer") || CMD("next-buffer") ||
       CMD("previous-buffer") || CMD("kill-buffer") || CMD("other-window") || CMD("delete-window") ||
       CMD("delete-other-windows") || CMD("split-window-below") || CMD("split-window-right") ||
       CMD("list-buffers") || CMD("describe-bindings") || CMD("kill-emacs") ||
       CMD("save-buffers-kill-terminal") || CMD("save-buffers-kill-emacs") ||
       CMD("save-some-buffers") || CMD("detach-client"))) {
        editor_message(e,"Cannot change buffers or windows from an editor hook");return false;
    }
    if(CMD("keyboard-quit")) {
        editor_finish_search(e,true);
        editor_close_cancel(e);
        plugins_cancel_prompt(e);
        b=editor_buffer(e);
        prompt_clear(e); e->key_prefix[0]=0; e->prefix_set=e->prefix_digits=e->prefix_negative=false; b->mark_active=false; e->macro_recording=false;
        editor_message(e,"Quit"); return true;
    }
    if(CMD("set-line-ending"))return set_line_ending(e,arg);
    if(CMD("safety-check"))return editor_safety_check(e);
    if(CMD("safety-approve"))return editor_safety_approve(e);
    if(CMD("safety-next"))return editor_safety_next(e);
    if(CMD("recovery-checkpoint"))return editor_recovery_tick(e,true);
    bool mouse_selection=b->selection_origin==CP_SELECTION_MOUSE && b->has_mark && b->mark_active && b->point!=b->mark;
    if(mouse_selection && (CMD("forward-char") || CMD("backward-char") || CMD("forward-word") || CMD("backward-word") ||
       CMD("beginning-of-line") || CMD("end-of-line") || CMD("beginning-of-buffer") || CMD("end-of-buffer") ||
       CMD("next-line") || CMD("previous-line") || CMD("goto-line") || CMD("goto-char") ||
       CMD("scroll-up-command") || CMD("scroll-down-command"))) {
        /* An ordinary arrow closes a mouse selection at its corresponding
           edge. Explicit numeric motion keeps the normal command count. */
        if(!explicit_count && count==1 && (CMD("forward-char") || CMD("backward-char"))) {
            size_t a=b->point<b->mark?b->point:b->mark,z=b->point>b->mark?b->point:b->mark;
            b->point=CMD("forward-char")?z:a;b->mark_active=false;return true;
        }
        b->mark_active=false;
    }
    if(CMD("forward-char") || CMD("backward-char")) { b->point=move_char(b,b->point,CMD("forward-char")?count:-count); return true; }
    if(CMD("forward-word") || CMD("backward-word")) { b->point=move_word(b,b->point,CMD("forward-word")?count:-count); return true; }
    if(CMD("beginning-of-line") || CMD("end-of-line")) {
        long line=(long)text_line_of(&b->text,b->point)+count-1; if(line<0) line=0;
        b->point=text_line_start(&b->text,(size_t)line); if(CMD("end-of-line")) b->point=eol(b,b->point); return true;
    }
    if(CMD("beginning-of-buffer") || CMD("end-of-buffer")) {
        b->mark=b->point; b->has_mark=true;b->selection_origin=CP_SELECTION_KEYBOARD;
        if(explicit_count) { long part=count<0?0:count>10?10:count; size_t ch=text_chars(&b->text)*(size_t)part/10; b->point=text_char_to_byte(&b->text,CMD("beginning-of-buffer")?ch:text_chars(&b->text)-ch); }
        else b->point=CMD("beginning-of-buffer")?0:size; return true;
    }
    if(line_motion) {
        if(!b->goal_valid) { b->goal=editor_column(b,b->point); b->goal_valid=true; }
        long row=(long)text_line_of(&b->text,b->point)+(CMD("next-line")?count:-count);
        if(row<0) row=0; if((size_t)row>=text_lines(&b->text)) row=(long)text_lines(&b->text)-1;
        b->point=editor_at_column(b,(size_t)row,b->goal); return true;
    }
    if(CMD("scroll-up-command") || CMD("scroll-down-command")) {
        long amount=explicit_count?count:(window_text_rows(e)-2); if(amount<1 && !explicit_count) amount=1;
        if(CMD("scroll-down-command")) amount=-amount;
        long row=(long)text_line_of(&b->text,b->point)+amount; if(row<0) row=0; if((size_t)row>=text_lines(&b->text)) row=(long)text_lines(&b->text)-1;
        b->point=editor_at_column(b,(size_t)row,editor_column(b,b->point));
        long top=(long)e->panes[e->active_pane].top+amount; e->panes[e->active_pane].top=top<0?0:(size_t)top; return true;
    }
    if(CMD("recenter-top-bottom")) {
        size_t line=text_line_of(&b->text,b->point),half=(size_t)window_text_rows(e)/2;
        e->panes[e->active_pane].top=line>half?line-half:0; return true;
    }
    if(CMD("newline") || CMD("newline-and-indent") || CMD("open-line")) {
        if(count<0 || count>100000) { editor_message(e,"Invalid newline count"); return false; }
        size_t old=mouse_selection?(b->point<b->mark?b->point:b->mark):b->point,indent=0,extra=0;
        size_t extra_tabs=0,extra_spaces=0;
        size_t start=text_line_start(&b->text,text_line_of(&b->text,old));
        if(CMD("newline-and-indent") || (CMD("newline") && b->auto_indent)) {
            /* Carry the actual indentation bytes. A leading tab must not be
               dropped or changed into spaces when a line is split. */
            size_t header_start=start;
            bool suite=editor_indent_opens_suite(b,old,&header_start);
            if(suite)start=header_start;
            size_t column=0;
            while(start+indent<old) {
                unsigned char c=text_byte(&b->text,start+indent);
                if(c!=' ' && c!='\t')break;
                column+=c=='\t'?(size_t)b->tab_width-column%(size_t)b->tab_width:1;
                indent++;
            }
            if(suite){
                size_t width=(size_t)b->indent_width,next=(size_t)b->tab_width-column%(size_t)b->tab_width;
                if(b->indent_tabs_mode && next<=width){extra_tabs=1+(width-next)/(size_t)b->tab_width;extra_spaces=(width-next)%(size_t)b->tab_width;}
                else extra_spaces=width;
                extra=extra_tabs+extra_spaces;
            }
        }
        size_t newline_width=b->crlf?2:1,step=indent+extra+newline_width;
        if((size_t)count>SIZE_MAX/step || (count>1 && step*(size_t)count>64u*1024u*1024u)){editor_message(e,"Newline insertion is too large");return false;}
        size_t length=step*(size_t)count;char *s=xmalloc(length);
        if(length) {
            memcpy(s,b->crlf?"\r\n":b->cr_only?"\r":"\n",newline_width);
            text_copy(&b->text,start,indent,s+newline_width);
            memset(s+newline_width+indent,'\t',extra_tabs);
            memset(s+newline_width+indent+extra_tabs,' ',extra_spaces);
            for(size_t i=step;i<length;i+=step)memcpy(s+i,s,step);
        }
        bool opening=CMD("open-line");
        size_t removed=opening && mouse_selection && length?
            (b->point>b->mark?b->point-b->mark:b->mark-b->point):0;
        bool ok=opening?editor_replace_deferred(e,old,removed,s,length):editor_insert(e,s,length);
        free(s);if(!ok)return false;
        if(opening) {
            b->point=old;
            if(length && b->history_pos)b->history[b->history_pos-1].after_point=old;
            if(length)plugins_event(e,"text_changed");
        }
        return true;
    }
    if(CMD("indent-for-tab-command"))return editor_indent_tab(e,count);
    if(CMD("delete-char") || CMD("backward-delete-char-untabify")) {
        if(mouse_selection && count) {
            size_t a=b->point<b->mark?b->point:b->mark,z=b->point>b->mark?b->point:b->mark;
            return editor_replace(e,a,z-a,"",0);
        }
        long n=CMD("delete-char")?count:-count; size_t at=move_char(b,b->point,n),a=at<b->point?at:b->point,z=at>b->point?at:b->point;
        if(explicit_count && CMD("delete-char")) { e->last_kind=1; return kill_range(e,a,z,n<0,false,previous_kind==1); }
        return editor_replace(e,a,z-a,"",0);
    }
    if(CMD("set-mark-command")) {
        bool was_keyboard=b->selection_origin==CP_SELECTION_KEYBOARD;b->selection_origin=CP_SELECTION_KEYBOARD;
        if(!explicit_count && b->mark_active && was_keyboard){b->mark_active=false;editor_message(e,"Mark deactivated");}
        else{b->mark=b->point;b->has_mark=b->mark_active=true;editor_message(e,"Mark set");}return true;
    }
    if(CMD("mark-whole-buffer")) { b->mark=size; b->has_mark=b->mark_active=true; b->point=0;b->selection_origin=CP_SELECTION_KEYBOARD;return true; }
    if(CMD("exchange-point-and-mark")) { if(!b->has_mark) { editor_message(e,"No mark set in this buffer"); return false; } size_t t=b->point;b->point=b->mark;b->mark=t;b->mark_active=true;b->selection_origin=CP_SELECTION_KEYBOARD;return true; }
    if(CMD("kill-region") || CMD("copy-region-as-kill")) {
        if(!b->has_mark) { editor_message(e,"The mark is not set"); return false; }
        b->selection_origin=CP_SELECTION_KEYBOARD;
        bool copy=CMD("copy-region-as-kill"); e->last_kind=copy?0:1;
        return kill_range(e,b->point,b->mark,b->point>b->mark,copy,!copy && previous_kind==1);
    }
    if(CMD("kill-line")) {
        size_t a=b->point,z;
        if(explicit_count) {
            long row=(long)text_line_of(&b->text,b->point);
            if(count>0) z=text_line_start(&b->text,(size_t)(row+count));
            else { long target=row+count; if(target<0) target=0; z=text_line_start(&b->text,(size_t)target); }
        } else {
            z=eol(b,b->point); bool whitespace=true;
            for(size_t i=b->point;i<z;i++) if(text_byte(&b->text,i)!=' ' && text_byte(&b->text,i)!='\t') { whitespace=false;break; }
            if(whitespace && z<size)z=text_line_start(&b->text,text_line_of(&b->text,b->point)+1);
        }
        e->last_kind=1; return kill_range(e,a,z,z<a,false,previous_kind==1);
    }
    if(CMD("kill-word") || CMD("backward-kill-word")) {
        size_t at=move_word(b,b->point,CMD("kill-word")?count:-count); e->last_kind=1; return kill_range(e,b->point,at,at<b->point,false,previous_kind==1);
    }
    if(CMD("yank") || CMD("yank-pop")) {
        if(!e->kill_count) { editor_message(e,"Kill ring is empty"); return false; }
        size_t removed=0;
        if(CMD("yank-pop")) {
            if(previous_kind!=2 || b->point!=e->yank_end ||
               (b->mark_active && b->mark!=e->yank_start)) { editor_message(e,"Previous command was not a yank"); return false; }
            e->yank_index=(int)(((long)e->yank_index+count)%e->kill_count); if(e->yank_index<0) e->yank_index+=e->kill_count;
            removed=e->yank_end-e->yank_start;
        } else {
            e->yank_index=explicit_count?(int)((count>0?count-1:0)%e->kill_count):0;e->yank_start=b->point;
            if(b->mark_active && b->has_mark) {
                e->yank_start=b->point<b->mark?b->point:b->mark;
                removed=(b->point>b->mark?b->point:b->mark)-e->yank_start;
            }
        }
        const char *s=e->kill_ring[e->yank_index];
        size_t length=strlen(s);uint64_t revision=b->revision;
        if(!editor_replace_deferred(e,e->yank_start,removed,s,length)) return false;
        b->point=e->yank_start+length;b->mark=e->yank_start;b->has_mark=true;b->selection_origin=CP_SELECTION_KEYBOARD;
        e->yank_end=b->point;e->last_kind=2;
        if(b->history_pos){Edit *d=&b->history[b->history_pos-1];d->after_point=b->point;d->after_mark=b->mark;d->after_selection=editor_selection(b);}
        if(b->revision!=revision){
            revision=b->revision;plugins_event(e,"text_changed");
            if(b->revision!=revision)e->last_kind=0;
        }
        return true;
    }
    if(CMD("undo") || CMD("undo-only") || CMD("redo") || CMD("undo-redo")) { e->last_kind=3;return undo(e,CMD("redo")||CMD("undo-redo"),count); }
    if(CMD("transpose-chars")) {
        if(!count) { editor_message(e,"Zero-argument transposition at mark is not supported"); return false; }
        size_t original_point=b->point;
        if(b->point && text_byte(&b->text,b->point)=='\n' && text_byte(&b->text,b->point-1)=='\r')b->point--;
        if(b->point==size && size) b->point=move_char(b,size,-1);
        for(long i=0;i<labs(count);i++) {
            size_t p=b->point;if(!p || p>=text_size(&b->text)){if(!i)b->point=original_point;return false;}
            size_t a=move_char(b,p,-1),z=move_char(b,p,1),left=p-a,right=z-p;
            char *s=text_slice(&b->text,a,z-a),*out=xmalloc(z-a);memcpy(out,s+left,right);memcpy(out+right,s,left);
            size_t history=b->history_pos;
            bool ok=editor_replace_deferred(e,a,z-a,out,z-a);free(s);free(out);if(!ok){if(!i)b->point=original_point;return false;}
            b->point=count>0?z:a;
            if(b->history_pos>history){Edit *edit=&b->history[history];if(!i)edit->before_point=original_point;edit->after_point=b->point;}
            plugins_event(e,"text_changed");
        }return true;
    }
    if(CMD("delete-horizontal-space")) {
        size_t a=b->point,z=a;
        while(a && (text_byte(&b->text,a-1)==' '||text_byte(&b->text,a-1)=='\t')) a--;
        while(z<size && (text_byte(&b->text,z)==' '||text_byte(&b->text,z)=='\t')) z++;
        return editor_replace(e,a,z-a,"",0);
    }
    if(CMD("upcase-word") || CMD("downcase-word") || CMD("capitalize-word")) {
        size_t old=b->point,z=move_word(b,old,count),a=old; if(z<a){size_t t=a;a=z;z=t;}
        if(a==z)return true;
        char *s=text_slice(&b->text,a,z-a); size_t cap=(z-a)*4+1;char *out=xmalloc(cap);size_t used=0;bool first=true;
        for(size_t i=0;i<z-a;) { size_t k;uint32_t c=utf8_decode(s+i,z-a-i,&k);i+=k;
            if(iswalnum(c)) { c=(CMD("upcase-word")||(CMD("capitalize-word")&&first))?towupper(c):towlower(c);first=false; } else first=true;
            char tmp[MB_LEN_MAX];mbstate_t st={0};size_t n=wcrtomb(tmp,(wchar_t)c,&st);
            if(n==(size_t)-1) { n=k;memcpy(tmp,s+i-k,k); }memcpy(out+used,tmp,n);used+=n;
        }
        bool ok=editor_replace_deferred(e,a,z-a,out,used);free(s);free(out);
        if(ok){b->point=a+used;if(b->history_pos)b->history[b->history_pos-1].after_point=b->point;plugins_event(e,"text_changed");}
        return ok;
    }
    if(CMD("find-file")) {
        if(arg)return editor_open(e,arg);
        char dir[CP_PROMPT_MAX];
        if(b->path){
            const char *slash=strrchr(b->path,'/');
            size_t len=slash?(size_t)(slash-b->path+1):0;
            if(len>=sizeof dir){editor_message(e,"Directory name too long");return false;}
            memcpy(dir,b->path,len);dir[len]=0;
        }else if(b->directory){
            if(strlen(b->directory)>=sizeof dir){editor_message(e,"Directory name too long");return false;}
            strcpy(dir,b->directory);
        }else if(!getcwd(dir,sizeof dir) || !utf8_valid(dir,strlen(dir))){
            editor_message(e,"Cannot read working directory as UTF-8");return false;
        }
        size_t len=strlen(dir);
        if(len && dir[len-1]!='/'){
            if(len+1>=sizeof dir){editor_message(e,"Directory name too long");return false;}
            dir[len]='/';dir[len+1]=0;
        }
        editor_prompt(e,"Find file: ",cmd,dir);return true;
    }
    if(CMD("save-buffer") || CMD("force-save-buffer") || CMD("write-file")) {
        if(b->directory){editor_message(e,"Cannot save a directory listing");return false;}
        if(CMD("write-file") && !arg) {editor_prompt(e,"Write file: ",cmd,b->path?b->path:"");return true;}
        if(!arg && !b->path) {editor_prompt(e,"File to save in: ","write-file","");return true;}
        return editor_save(e,arg,CMD("force-save-buffer"));
    }
    if(CMD("save-buffers-kill-terminal") || CMD("save-buffers-kill-emacs") || CMD("save-some-buffers"))
        return editor_save_query(e,!CMD("save-some-buffers"),explicit_count);
    if(CMD("kill-emacs")) {e->quit=true;return true;}
    if(CMD("detach-client")) {e->detach=true;return true;}
    if(CMD("execute-extended-command")) {if(!arg){editor_prompt(e,"M-x ",cmd,"");return true;}return editor_command(e,arg,NULL,count,explicit_count);}
    if(CMD("goto-line") || CMD("goto-char")) {
        if(!arg && !explicit_count) {editor_prompt(e,CMD("goto-line")?"Goto line: ":"Goto char: ",cmd,"");return true;}
        long value=count; if(arg){char *end;errno=0;value=strtol(arg,&end,10);if(errno || *end || value<1){editor_message(e,"Expected a positive integer");return false;}}
        b->point=CMD("goto-line")?text_line_start(&b->text,(size_t)(value>0?value-1:0)):text_char_to_byte(&b->text,(size_t)(value>0?value-1:0));return true;
    }
    if(CMD("isearch-forward") || CMD("isearch-backward")) {
        e->search_origin=e->search_limit=b->point;e->search_backward=CMD("isearch-backward");e->search_failed=e->search_wrapped=false;e->search_good[0]=0;
        e->search_buffer=b->id;e->search_has_match=false;e->search_revision=b->revision;b->mark_active=false;
        editor_prompt(e,e->search_backward?"I-search backward: ":"I-search: ",cmd,arg?arg:"");
        if(*e->input)search_update(e,false);return true;
    }
    if(CMD("query-replace") || CMD("replace-string")) {
        if(b->readonly){editor_message(e,"Buffer is read-only");return false;}
        if(!arg){e->replace_count=0;b->mark_active=false;editor_prompt(e,CMD("query-replace")?"Query replace: ":"Replace string: ",CMD("query-replace")?"query-from":"replace-from","");return true;}
        editor_message(e,"Use interactive M-%% or the replace protocol operation");return false;
    }
    if(CMD("switch-to-buffer")) {
        if(!arg){editor_prompt(e,"Switch to buffer: ",cmd,"");return true;}
        if(!*arg && e->buffer_count>1){editor_switch(e,e->buffers[(e->current+1)%e->buffer_count]);return true;}
        for(size_t i=0;i<e->buffer_count;i++) if(!strcmp(e->buffers[i]->name,arg)){editor_switch(e,e->buffers[i]);return true;}
        Buffer *newbuf=editor_new_buffer(e,*arg?arg:"*scratch*");if(newbuf){editor_switch(e,newbuf);plugins_event(e,"after_open");}return newbuf!=NULL;
    }
    if(CMD("next-buffer") || CMD("previous-buffer")) {long next=e->current+(CMD("next-buffer")?count:-count);next%=(long)e->buffer_count;if(next<0)next+=(long)e->buffer_count;editor_switch(e,e->buffers[next]);return true;}
    if(CMD("kill-buffer")) {
        if(!arg){editor_prompt(e,"Kill buffer: ",cmd,b->name);return true;}
        Buffer *target=NULL;for(size_t i=0;i<e->buffer_count;i++) if(!strcmp(e->buffers[i]->name,arg))target=e->buffers[i];
        if(!target){editor_message(e,"No such buffer");return false;}
        return editor_kill_query(e,target);
    }
    if(CMD("list-buffers")) {
        size_t cap=2048+e->buffer_count*512;char *out=xmalloc(cap);size_t n=(size_t)snprintf(out,cap,"Buffers\n\n  ID  Modified  Bytes  Mode  Name  File\n");
        for(size_t i=0;i<e->buffer_count;i++){
            Buffer *q=e->buffers[i];if(!*q->name)continue;const char *path=q->path?q->path:"";
            size_t name_len=strlen(q->name),path_len=strlen(path);if(name_len>100)name_len=100;if(path_len>200)path_len=200;
            name_len=utf8_complete_prefix(q->name,name_len);path_len=utf8_complete_prefix(path,path_len);
            n+=(size_t)snprintf(out+n,cap-n,"%4d  %c  %zu  %s  %.*s  %.*s\n",q->id,q->state!=q->saved_state?'*':' ',text_size(&q->text),q->mode,(int)name_len,q->name,(int)path_len,path);
        }
        bool ok=show_text(e,"*Buffer List*",out);free(out);return ok;
    }
    if(CMD("split-window-below") || CMD("split-window-right"))
        return editor_split_window(e,CMD("split-window-right"))>=0;
    if(CMD("other-window")) {
        e->panes[e->active_pane].point=b->point;
        /* Wrap in display order, including negative numeric arguments. */
        long n=(e->active_pane+count%e->pane_count)%e->pane_count;if(n<0)n+=e->pane_count;e->active_pane=(int)n;
        Buffer *q=editor_by_id(e,e->panes[n].buffer);if(q){editor_switch(e,q);q->point=e->panes[n].point>text_size(&q->text)?text_size(&q->text):e->panes[n].point;}return true;
    }
    if(CMD("delete-other-windows")){editor_only_window(e);return true;}
    if(CMD("delete-window"))return editor_delete_window(e);
    if(CMD("display-line-numbers-mode")){e->show_line_numbers=!e->show_line_numbers;return true;}
    if(CMD("toggle-read-only")){
        if(b->directory){editor_message(e,"Directory listings are read-only");return false;}
        b->readonly=!b->readonly;return true;
    }
    if(CMD("start-kbd-macro")) {
        if(e->macro_playing){editor_message(e,"Cannot redefine a keyboard macro during playback");return false;}
        for(size_t i=0;i<e->macro_len;i++)free(e->macro_keys[i]);e->macro_len=0;e->macro_recording=true;editor_message(e,"Defining keyboard macro");return true;
    }
    if(CMD("end-kbd-macro")){if(e->macro_playing){editor_message(e,"Cannot redefine a keyboard macro during playback");return false;}e->macro_recording=false;if(e->macro_len>=2 && !strcmp(e->macro_keys[e->macro_len-2],"C-x") && !strcmp(e->macro_keys[e->macro_len-1],")")){free(e->macro_keys[--e->macro_len]);free(e->macro_keys[--e->macro_len]);}editor_message(e,"Keyboard macro defined");return true;}
    if(CMD("call-last-kbd-macro")) {
        if(e->macro_playing || e->macro_recording){editor_message(e,"Recursive macro rejected");return false;}
        bool ok=true;e->macro_playing=true;
        for(long k=0;k<count && ok && !e->quit && !e->detach;k++)
            for(size_t i=0;i<e->macro_len && !e->quit && !e->detach;i++)
                if(!editor_key(e,e->macro_keys[i])){ok=false;break;}
        e->macro_playing=false;return ok;
    }
    if(CMD("describe-bindings")) {
        size_t cap=128+e->binding_count*(sizeof(Binding)+4);char *out=xmalloc(cap);size_t n=(size_t)snprintf(out,cap,"Key bindings\n\n");
        for(size_t i=0;i<e->binding_count;i++){Binding *k=&e->bindings[i];n+=(size_t)snprintf(out+n,cap-n,"%-16s %-45s %s\n",k->key,k->command,k->mode);}bool ok=show_text(e,"*Help*",out);free(out);return ok;
    }
    if(CMD("describe-mode")){editor_message(e,"%s | indentation: %s | step: %d | tab width: %d | auto-indent: %s | syntax: %s",b->mode,b->indent_tabs_mode?"tabs":"spaces",b->indent_width,b->tab_width,b->auto_indent?"on":"off",b->syntax.name);return true;}
    if(CMD("auto-fill-mode")){editor_message(e,"Auto-fill is not implemented; no setting changed");return false;}
    if(plugins_command(e,cmd,arg,count))return true;
    if(!*e->message)editor_message(e,"Unknown command: %s",cmd);return false;
#undef CMD
}
bool editor_command(Editor *e,const char *cmd,const char *arg,long count,bool explicit_count) {
    if(e->python_prompt && strcmp(cmd,"keyboard-quit") && strcmp(cmd,"kill-emacs")){
        editor_message(e,"Finish or cancel the plugin prompt first");return false;
    }
    if(e->command_depth>=32){editor_message(e,"Command recursion limit reached");return false;}
    if(count < -100000 || count > 100000){editor_message(e,"Numeric argument exceeds safety limit");return false;}
    bool outer=e->command_depth++==0;if(outer){
        e->group++;e->message[0]=0;
        /* Direct API commands can replace the current prompt, including
           through the separate close/save query state machine. */
        if(e->completions)clear_completions(e);
    }
    bool ok=dispatch(e,cmd,arg,count,explicit_count);e->command_depth--;
    if(outer)snprintf(e->last_command,sizeof e->last_command,"%s",cmd);return ok;
}
static size_t str_prev(const char *s,size_t i){if(i){do{i--;}while(i && ((unsigned char)s[i]&0xc0)==0x80);}return i;}
static size_t str_next(const char *s,size_t i){if(s[i]){do{i++;}while(s[i] && ((unsigned char)s[i]&0xc0)==0x80);}return i;}
static bool directory_prompt(const char *cmd) {
    return !strcmp(cmd,"plugin-directory") || !strcmp(cmd,"dired") || !strcmp(cmd,"dired-other-window");
}
static bool filename_prompt(const char *cmd) {
    return default_directory_prompt(cmd) || directory_prompt(cmd) ||
        !strcmp(cmd,"find-file-other-window") || !strcmp(cmd,"write-file") || !strcmp(cmd,"close-save-file");
}
static const char *relative_base(const Editor *e) {
    if(!default_directory_prompt(e->prompt_command) || e->input[0]=='/' ||
       (e->input[0]=='~' && (!e->input[1] || e->input[1]=='/')))return "";
    return e->prompt_directory;
}
static bool input_replace(Editor *e,size_t from,size_t to,const char *s,size_t n) {
    size_t len=strlen(e->input);
    if(n>=sizeof e->input-(len-(to-from))){editor_message(e,"Minibuffer input too long");return false;}
    memmove(e->input+from+n,e->input+to,len-to+1);
    memcpy(e->input+from,s,n);e->input_point=from+n;
    return true;
}
static bool input_insert(Editor *e,const char *s) {
    size_t at=e->input_point;
    clear_completions(e);
    /* A second slash or ~/ replaces a prefilled directory. Do this at
       the edit boundary, so a literal pasted path is not rewritten inside. */
    if(at && filename_prompt(e->prompt_command)) {
        if(e->input[at-1]=='/' && (s[0]=='/' || !strncmp(s,"~/",2)))
            return input_replace(e,0,at,s,strlen(s));
        if(at>=2 && e->input[at-2]=='/' && e->input[at-1]=='~' && s[0]=='/'){
            size_t n=strlen(s);
            if(n>=sizeof e->input-1){editor_message(e,"Minibuffer input too long");return false;}
            char home[CP_PROMPT_MAX]="~";memcpy(home+1,s,n);
            return input_replace(e,0,at,home,n+1);
        }
    }
    return input_replace(e,at,at,s,strlen(s));
}
static void search_label(Editor *e) {
    snprintf(e->prompt,sizeof e->prompt,"%sI-search%s: ",e->search_failed?"Failing ":e->search_wrapped?"Wrapped ":"",e->search_backward?" backward":"");
}
static void search_update(Editor *e,bool repeat) {
    Buffer *b=editor_buffer(e);size_t size=text_size(&b->text),length=strlen(e->input);
    if(b->id!=e->search_buffer){editor_finish_search(e,false);editor_message(e,"Search ended after buffer change");return;}
    if(e->search_revision!=b->revision){
        e->search_has_match=false;e->search_good[0]=0;e->search_revision=b->revision;
        if(e->search_origin>size)e->search_origin=size;
        while(e->search_origin && !text_boundary(&b->text,e->search_origin))e->search_origin--;
        e->search_limit=e->search_origin;
    }
    if(!length){
        b->point=e->search_origin;e->search_limit=e->search_origin;e->search_has_match=false;
        e->search_failed=e->search_wrapped=false;e->search_good[0]=0;search_label(e);return;
    }
    size_t start=e->search_limit;
    if(repeat){
        start=e->search_has_match?(e->search_backward?e->search_match_start:e->search_match_end):b->point;
    } else if(e->search_has_match && length>=strlen(e->search_good) &&
              !strncmp(e->input,e->search_good,strlen(e->search_good))){
        /* Refine the current occurrence after C-s/C-r instead of jumping back
           to the original occurrence on every typed character. Backward search
           may extend this match, but never past the current search boundary.
           Shortening or editing an earlier character must restart at the last
           explicit repeat's anchor: an earlier, shorter match can reappear. */
        start=e->search_match_start;
        if(e->search_backward){
            start=length>size-start?size:start+length;
            if(start>e->search_limit)start=e->search_limit;
        }
    }
    size_t limit=repeat?start:e->search_limit;
    size_t at=editor_find(b,e->input,start,e->search_backward);
    if(at==SIZE_MAX && repeat){
        limit=e->search_backward?size:0;
        at=editor_find(b,e->input,limit,e->search_backward);
        if(at!=SIZE_MAX)e->search_wrapped=true;
    }
    e->search_failed=at==SIZE_MAX;
    if(!e->search_failed){
        e->search_match_start=at;e->search_match_end=at+length;e->search_has_match=true;e->search_limit=limit;
        b->point=e->search_backward?at:at+length;
        snprintf(e->search_good,sizeof e->search_good,"%s",e->input);
    }
    /* A failing extension keeps the last successful occurrence in view. */
    search_label(e);
}
/* Complete the component containing point. Text beyond the next slash must
   not affect the directory lookup or be lost when choosing a candidate. */
static size_t component_start(const Editor *e) {
    size_t at=e->input_point;
    while(at && e->input[at-1]!='/')at--;
    return at;
}
static size_t component_end(const Editor *e) {
    return e->input_point+strcspn(e->input+e->input_point,"/");
}
static bool use_candidate(Editor *e,const char *name) {
    size_t end=component_end(e),n=strlen(name);
    if(e->input[end]=='/' && n && name[n-1]=='/')n--;
    return input_replace(e,component_start(e),end,name,n);
}
static int compare_candidates(const void *a,const void *b) {
    return strcmp(json_object_get_string(*(json_object *const *)a),
                  json_object_get_string(*(json_object *const *)b));
}
static bool ignored_candidate(const char *name,size_t n) {
    /* Like completion-ignored-extensions, these still appear in the list
       and remain eligible when there is no better match. */
    static const char *const ignored[]={"~",".o",".a",".so",".bin",".elc",".class",".pyc",".pyo",NULL};
    if(!strcmp(name,"./") || !strcmp(name,"../") || !strcmp(name,".git/") ||
       !strcmp(name,".svn/") || !strcmp(name,".hg/"))return true;
    for(size_t i=0;ignored[i];i++) {
        size_t k=strlen(ignored[i]);
        if(n>k && !strcmp(name+n-k,ignored[i]))return true;
    }
    return false;
}
static json_object *file_candidates(Editor *e) {
    size_t start=component_start(e),end=component_end(e);
    size_t prefix=e->input_point-start,suffix=end-e->input_point;
    bool directories=directory_prompt(e->prompt_command) || e->input[end]=='/';
    char path[CP_PROMPT_MAX];
    const char *home=getenv("HOME");
    int size;
    if(start>=2 && !strncmp(e->input,"~/",2))
        size=snprintf(path,sizeof path,"%s%.*s",home?home:".",(int)start-1,e->input+1);
    else size=snprintf(path,sizeof path,"%s%.*s",relative_base(e),start?(int)start:1,start?e->input:".");
    if(size<0 || (size_t)size>=sizeof path){editor_message(e,"Directory name too long");return NULL;}
    DIR *dir=opendir(path);
    if(!dir){editor_message(e,"Cannot read directory: %s",strerror(errno));return NULL;}
    json_object *names=json_object_new_array();
    for(;;) {
        errno=0;struct dirent *entry=readdir(dir);
        if(!entry) {
            if(errno){editor_message(e,"Cannot read directory: %s",strerror(errno));goto fail;}
            break;
        }
        const char *name=entry->d_name;size_t n=strlen(name);
        if(n<prefix+suffix || memcmp(name,e->input+start,prefix) ||
           memcmp(name+n-suffix,e->input+e->input_point,suffix) || !utf8_valid(name,n))continue;
        bool isdir=entry->d_type==DT_DIR;
        if(entry->d_type==DT_UNKNOWN || entry->d_type==DT_LNK) {
            struct stat st;
            isdir=fstatat(dirfd(dir),name,&st,0)==0 && S_ISDIR(st.st_mode);
        }
        if(directories && !isdir)continue;
        /* Do not offer a partial scan as a unique filename. */
        if(json_object_array_length(names)>=65536) {
            editor_message(e,"Too many completions; type a longer prefix");goto fail;
        }
        /* Some remote filesystems return names longer than NAME_MAX. */
        char item[CP_PROMPT_MAX];
        if(n>=sizeof item){editor_message(e,"Filename too long for minibuffer");goto fail;}
        memcpy(item,name,n);
        if(isdir)item[n++]='/';
        json_object_array_add(names,json_object_new_string_len(item,(int)n));
    }
    closedir(dir);
    if(!json_object_array_length(names)){
        editor_message(e,"No completions");json_object_put(names);return NULL;
    }
    json_object_array_sort(names,compare_candidates);
    return names;
fail:
    closedir(dir);json_object_put(names);return NULL;
}
static void complete_file(Editor *e,bool list_only) {
    size_t start=component_start(e),end=component_end(e);
    if(!list_only && !strcmp(e->input+start,"~") && end==e->input_point){
        input_replace(e,0,end,"~/",2);return;
    }
    json_object *names=file_candidates(e);if(!names)return;
    size_t count=json_object_array_length(names),prefix=e->input_point-start,suffix=end-e->input_point;
    size_t matches=0,common=0;const char *first=NULL;
    bool exact=!prefix && !suffix;
    if(!list_only) {
        for(int pass=0;pass<2 && !matches;pass++) {
            for(size_t i=0;i<count;i++) {
                const char *name=json_object_get_string(json_object_array_get_idx(names,i));
                size_t n=strlen(name);
                if(!pass && ignored_candidate(name,n))continue;
                if(!strcmp(name,e->input+start))exact=true;
                n-=suffix+(name[n-1]=='/');
                if(!matches){first=name;common=n;}
                else {size_t k=0;while(k<common && k<n && name[k]==first[k])k++;common=k;}
                matches++;
            }
        }
        if(matches==1) {
            if(exact && prefix)editor_message(e,"Sole completion");
            use_candidate(e,first);json_object_put(names);return;
        }
        common=utf8_complete_prefix(first,common);
        if(common>prefix) {
            input_replace(e,start,e->input_point,first,common);
            json_object_put(names);return;
        }
    }
    e->completions=names;e->completion_generation++;
    e->completion_pending=exact && !list_only;
    if(e->completion_pending)editor_message(e,"Complete, but not unique");
}
size_t editor_completion_rows(int rows) {
    return rows<4?1:(size_t)(rows-2)/2;
}
/* A second TAB on an exact match reveals alternatives. Further TABs
   scroll them until M-v selects the list or editing resumes. */
static bool completion_key(Editor *e,const char *key) {
    size_t count=json_object_array_length(e->completions),page=editor_completion_rows(e->rows);
    size_t i=e->completion_index;
    bool tab=!strcmp(key,"TAB"),backtab=!strcmp(key,"<backtab>");
    if(!e->completion_focus && (tab || !strcmp(key,"?"))) {
        if(!e->completion_pending && tab)i+=page;
        e->completion_index=i<count?i:0;e->completion_pending=false;return true;
    }
    if(!strcmp(key,"M-v") || !strcmp(key,"<prior>")){
        e->completion_pending=false;e->completion_focus=true;return true;
    }
    bool forward=!strcmp(key,"<down>") || !strcmp(key,"C-n");
    bool backward=!strcmp(key,"<up>") || !strcmp(key,"C-p") || backtab;
    if(e->completion_focus) {
        forward|=tab || !strcmp(key,"n") || !strcmp(key,"<right>") || !strcmp(key,"C-f");
        backward|=!strcmp(key,"p") || !strcmp(key,"<left>") || !strcmp(key,"C-b");
        if(!strcmp(key,"q") || !strcmp(key,"z")){clear_completions(e);return true;}
        if(!strcmp(key,"RET")){
            const char *name=json_object_get_string(json_object_array_get_idx(e->completions,i));
            bool directory=name[strlen(name)-1]=='/';
            if(!use_candidate(e,name))return true;
            clear_completions(e);
            return directory; /* Files continue through the prompt's usual RET handler. */
        }
    }
    if(forward || backward){
        if(e->completion_focus || backward)i=forward?(i+1)%count:(i+count-1)%count;
        e->completion_index=i;e->completion_pending=false;e->completion_focus=true;
        return true;
    }
    clear_completions(e);return false;
}
static void complete_input(Editor *e) {
    json_object *names=NULL;
    if(!strcmp(e->prompt_command,"execute-extended-command"))names=editor_command_names(e);
    else if(!strcmp(e->prompt_command,"switch-to-buffer") || !strcmp(e->prompt_command,"kill-buffer")){names=json_object_new_array();for(size_t i=0;i<e->buffer_count;i++)if(*e->buffers[i]->name)json_object_array_add(names,json_object_new_string(e->buffers[i]->name));}
    else if(filename_prompt(e->prompt_command)){complete_file(e,false);return;}
    if(!names){editor_message(e,"No completion source for this prompt");return;}
    size_t len=strlen(e->input),common=0;const char *first=NULL;int matches=0;char choices[1800]="";
    for(size_t i=0;i<json_object_array_length(names);i++) {const char *s=json_object_get_string(json_object_array_get_idx(names,i));if(strncmp(s,e->input,len))continue;
        if(!first){first=s;common=strlen(s);}else{size_t k=0;while(k<common && first[k]==s[k])k++;common=k;}matches++;
        if(strlen(choices)+strlen(s)+3<sizeof choices){strcat(choices,s);strcat(choices,"  ");}}
    if(first){if(common>=sizeof e->input)common=sizeof e->input-1;while(common && ((unsigned char)first[common]&0xc0)==0x80)common--;memcpy(e->input,first,common);e->input[common]=0;e->input_point=common;}
    editor_message(e,matches?"%s":"No completions",choices);json_object_put(names);
}
static bool buffer_key(Editor *e,const char *key);
static bool prompt_key(Editor *e,const char *key) {
    e->message[0]=0;
    if(e->completions && completion_key(e,key))return true;
    if(!strcmp(key,"?") && filename_prompt(e->prompt_command)){complete_file(e,true);return true;}
    bool search=!strncmp(e->prompt_command,"isearch-",8);
    bool handled=false;bool close_ok=editor_close_key(e,key,&handled);if(handled)return close_ok;
    if(!strcmp(e->prompt_command,"query-step")) {
        if(!strcmp(key,"q")||!strcmp(key,"RET")||!strcmp(key,"C-g")){prompt_clear(e);editor_buffer(e)->mark_active=false;editor_message(e,"Query replace stopped (%zu replaced)",e->replace_count);return true;}
        if(!strcmp(key,"y")||!strcmp(key,"!")){
            bool all=!strcmp(key,"!");
            do {
                Buffer *b=editor_buffer(e);size_t at=e->replace_at,length=strlen(e->replace_to);
                e->group++;
                if(!editor_replace_deferred(e,at,strlen(e->replace_from),e->replace_to,length)){prompt_clear(e);return false;}
                b->point=at+length;
                if(b->history_pos)b->history[b->history_pos-1].after_point=b->point;
                e->replace_count++;
                uint64_t revision=b->revision;size_t point=b->point;
                plugins_event(e,"text_changed");
                /* A hook may undo, format, or move point. Its result is now
                   authoritative; stale replacement coordinates must neither
                   overwrite that point nor edit another occurrence. */
                if(b->revision!=revision || b->point!=point) {
                    if(!strcmp(e->prompt_command,"query-step"))prompt_clear(e);
                    editor_message(e,"Query replace stopped: a hook changed the buffer or point");return false;
                }
                if(strcmp(e->prompt_command,"query-step"))return true;
                query_next(e);
            } while(all && *e->prompt_command);
            return true;
        }
        if(!strcmp(key,"n")){query_next(e);return true;}editor_message(e,"y: replace  n: skip  !: replace all  q: finish");return true;
    }
    if(!strcmp(key,"C-g")) {
        if(search && e->search_failed){
            snprintf(e->input,sizeof e->input,"%s",e->search_good);e->input_point=strlen(e->input);e->search_failed=false;
            editor_buffer(e)->point=e->search_has_match?(e->search_backward?e->search_match_start:e->search_match_end):e->search_origin;
            if(!*e->input)e->search_wrapped=false;search_label(e);return true;
        }
        return editor_command(e,"keyboard-quit",NULL,1,false);
    }
    if(search && (!strcmp(key,"C-s")||!strcmp(key,"C-r"))){
        bool backward=!strcmp(key,"C-r"),changed=backward!=e->search_backward;e->search_backward=backward;
        if(!*e->input){snprintf(e->input,sizeof e->input,"%s",e->last_search);e->input_point=strlen(e->input);}
        if(changed && e->search_has_match){
            /* Keep the new direction's anchor even if retrying a failed
               extension finds nothing. C-g or DEL can restore this match. */
            e->search_limit=backward?e->search_match_end:e->search_match_start;
            if(!e->search_failed){
                editor_buffer(e)->point=backward?e->search_match_start:e->search_match_end;
                search_label(e);return true;
            }
        }
        search_update(e,true);return true;
    }
    if(!strcmp(key,"RET")) {
        if(search){editor_finish_search(e,false);editor_message(e,"Search finished; mark saved where search started");return true;}
        char cmd[100],arg[CP_PROMPT_MAX];strcpy(cmd,e->prompt_command);
        /* Python callbacks receive exactly what the user typed. Dired
           resolves relative paths against the same directory as TAB. */
        const char *base=!strcmp(cmd,"find-file") && *e->input?relative_base(e):"";
        if(strlen(base)+strlen(e->input)>=sizeof arg){editor_message(e,"File name too long");return false;}
        strcpy(arg,base);strcat(arg,e->input);prompt_clear(e);
        if(!strncmp(cmd,"plugin-",7))return plugins_reply(e,arg);
        if(!strcmp(cmd,"query-from")||!strcmp(cmd,"replace-from")){if(!*arg){editor_message(e,"Empty search string");return false;}strcpy(e->replace_from,arg);editor_prompt(e,"Replace with: ",!strcmp(cmd,"query-from")?"query-to":"replace-to","");return true;}
        if(!strcmp(cmd,"query-to")||!strcmp(cmd,"replace-to")){strcpy(e->replace_to,arg);query_next(e);if(!strcmp(cmd,"replace-to") && *e->prompt_command)return prompt_key(e,"!");return true;}
        return editor_command(e,cmd,arg,1,false);
    }
    if(!strcmp(key,"TAB")){if(search){if(!input_insert(e,"\t"))return false;search_update(e,false);}else complete_input(e);return true;}
    bool changed=true;
    if(!strcmp(key,"C-a")){e->input_point=0;changed=false;}
    else if(!strcmp(key,"C-e")){e->input_point=strlen(e->input);changed=false;}
    else if(!strcmp(key,"C-b")||!strcmp(key,"<left>")){e->input_point=str_prev(e->input,e->input_point);changed=false;}
    else if(!strcmp(key,"C-f")||!strcmp(key,"<right>")){e->input_point=str_next(e->input,e->input_point);changed=false;}
    else if(!strcmp(key,"DEL")){size_t at=str_prev(e->input,e->input_point);memmove(e->input+at,e->input+e->input_point,strlen(e->input)-e->input_point+1);e->input_point=at;}
    else if(!strcmp(key,"C-d")||!strcmp(key,"<delete>")){size_t z=str_next(e->input,e->input_point);memmove(e->input+e->input_point,e->input+z,strlen(e->input)-z+1);}
    else if(!strcmp(key,"C-k"))e->input[e->input_point]=0;
    else if(!strcmp(key,"C-y")){if(e->kill_count && !input_insert(e,e->kill_ring[0]))return false;}
    else if(key[0] && (strlen(key)==1 || (unsigned char)key[0]>=128)){if(!input_insert(e,key))return false;}
    else if(search){
        /* editor_key already recorded this keystroke. Redispatching through
           it would replay a motion or deletion twice in a keyboard macro. */
        editor_finish_search(e,false);return buffer_key(e,key);
    }
    else {editor_message(e,"Key not available in minibuffer: %s",key);return false;}
    if(search && changed)search_update(e,false);return true;
}
bool editor_key_valid(const char *key,size_t length) {
    if(!key || !length || length>80)return false;
    if(length==1)return (unsigned char)*key>=32 && (unsigned char)*key<127;
    if(!utf8_valid(key,length))return false;
    for(size_t i=0;i<length;) {
        size_t used;uint32_t c=utf8_decode(key+i,length-i,&used);
        if(c<32 || (c>=127 && c<=159))return false;
        i+=used;
    }
    return true;
}
bool editor_key(Editor *e,const char *key) {
    if(!key || !editor_key_valid(key,strlen(key))){editor_message(e,"Invalid key token; use canonical control-key names");return false;}
    if(e->macro_recording && !e->macro_playing) {
        if(e->macro_len>=10000){e->macro_recording=false;editor_message(e,"Macro size limit reached");return false;}
        if(e->macro_len==e->macro_cap){e->macro_cap=e->macro_cap?e->macro_cap*2:64;e->macro_keys=xrealloc(e->macro_keys,e->macro_cap*sizeof(char*));}e->macro_keys[e->macro_len++]=xstrdup(key);
    }
    if(*e->prompt_command)return prompt_key(e,key);
    return buffer_key(e,key);
}
static bool buffer_key(Editor *e,const char *key) {
    if(!strcmp(key,"C-g"))return editor_command(e,"keyboard-quit",NULL,1,false);
    if(!strcmp(key,"C-u") && !*e->key_prefix){
        if(!e->prefix_set){e->prefix_value=4;e->prefix_digits=false;e->prefix_negative=false;}else if(!e->prefix_digits && e->prefix_value<=25000)e->prefix_value*=4;
        e->prefix_set=true;editor_message(e,"Arg: %ld",e->prefix_value);return true;
    }
    bool meta_digit=strlen(key)==3 && key[0]=='M' && key[1]=='-' && (isdigit((unsigned char)key[2])||key[2]=='-');
    bool plain_digit=e->prefix_set && strlen(key)==1 && (isdigit((unsigned char)key[0])||key[0]=='-');
    if(!*e->key_prefix && (meta_digit||plain_digit)) {
        char c=meta_digit?key[2]:key[0];
        if(!e->prefix_set){e->prefix_value=0;e->prefix_digits=false;e->prefix_negative=false;}
        if(c=='-'){e->prefix_negative=true;e->prefix_value=e->prefix_digits?e->prefix_value:1;}
        else {if(!e->prefix_digits)e->prefix_value=0;if(e->prefix_value>10000){editor_message(e,"Argument limit reached");return false;}e->prefix_value=e->prefix_value*10+c-'0';e->prefix_digits=true;}
        e->prefix_set=true;editor_message(e,"Arg: %s%ld",e->prefix_negative?"-":"",e->prefix_value);return true;
    }
    char combined[100];const char *full=key;
    size_t prefix_len=strlen(e->key_prefix),key_len=strlen(key),len=key_len;
    if(prefix_len && prefix_len+1+key_len>=sizeof combined){
        e->key_prefix[0]=0;e->prefix_set=false;editor_message(e,"Key sequence is too long");return false;
    }
    if(prefix_len) {
        memcpy(combined,e->key_prefix,prefix_len);combined[prefix_len]=' ';
        memcpy(combined+prefix_len+1,key,key_len+1);
        full=combined;len+=prefix_len+1;
    }
    const char *command=NULL;bool is_prefix=false;Buffer *b=editor_buffer(e);
    /* Local commands override global ones in either registration order.
       An exact command always wins over a longer sequence sharing its prefix. */
    for(size_t i=e->binding_heads[binding_bucket(full)];i;i=e->bindings[i-1].previous) {
        Binding *k=&e->bindings[i-1];
        if(strncmp(k->key,full,len) || (*k->mode && strcmp(k->mode,b->mode)))continue;
        if(!k->key[len]){
            command=k->command;
            if(*k->mode)break;
        }else if(k->key[len]==' ')is_prefix=true;
    }
    if(command){
        /* A Python command may add/rebind keys and reallocate bindings while
           editor_command still needs its name after dispatch returns. */
        char name[100];strcpy(name,command);
        e->key_prefix[0]=0;long count=e->prefix_set?e->prefix_value:1;if(e->prefix_set && e->prefix_negative)count=-count;bool explicit_count=e->prefix_set;e->prefix_set=e->prefix_digits=e->prefix_negative=false;return editor_command(e,name,NULL,count,explicit_count);
    }
    if(is_prefix){strcpy(e->key_prefix,full);editor_message(e,"%s-",full);return true;}
    bool printable=!*e->key_prefix && (key_len==1 || (unsigned char)key[0]>=128);
    e->key_prefix[0]=0;
    if(printable) { /* editor_key already required a valid UTF-8 token. */
        long n=e->prefix_set?e->prefix_value:1;if(e->prefix_set && e->prefix_negative)n=-n;e->prefix_set=e->prefix_digits=e->prefix_negative=false;
        if(n<0 || n>100000){editor_message(e,"Invalid insertion count");return false;}
        e->group++;e->last_kind=0;e->message[0]=0;
        if(n==1)return editor_insert(e,key,key_len);
        size_t lenkey=strlen(key),lenall=lenkey*(size_t)n;char *s=xmalloc(lenall);for(long i=0;i<n;i++)memcpy(s+(size_t)i*lenkey,key,lenkey);
        bool ok=editor_insert(e,s,lenall);free(s);return ok;
    }
    e->prefix_set=false;editor_message(e,"%s is undefined",full);return false;
}

bool editor_external_yank(Editor *e,const char *s) {
    if(!utf8_valid(s,strlen(s)))return false;
    if(!*s)return true;
    editor_copy(e,s);
    return editor_command(e,"yank",NULL,1,false);
}

/* Programmatic insertion and the internal clipboard preserve raw bytes. */
bool editor_paste(Editor *e,const char *s) {
    size_t length=strlen(s);
    if(!utf8_valid(s,length)){editor_message(e,"Paste requires UTF-8 text without NUL bytes");return false;}
    if(!length)return true;
    if(*e->prompt_command) {
        e->message[0]=0;
        if(editor_close_blocks_paste(e) || strstr(e->prompt_command,"confirm") || !strcmp(e->prompt_command,"query-step")){
            editor_message(e,"Answer confirmation prompts with individual keys");return false;
        }
        if(!input_insert(e,s))return false;
        if(!strncmp(e->prompt_command,"isearch-",8))search_update(e,false);
        e->key_prefix[0]=0;e->prefix_set=e->prefix_digits=e->prefix_negative=false;
        return true;
    }
    Buffer *b=editor_buffer(e);size_t at=b->point,count=0;
    if(b->mark_active && b->has_mark) {
        at=b->point<b->mark?b->point:b->mark;
        count=(b->point>b->mark?b->point:b->mark)-at;
    }
    bool ok=editor_replace(e,at,count,s,length);
    if(ok){e->key_prefix[0]=0;e->prefix_set=e->prefix_digits=e->prefix_negative=false;}
    return ok;
}

static char *normalize_eols(const char *s,size_t length,bool crlf,bool cr_only) {
    size_t extra=0;
    bool convert=false;
    /* PuTTY and other terminals may encode clipboard newlines as CR. Files
       keep their raw bytes; only this explicitly identified input path is
       normalized. Avoid allocating/copying when its EOLs already match. */
    for(size_t i=0;i<length;i++) {
        if(s[i]!='\r' && s[i]!='\n')continue;
        bool pair=s[i]=='\r' && i+1<length && s[i+1]=='\n';
        if(crlf) { if(!pair){convert=true;extra++;} }
        else if(cr_only) { if(s[i]!='\r' || pair)convert=true; }
        else if(s[i]=='\r')convert=true;
        if(pair)i++;
    }
    if(!convert)return NULL;
    /* A real allocation cannot approach this bound, but keep arithmetic
       explicit rather than allowing a wrapped allocation size. */
    if(extra>SIZE_MAX-length-1){fputs("cpymacs: text is too large\n",stderr);exit(1);}
    char *text=xmalloc(length+extra+1);size_t used=0;
    for(size_t i=0;i<length;i++) {
        if(s[i]=='\r' || s[i]=='\n') {
            if(s[i]=='\r' && i+1<length && s[i+1]=='\n')i++;
            if(crlf || cr_only)text[used++]='\r';
            if(!cr_only)text[used++]='\n';
        } else text[used++]=s[i];
    }
    text[used]=0;return text;
}
bool editor_terminal_paste(Editor *e,const char *s) {
    Buffer *b=editor_buffer(e);
    char *text=normalize_eols(s,strlen(s),b->crlf,b->cr_only);
    bool ok=editor_paste(e,text?text:s);free(text);return ok;
}
