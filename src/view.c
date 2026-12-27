#define _XOPEN_SOURCE 700
#include "editor.h"
#include "transport.h"
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <stdint.h>

static uint64_t hash_bytes(uint64_t h,const void *data,size_t n) {
    const unsigned char *p=data;
    while(n--){h^=*p++;h*=UINT64_C(1099511628211);}return h;
}
uint64_t editor_state_id(const Editor *e,int rows,int cols) {
    /* Polling touches small metadata only, never the text or lexical caches.
       Include every value used by a snapshot, including settings changed by a
       Python command without a text edit. This token is opaque, not a version. */
    uint64_t h=UINT64_C(14695981039346656037);
#define HASH(v) h=hash_bytes(h,&(v),sizeof(v))
#define STRING(v) do { const char *str=(v); if(str)h=hash_bytes(h,str,strlen(str)+1);else{const char zero=0;h=hash_bytes(h,&zero,1);} } while(0)
    HASH(rows);HASH(cols);HASH(e->current);HASH(e->active_pane);HASH(e->pane_count);
    HASH(e->layout.root);
    for(int i=0;i<CP_MAX_WINDOW_NODES;i++){
        const WindowNode *n=&e->layout.nodes[i];
        HASH(n->pane);HASH(n->parent);HASH(n->first);HASH(n->next);HASH(n->weight);HASH(n->right);
    }
    HASH(e->kill_generation);HASH(e->show_line_numbers);HASH(e->show_highlight);HASH(e->safety_mode);
    HASH(e->colors);HASH(e->quit);HASH(e->detach);HASH(e->input_point);
    STRING(e->message);STRING(e->prompt);STRING(e->prompt_command);STRING(e->input);STRING(e->key_prefix);STRING(e->theme);
    if(*e->prompt_command)STRING(e->prompt_directory);
    HASH(e->completion_tab);HASH(e->completion_cx);HASH(e->completion_quote);HASH(e->history_index);
    if(e->completions){
        HASH(e->completion_generation);HASH(e->completion_index);
        HASH(e->completion_focus);HASH(e->completion_preview);
    }
    HASH(e->search_buffer);HASH(e->search_has_match);HASH(e->search_match_start);HASH(e->search_match_end);
    HASH(e->search_revision);HASH(e->search_failed);HASH(e->search_backward);HASH(e->search_wrapped);STRING(e->search_good);
    HASH(e->replace_at);HASH(e->replace_count);STRING(e->replace_from);STRING(e->replace_to);
    for(int i=0;i<e->pane_count;i++){
        const Pane *p=&e->panes[i];HASH(p->buffer);HASH(p->top);HASH(p->left);
        if(i!=e->active_pane)HASH(p->point);
    }
    for(size_t i=0;i<e->buffer_count;i++){
        const Buffer *b=e->buffers[i];HASH(b->id);HASH(b->revision);HASH(b->point);HASH(b->mark);
        HASH(b->state);HASH(b->saved_state);HASH(b->has_mark);HASH(b->mark_active);HASH(b->selection_origin);HASH(b->readonly);HASH(b->crlf);HASH(b->cr_only);
        HASH(b->tab_width);HASH(b->indent_width);HASH(b->indent_tabs_mode);HASH(b->auto_indent);HASH(b->syntax.kind);
        STRING(b->name);STRING(b->path);STRING(b->mode);STRING(b->syntax.name);STRING(b->syntax.keywords);STRING(b->syntax.builtins);
    }
#undef HASH
#undef STRING
    return h & INT64_MAX;
}
static void color_span(json_object *spans,size_t a,size_t z,int style) {
    if(a==z)return;size_t len=json_object_array_length(spans);
    if(len){json_object *last=json_object_array_get_idx(spans,len-1);if(json_object_get_int(json_object_array_get_idx(last,2))==style && (size_t)json_object_get_int64(json_object_array_get_idx(last,1))==a){json_object_array_put_idx(last,1,json_object_new_int64((int64_t)z));return;}}
    json_object *s=json_object_new_array_ext(3);json_object_array_add(s,json_object_new_int64((int64_t)a));json_object_array_add(s,json_object_new_int64((int64_t)z));json_object_array_add(s,json_object_new_int(style));json_object_array_add(spans,s);
}
typedef struct {
    Buffer *buffer;
    const char *query;
    size_t length, current_start, current_end, prefix[CP_PROMPT_MAX];
    bool current;
} SearchPaint;
static void prepare_search(Editor *e,SearchPaint *paint) {
    paint->buffer=NULL;paint->query=NULL;paint->length=0;paint->current=false;
    paint->current_start=paint->current_end=0;paint->prefix[0]=0;
    if(!strncmp(e->prompt_command,"isearch-",8)){
        paint->buffer=editor_by_id(e,e->search_buffer);
        if(!paint->buffer || paint->buffer->revision!=e->search_revision)return;
        paint->query=e->search_failed?e->search_good:e->input;
        paint->current=e->search_has_match;
        paint->current_start=e->search_match_start;paint->current_end=e->search_match_end;
    }else if(!strcmp(e->prompt_command,"query-step")){
        paint->buffer=editor_buffer(e);paint->query=e->replace_from;paint->current=true;
        paint->current_start=e->replace_at;paint->current_end=e->replace_at+strlen(e->replace_from);
    }
    if(!paint->query || !*paint->query)return;
    paint->length=strlen(paint->query);
    for(size_t i=1,j=0;i<paint->length;i++){
        while(j && paint->query[i]!=paint->query[j])j=paint->prefix[j-1];
        if(paint->query[i]==paint->query[j])j++;paint->prefix[i]=j;
    }
}
/* Only inspect the visible bytes plus one pattern-length margin on either
 * side. KMP handles overlaps and matches across piece, line and viewport
 * boundaries without rescanning the complete document on every repaint. */
static unsigned char *search_styles(const SearchPaint *paint,Buffer *b,size_t at,size_t n,size_t end,size_t eol_end,int *eol_face) {
    *eol_face=0;if(paint->buffer!=b || !paint->length)return NULL;
    size_t size=text_size(&b->text),margin=paint->length-1,start=at>margin?at-margin:0;
    size_t finish=at+n;if(finish==end && eol_end>finish)finish=eol_end;
    finish=margin>size-finish?size:finish+margin;
    char *raw=text_slice(&b->text,start,finish-start);
    unsigned char *faces=xmalloc(n);memset(faces,0,n);
    size_t painted=at;
    for(size_t i=0,j=0;i<finish-start;i++){
        while(j && raw[i]!=paint->query[j])j=paint->prefix[j-1];
        if(raw[i]==paint->query[j])j++;
        if(j==paint->length){
            size_t z=start+i+1,a=z-paint->length;
            if(z>at && a<at+n){
                size_t first=a>painted?a:painted,last=z<at+n?z:at+n;
                /* Overlapping matches have monotone endpoints. Paint only the
                   new suffix, so a repeated long pattern stays linear. */
                if(last>first)memset(faces+first-at,CP_FACE_SEARCH_OTHER,last-first);
                if(last>painted)painted=last;
            }
            if(a<eol_end && z>end)*eol_face=CP_FACE_SEARCH_OTHER;
            j=paint->prefix[j-1];
        }
    }
    if(paint->current){
        size_t a=paint->current_start,z=paint->current_end;
        if(z>at && a<at+n){size_t first=a>at?a:at,last=z<at+n?z:at+n;memset(faces+first-at,CP_FACE_SEARCH,last-first);}
        if(a<eol_end && z>end)*eol_face=CP_FACE_SEARCH;
    }
    free(raw);return faces;
}
static json_object *visible_line(Editor *e,Buffer *b,size_t row,size_t left,int cols,size_t point,const SearchPaint *search,
                                 size_t line_start,size_t eol_end) {
    enum { ZERO_WIDTH_BYTES=4096, EXTRA_CHUNK_BYTES=4096 };
    json_object *result=json_object_new_object(),*styles=json_object_new_array_ext(4);
    size_t end=eol_end;
    if(end>line_start && text_byte(&b->text,end-1)=='\n')end--;
    if(end>line_start && text_byte(&b->text,end-1)=='\r')end--;
    /* The usual unscrolled viewport already knows its byte position. Avoid
       seeking column zero again, which rescanned line boundaries and copied
       up to 4 KiB per visible row before rendering even began. Non-ASCII line
       starts retain the seek so leading zero-width characters are skipped. */
    bool seek=left || text_byte(&b->text,line_start)>=128;
    size_t column=0,at=seek?editor_at_column_ex(b,row,left,&column):line_start,view_at=at,rawlen=end-at;
    if(rawlen>(size_t)cols*8+8)rawlen=(size_t)cols*8+8;
    while(rawlen && !text_boundary(&b->text,at+rawlen))rawlen--;
    char *raw=text_slice(&b->text,at,rawlen),*display=xmalloc(rawlen+(size_t)cols+32);size_t out=0,i=0,zero_width_bytes=0;
    int eol_face=0;
    unsigned char *matches=search_styles(search,b,at,rawlen,end,eol_end,&eol_face);size_t match_end=0;int match_face=0;
    json_object *lex=NULL;size_t spanindex=0;
    /* Large-file and pathological-line guards bound interactive lexing work. */
    if(e->show_highlight && b->syntax.kind && text_size(&b->text)<=16u*1024u*1024u && end-line_start<=256u*1024u)
        lex=editor_visible_spans(b,row,end-line_start,at-line_start,(size_t)cols);
    size_t span_count=lex?json_object_array_length(lex):0;
    size_t sel_a=b->mark<point?b->mark:point,sel_z=b->mark>point?b->mark:point;
    bool visible_base=false;size_t right=left+(size_t)cols;
    for(;;) {
        if(i==rawlen) {
            if(at+rawlen==end)break;
            /* A cell can contain arbitrarily many combining characters. The
               ordinary byte budget is only a fast first read, not a clipping
               boundary. Continue in bounded chunks when zero-width text used
               it up, including marks attached to the rightmost visible cell. */
            at+=rawlen;rawlen=end-at;if(rawlen>EXTRA_CHUNK_BYTES)rawlen=EXTRA_CHUNK_BYTES;
            while(rawlen && !text_boundary(&b->text,at+rawlen))rawlen--;
            raw=xrealloc(raw,rawlen+1);text_copy(&b->text,at,rawlen,raw);raw[rawlen]=0;i=0;
            display=xrealloc(display,(size_t)cols*4+ZERO_WIDTH_BYTES+32);
            if(matches){free(matches);matches=search_styles(search,b,at,rawlen,end,eol_end,&eol_face);match_end=0;}
        }
        int style=0;size_t rel=at+i-line_start,style_end=rawlen;
        if(lex) {
            while(spanindex<span_count && (size_t)json_object_get_int64(json_object_array_get_idx(json_object_array_get_idx(lex,spanindex),1))<=rel)spanindex++;
            if(spanindex<span_count){
                json_object *s=json_object_array_get_idx(lex,spanindex);
                size_t a=(size_t)json_object_get_int64(json_object_array_get_idx(s,0));
                size_t z=(size_t)json_object_get_int64(json_object_array_get_idx(s,1));
                if(a<=rel){style=json_object_get_int(json_object_array_get_idx(s,2));style_end=i+z-rel;}
                else style_end=i+a-rel;
            }
        }
        if(b->mark_active){
            if(at+i>=sel_a && at+i<sel_z){
                style+=b->selection_origin==CP_SELECTION_MOUSE?CP_FACE_MOUSE_SELECTED:CP_FACE_SELECTED;
                if(sel_z-at<style_end)style_end=sel_z-at;
            }else if(at+i<sel_a && sel_a-at<style_end)style_end=sel_a-at;
        }
        if(matches){
            if(i>=match_end){match_face=matches[i];match_end=i+1;while(match_end<rawlen && matches[match_end]==match_face)match_end++;}
            if(match_end<style_end)style_end=match_end;
            if(match_face)style=match_face;
        }
        /* Most code and padding is printable ASCII. Copy a whole same-face run
           instead of decoding, measuring and updating JSON for every cell. */
        if(column>=left && (unsigned char)raw[i]>=32 && (unsigned char)raw[i]<127){
            if(column>=right)break;
            size_t stop=rawlen;if(style_end<stop)stop=style_end;
            if(right-column<stop-i)stop=i+right-column;
            size_t next=i;while(next<stop && (unsigned char)raw[next]>=32 && (unsigned char)raw[next]<127)next++;
            size_t run=next-i;memcpy(display+out,raw+i,run);color_span(styles,out,out+run,style);
            out+=run;column+=run;i=next;visible_base=true;continue;
        }
        size_t k;uint32_t ch=utf8_decode(raw+i,rawlen-i,&k);int width=wcwidth((wchar_t)ch);bool printable=width>=0;if(width<0)width=ch<32||ch==127?2:1;
        if(ch=='\t')width=b->tab_width-(int)(column%(size_t)b->tab_width);
        if(width>0 && column>=right)break;
        size_t old=out;
        /* Rendering a pathological grapheme must not create an unbounded JSON
           row. Only surplus zero-width display bytes are omitted; keep reading
           them so later visible text and cursor columns remain correct. The
           document and copied/saved text retain every original byte. */
        if(width==0){if(visible_base && k<=ZERO_WIDTH_BYTES-zero_width_bytes){memcpy(display+out,raw+i,k);out+=k;zero_width_bytes+=k;}}
        else if(ch=='\t') {for(int w=0;w<width;w++)if(column+(size_t)w>=left && column+(size_t)w<right)display[out++]=' ';visible_base=false;}
        else if(column>=left && column+(size_t)width<=right) {
            if(ch<32 || ch==127){display[out++]='^';display[out++]=ch==127?'?':(char)(ch+64);}
            else if(!printable)display[out++]='?';
            else{memcpy(display+out,raw+i,k);out+=k;}
            visible_base=true;
        } else {size_t a=column>left?column:left,z=column+(size_t)width<right?column+(size_t)width:right;while(a++<z)display[out++]=' ';visible_base=false;}
        color_span(styles,old,out,style);column+=(size_t)width;i+=k;
    }
    display[out]=0;json_set_string(result,"text",display);json_set_int(result,"line",(int64_t)row);json_set_int(result,"offset",(int64_t)view_at);json_object_object_add(result,"spans",styles);
    /* Mouse highlighting covers document glyphs only. A selected newline still
       belongs to the copied text, but never paints the row's UI padding. */
    json_object_object_add(result,"eol_selected",json_object_new_boolean(b->mark_active && b->selection_origin!=CP_SELECTION_MOUSE && sel_a<=end && sel_z>end));
    if(eol_face && at+i==end && column>=left && column<right)json_set_int(result,"eol_face",eol_face);
    free(matches);free(raw);free(display);if(lex)json_object_put(lex);return result;
}
json_object *editor_snapshot(Editor *e,int rows,int cols) {
    if(rows<1)rows=1;if(rows>200)rows=200;if(cols<1)cols=1;if(cols>500)cols=500;e->rows=rows;e->cols=cols;
    json_object *out=json_object_new_object(),*panes=json_object_new_array(),*colors=json_object_new_array();
    json_set_int(out,"protocol",1);json_set_int(out,"kill_generation",(int64_t)e->kill_generation);json_set_int(out,"rows",rows);json_set_int(out,"cols",cols);json_set_string(out,"message",e->message);
    json_set_string(out,"prompt",e->prompt);json_set_string(out,"input",e->input);json_set_int(out,"input_point",(int64_t)e->input_point);
    if(e->completions) {
        /* Send one page, even for directories with many thousands of names. */
        size_t columns=editor_completion_columns(e);
        size_t total=json_object_array_length(e->completions),limit=editor_completion_rows(rows)*columns;
        json_set_int(out,"completion_columns",(int64_t)columns);
        json_object_object_add(out,"completion_focus",json_object_new_boolean(e->completion_focus));
        size_t first=e->completion_index/limit*limit;
        json_object *page=json_object_new_array();
        for(size_t i=first;i<total && i<first+limit;i++)
            json_object_array_add(page,json_object_get(json_object_array_get_idx(e->completions,i)));
        json_object_object_add(out,"completions",page);
        json_set_int(out,"completion_start",(int64_t)first);
        json_set_int(out,"completion_total",(int64_t)total);
        json_set_int(out,"completion_index",(e->completion_focus || e->completion_preview)?(int64_t)(e->completion_index-first):-1);
    }
    bool isearch=!strncmp(e->prompt_command,"isearch-",8),replacing=!strcmp(e->prompt_command,"query-step");
    json_set_int(out,"prompt_face",isearch && e->search_failed?CP_FACE_ERROR:CP_FACE_PROMPT);
    json_set_int(out,"input_face",isearch && e->search_failed?CP_FACE_ERROR:CP_FACE_DEFAULT);
    json_set_string(out,"prefix",e->key_prefix);json_object_object_add(out,"quit",json_object_new_boolean(e->quit));json_object_object_add(out,"detach",json_object_new_boolean(e->detach));
    json_set_string(out,"theme",e->theme);
    json_set_string(out,"execution_mode",e->safety_mode?"safety":"fast");
    for(int i=0;i<CP_COLOR_COUNT;i++)json_object_array_add(colors,json_object_new_int64((int64_t)e->colors[i]));json_object_object_add(out,"colors",colors);
    Buffer *current=editor_buffer(e);e->panes[e->active_pane].point=current->point;
    SearchPaint search;prepare_search(e,&search);
    json_object *search_state=json_object_new_object();
    json_object_object_add(search_state,"active",json_object_new_boolean(isearch || replacing));
    if(isearch || replacing){
    json_object_object_add(search_state,"failed",json_object_new_boolean(isearch && e->search_failed));
    json_object_object_add(search_state,"wrapped",json_object_new_boolean(isearch && e->search_wrapped));
    json_object_object_add(search_state,"backward",json_object_new_boolean(isearch && e->search_backward));
    json_object_object_add(search_state,"replace",json_object_new_boolean(replacing));
    json_set_string(search_state,"query",isearch?e->input:replacing?e->replace_from:"");
    json_set_int(search_state,"match_start",search.current?(int64_t)search.current_start:-1);
    json_set_int(search_state,"match_end",search.current?(int64_t)search.current_end:-1);
    }
    json_object_object_add(out,"search",search_state);
    PaneRect rects[CP_MAX_PANES];editor_window_rects(e,rows,cols,rects);
    for(int index=0;index<e->pane_count;index++) {
        if(!rects[index].visible)continue;
        Pane *p=&e->panes[index];Buffer *b=editor_by_id(e,p->buffer);if(!b)continue;
        size_t point=index==e->active_pane?b->point:p->point;if(point>text_size(&b->text))point=text_size(&b->text);
        int x=rects[index].x,y=rects[index].y,width=rects[index].width,height=rects[index].height;
        bool modeline_visible=height>1;
        int gutter=e->show_line_numbers?8:0;if(gutter>width/2)gutter=0;
        int separator_width=x+width<cols?1:0;
        int textcols=width-gutter-separator_width,textrows=height-(modeline_visible?1:0);
        size_t row=text_line_of(&b->text,point),column=editor_column(b,point);
        /* Each pane owns a relocated point. An edit in another pane can move
           that point before its old top/left, including beyond a now-shorter
           document. Keep inactive panes usable after those edits as well. */
        if(textrows>0){if(row<p->top)p->top=row;if(row-p->top>=(size_t)textrows)p->top=row-(size_t)textrows+1;}
        if(textcols>0){if(column<p->left)p->left=column;if(column-p->left>=(size_t)textcols)p->left=column-(size_t)textcols+1;}
        json_object *pane=json_object_new_object(),*lines=json_object_new_array_ext(textrows);
        json_set_int(pane,"index",index);json_set_int(pane,"id",b->id);json_set_int(pane,"x",x);json_set_int(pane,"y",y);json_set_int(pane,"width",width);json_set_int(pane,"height",height);json_set_int(pane,"gutter",gutter);
        json_set_int(pane,"top",(int64_t)p->top);json_set_int(pane,"left",(int64_t)p->left);json_set_int(pane,"point",(int64_t)point);json_set_int(pane,"mark",(int64_t)b->mark);
        json_set_int(pane,"size",(int64_t)text_size(&b->text));json_set_int(pane,"characters",(int64_t)text_chars(&b->text));json_set_int(pane,"line_count",(int64_t)text_lines(&b->text));json_set_int(pane,"revision",(int64_t)b->revision);
        json_set_int(pane,"cursor_row",textrows>0?(int64_t)row-(int64_t)p->top:0);json_set_int(pane,"cursor_col",(int64_t)column-(int64_t)p->left+gutter);
        json_object_object_add(pane,"modeline_visible",json_object_new_boolean(modeline_visible));
        json_set_int(pane,"separator_width",separator_width);
        json_set_int(pane,"tab_width",b->tab_width);json_set_int(pane,"indent_width",b->indent_width);
        json_object_object_add(pane,"indent_tabs_mode",json_object_new_boolean(b->indent_tabs_mode));
        json_set_string(pane,"name",b->name);json_set_string(pane,"path",b->path?b->path:"");json_set_string(pane,"mode",b->mode);
        json_object_object_add(pane,"active",json_object_new_boolean(index==e->active_pane));json_object_object_add(pane,"modified",json_object_new_boolean(b->state!=b->saved_state));
        json_object_object_add(pane,"mark_active",json_object_new_boolean(b->mark_active));json_object_object_add(pane,"readonly",json_object_new_boolean(b->readonly));
        json_set_string(pane,"selection_origin",b->selection_origin==CP_SELECTION_MOUSE?"mouse":"keyboard");
        json_object_object_add(pane,"auto_indent",json_object_new_boolean(b->auto_indent));
        /* Resolve the first row once. One bounded sequential read supplies
         * ordinary line boundaries; jump through the index for long lines.
         * A CR at the right edge of the read may be half a CRLF. */
        size_t line_start=text_line_start(&b->text,p->top),block_start=line_start;
        size_t count=text_size(&b->text)-block_start;
        char block[8193];
        if(count>=sizeof block)count=sizeof block-1;
        text_copy(&b->text,block_start,count,block);block[count]=0;
        for(int r=0;r<textrows;r++) {
            size_t physical=p->top+(size_t)r;
            if(physical>=text_lines(&b->text)){json_object *empty=json_object_new_object();json_set_string(empty,"text","");json_set_int(empty,"line",-1);json_object_object_add(empty,"spans",json_object_new_array());json_object_array_add(lines,empty);}
            else {
                size_t offset=line_start-block_start,next;
                if(offset<count)offset+=strcspn(block+offset,"\r\n");
                if(offset<count && (block[offset]!='\r' || offset+1<count)) {
                    next=block_start+offset+1+(size_t)(block[offset]=='\r' && block[offset+1]=='\n');
                } else next=text_line_start(&b->text,physical+1);
                json_object_array_add(lines,visible_line(e,b,physical,p->left,textcols,point,&search,line_start,next));
                line_start=next;
            }
        }
        size_t name_len=strlen(b->name);if(name_len>120)name_len=120;name_len=utf8_complete_prefix(b->name,name_len);
        char mode[512];snprintf(mode,sizeof mode,"%s %s [%s] %.*s  %zu:%zu  %s  %s",b->readonly?"%%-":b->state!=b->saved_state?"**":"--",index==e->active_pane?">":" ",e->safety_mode?"SAFETY":"FAST",(int)name_len,b->name,row+1,column,b->mode,b->crlf?"CRLF":b->cr_only?"CR":"LF");json_set_string(pane,"modeline",mode);
        json_object_object_add(pane,"lines",lines);json_object_array_add(panes,pane);
    }
    json_object_object_add(out,"panes",panes);json_set_int(out,"state_id",(int64_t)editor_state_id(e,rows,cols));return out;
}
