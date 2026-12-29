#define _XOPEN_SOURCE 700
#include "editor.h"
#include "transport.h"
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

/* Keep the text and byte ranges in the buffer even after the prompt ends.
   Only the live prompt owns the original strings and can submit a choice.
   Never repurpose a user's same-named file or another window's listing. */
static Buffer *listing_buffer(Editor *e) {
    for(size_t i=0;i<e->buffer_count;i++){
        Buffer *b=e->buffers[i];
        if(!b->completion_list)continue;
        int j=0;
        while(j<e->pane_count && e->panes[j].buffer!=b->id)j++;
        if(j==e->pane_count)return b;
    }
    return editor_new_buffer(e,"*Completions*");
}

static size_t display_width(const char *s) {
    size_t n=strlen(s),width=0;
    for(size_t i=0;i<n;){
        size_t bytes;uint32_t c=utf8_decode(s+i,n-i,&bytes);i+=bytes;
        int w=wcwidth((wchar_t)c);
        width+=w>=0?(size_t)w:(c<32 || c==127?2:1);
    }
    return width;
}

void editor_show_completions(Editor *e,json_object *names) {
    Buffer *b=listing_buffer(e);
    if(!b){json_object_put(names);return;}
    size_t count=json_object_array_length(names),longest=0,capacity=192;
    for(size_t i=0;i<count;i++){
        const char *name=json_object_get_string(json_object_array_get_idx(names,i));
        size_t width=display_width(name);
        if(width>longest)longest=width;
        capacity+=2*strlen(name)+2;
    }
    /* Horizontal layout uses a full tab stop per column. Rounding down
       the pitch can fit one more column than the initial estimate. */
    size_t width=e->cols>1?(size_t)e->cols-1:1;
    size_t columns=width/(longest+2);
    if(columns>count/2)columns=count/2;
    size_t pitch=columns?width/columns:width;
    columns=width/pitch;
    char *text=xmalloc(capacity);
    size_t at=(size_t)snprintf(text,capacity,
        "Type M-RET on a completion to select it.\n"
        "Type M-<down> or M-<up> to move point between completions.\n\n"
        "%zu possible completions:\n",count);
    free(b->completion_list);
    b->completion_list=xmalloc(count*sizeof(CompletionRange));
    b->completion_count=count;b->completion_columns=columns;
    for(size_t i=0;i<count;i++){
        if(i && i%columns==0)text[at++]='\n';
        else if(i){text[at++]=' ';text[at++]='\t';}
        b->completion_list[i].start=at;
        const char *name=json_object_get_string(json_object_array_get_idx(names,i));
        /* A newline, TAB or escape in a filename cannot create a fake row
           or column. Choosing it still inserts the exact unescaped bytes. */
        for(;*name;name++){
            unsigned char ch=(unsigned char)*name;
            if(ch<32 || ch==127){text[at++]='^';text[at++]=ch==127?'?':(char)(ch+64);}
            else text[at++]=*name;
        }
        b->completion_list[i].end=at;
    }
    text_free(&b->text);text_init_take(&b->text,text,at);
    b->tab_width=(int)pitch;b->readonly=true;
    strcpy(b->mode,"completion-list-mode");
    b->point=b->mark=0;b->mark_active=b->has_mark=b->goal_valid=false;
    b->column_cache.valid=b->seek_cache.valid=false;
    b->revision++;b->state=b->saved_state=++e->next_state;
    CompletionWindow *w=&e->completion;
    w->buffer=b;w->origin=e->active_pane;
    e->panes[w->origin].point=editor_buffer(e)->point;
    memcpy(w->original,e->panes,(size_t)e->pane_count*sizeof(Pane));
    e->panes[e->pane_count++]=(Pane){.buffer=b->id};
    e->completions=names;e->completion_generation++;
}

/* The minibuffer has no file buffer of its own. Use the initiating pane
   as the command target while the input cursor is in the minibuffer. */
void editor_completion_select(Editor *e,int pane) {
    CompletionWindow *w=&e->completion;
    if(!w->body && !w->focused && !w->saved_count && !e->completions)w->origin=e->active_pane;
    int target=pane<0?(w->only?e->pane_count-1:w->origin):pane;
    if(e->active_pane!=target){
        e->panes[e->active_pane].point=editor_buffer(e)->point;
        e->active_pane=target;
        Buffer *b=editor_by_id(e,e->panes[target].buffer);
        editor_switch(e,b);
        b->point=e->panes[target].point;
    }
    w->focused=pane>=0 && e->completions && pane==e->pane_count-1;
    w->body=pane>=0 && !w->focused;
}

/* Ordinary windows can be rearranged during an active minibuffer.
   Park the original tree on the first such change. The bottom window
   lives outside it, so split/delete only need to handle editing panes. */
void editor_completion_arrange(Editor *e,char key) {
    CompletionWindow *w=&e->completion;
    int last=e->pane_count-1;
    if(!w->body && !w->focused){
        editor_message(e,key=='1'?"Cannot expand minibuffer to full frame":
            key=='0'?"Attempt to delete minibuffer or sole ordinary window":"Cannot split minibuffer");
        return;
    }
    if(w->focused){
        if(key=='1')w->only=true;
        else if(key=='0' && !w->only){
            editor_clear_completions(e);
            editor_completion_select(e,e->active_pane);
        }else editor_message(e,"Cannot resize this completion window");
        return;
    }
    if(key=='0' && e->completions && last==1){
        w->only=true;editor_completion_select(e,last);return;
    }
    if(!w->saved_count){
        w->saved_count=e->pane_count-(e->completions?1:0);
        w->saved_layout=e->layout;w->saved_origin=w->origin;
        e->panes[e->active_pane].point=editor_buffer(e)->point;
        for(int i=0;i<w->saved_count;i++){
            /* Retain pre-list scroll positions, but take live markers.
               Edits since the listing appeared may have shifted UTF-8
               boundaries before the tree was parked. */
            if(e->completions)w->original[i].point=e->panes[i].point;
            else w->original[i]=e->panes[i];
        }
    }
    Pane listing={0};
    int rows=e->rows;
    if(e->completions){
        PaneRect rects[CP_MAX_PANES];
        editor_window_rects(e,rows,e->cols,rects);
        e->rows-=rects[last].height;
        listing=e->panes[last];e->pane_count--;
    }
    if(key=='0'){
        int removed=e->active_pane;
        if(editor_delete_window(e)){
            if(w->origin==removed)w->origin=e->active_pane;
            else if(w->origin>removed)w->origin--;
        }
    }else if(key=='1'){
        editor_only_window(e);w->origin=0;
        if(e->completions){
            json_object_put(e->completions);e->completions=NULL;w->buffer=NULL;
        }
    }else{
        int added=editor_split_window(e,key=='3');
        if(added>=0 && added<=w->origin)w->origin++;
    }
    e->rows=rows;
    if(e->completions)e->panes[e->pane_count++]=listing;
}

void editor_clear_completions(Editor *e) {
    CompletionWindow *w=&e->completion;
    e->completion_tab=e->completion_cx=e->completion_quote=false;
    if(!w->saved_count && !e->completions && !w->body && !w->origin)return;
    if(w->only || w->body || w->focused){
        w->only=false;editor_completion_select(e,-1);
    }
    if(e->completions){
        e->pane_count--;
        json_object_put(e->completions);e->completions=NULL;
    }
    if(w->saved_count){
        e->layout=w->saved_layout;e->pane_count=w->saved_count;
        memcpy(e->panes,w->original,(size_t)e->pane_count*sizeof(Pane));
        e->active_pane=w->saved_origin;
        Pane *origin=&e->panes[e->active_pane];
        Buffer *b=editor_by_id(e,origin->buffer);
        editor_switch(e,b);b->point=origin->point;
    }else if(w->buffer){
        for(int i=0;i<e->pane_count;i++){
            Pane *p=&e->panes[i],*saved=&w->original[i];
            if(p->point==saved->point){p->top=saved->top;p->left=saved->left;}
        }
    }
    *w=(CompletionWindow){0};
}

/* Lower bound on candidate starts. Point can also be on the help text,
   in whitespace, inside a multibyte candidate or at the end of a line. */
static size_t lower_bound(const Buffer *b,size_t point) {
    size_t lo=0,hi=b->completion_count;
    while(lo<hi){
        size_t mid=lo+(hi-lo)/2;
        if(b->completion_list[mid].start<point)lo=mid+1;else hi=mid;
    }
    return lo;
}

size_t editor_completion_at(const Buffer *b) {
    size_t i=lower_bound(b,b->point);
    if(i<b->completion_count && b->completion_list[i].start==b->point)return i;
    if(i && b->point<=b->completion_list[i-1].end)return i-1;
    return SIZE_MAX;
}

bool editor_completion_move(Buffer *b,const char *key) {
    size_t count=b->completion_count,cols=b->completion_columns;
    size_t i=editor_completion_at(b);
    bool forward=!strcmp(key,"n") || !strcmp(key,"TAB") || !strcmp(key,"<right>") || !strcmp(key,"M-<down>");
    bool backward=!strcmp(key,"p") || !strcmp(key,"<backtab>") || !strcmp(key,"<left>") || !strcmp(key,"M-<up>");
    bool down=!strcmp(key,"<down>"),up=!strcmp(key,"<up>");
    if(!forward && !backward && !down && !up)return false;
    if(i==SIZE_MAX || (backward && b->point==b->completion_list[i].end)){
        i=lower_bound(b,b->point);
        i=(backward || up)?(i+count-1)%count:i%count;
    }else if(forward)i=(i+1)%count;
    else if(backward)i=(i+count-1)%count;
    else if(down)i=i+cols<count?i+cols:i%cols;
    else i=i>=cols?i-cols:i+(count-1-i)/cols*cols;
    b->point=b->completion_list[i].start;b->goal_valid=false;
    return true;
}

static size_t text_rows(Editor *e) {
    PaneRect rects[CP_MAX_PANES];
    editor_window_rects(e,e->rows,e->cols,rects);
    int height=rects[e->pane_count-1].height;
    return height>1?(size_t)height-1:1;
}

void editor_completion_reveal(Pane *p,size_t row,size_t rows) {
    if(row<p->top || row>=p->top+rows)p->top=row>rows/2?row-rows/2:0;
}

void editor_completion_scroll(Editor *e,bool backward,bool wrap) {
    Buffer *b=e->completion.buffer;
    Pane *p=&e->panes[e->pane_count-1];
    size_t rows=text_rows(e),step=rows>2?rows-2:1,lines=text_lines(&b->text);
    size_t row=text_line_of(&b->text,b->point);
    /* A batch of keys may have no intermediate snapshots. Resolve motion
       before paging, just as a repaint between the keys would do. */
    editor_completion_reveal(p,row,rows);
    bool edge=backward?!p->top:p->top+rows>=lines;
    if(edge && !wrap){editor_message(e,backward?"Beginning of buffer":"End of buffer");return;}
    if(edge && backward){
        b->point=text_size(&b->text);
        editor_completion_reveal(p,lines-1,rows);
    }else if(edge){
        p->top=0;
        if(row>=rows)b->point=text_line_start(&b->text,rows/2?rows/2-1:0);
    }else{
        p->top=backward?(p->top>step?p->top-step:0):p->top+step;
        if(row<p->top)b->point=text_line_start(&b->text,p->top);
        else if(row>=p->top+rows)b->point=text_line_start(&b->text,p->top+rows-1);
    }
    b->goal_valid=false;p->point=b->point;
}

void editor_completion_snapshot(Editor *e,json_object *out) {
    Buffer *b=e->completion.buffer;
    size_t top=e->panes[e->pane_count-1].top,end=top+text_rows(e);
    size_t cols=b->completion_columns;
    size_t first=top>CP_COMPLETION_HEADER?(top-CP_COMPLETION_HEADER)*cols:0;
    size_t limit=end>CP_COMPLETION_HEADER?(end-CP_COMPLETION_HEADER)*cols:0;
    if(limit>b->completion_count)limit=b->completion_count;
    json_object *page=json_object_new_array();
    for(size_t i=first;i<limit;i++)
        json_object_array_add(page,json_object_get(json_object_array_get_idx(e->completions,i)));
    size_t i=editor_completion_at(b);
    json_object_object_add(out,"completions",page);
    json_set_int(out,"completion_columns",(int64_t)cols);
    json_set_int(out,"completion_start",(int64_t)first);
    json_set_int(out,"completion_total",(int64_t)b->completion_count);
    json_set_int(out,"completion_index",i>=first && i<limit?(int64_t)(i-first):-1);
    json_object_object_add(out,"completion_focus",json_object_new_boolean(e->completion.focused));
}

bool editor_buried_completion_key(Editor *e,const char *key) {
    Buffer *b=editor_buffer(e);
    if(editor_completion_move(b,key))return true;
    if(!strcmp(key,"z")){editor_drop_buffer(e,b);return true;}
    bool enter=!strcmp(key,"RET") || !strcmp(key,"M-RET");
    if(!enter && strcmp(key,"q"))return false;
    Buffer *prev=editor_by_id(e,e->panes[e->active_pane].previous_buffer);
    if(!prev || prev==b)prev=editor_other_buffer(e,b);
    if(prev)editor_switch(e,prev);
    if(enter)editor_message(e,"Minibuffer is not active for completion");
    return true;
}
