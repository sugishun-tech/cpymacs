#define _POSIX_C_SOURCE 200809L
#define _XOPEN_SOURCE 700
#include "transport.h"
#include "theme.h"
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/Xatom.h>
#include <X11/keysym.h>
#include <poll.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <locale.h>
#include <wchar.h>
#include <stdint.h>
#include <errno.h>
#include <time.h>
#include <limits.h>

/* This executable links only Xlib and the protocol client. No editor core and no
 * Python interpreter are present in the GUI process. */
#define CLIPBOARD_LIMIT (8u * 1024u * 1024u)
#define CPYMACS_GUI_KEY_BATCH 1

typedef struct {
    Display *display; int screen; Window window; GC gc; Pixmap back;
    XFontSet fonts,comment_fonts; XFontStruct *fallback; XIM im; XIC ic;
    int width,height,cell_width,line_height,ascent,font_size;
    unsigned long pixels[CP_COLOR_COUNT],rgb[CP_COLOR_COUNT];
    bool color_ready[CP_COLOR_COUNT],color_allocated[CP_COLOR_COUNT];
    Connection connection; json_object *state,*key_batch;
    bool batching_keys;
    Atom wm_delete,wm_protocols,utf8,clipboard,targets,selection_property,incr,plain,plain_utf8;
    Atom xdnd_aware,xdnd_enter,xdnd_position,xdnd_status,xdnd_leave,xdnd_drop;
    Atom xdnd_finished,xdnd_selection,xdnd_types,xdnd_copy,uri_list;
    char *clipboard_text,*primary_text,*incoming; size_t incoming_len,incoming_cap;
    bool receiving,done,dragging,drag_selection,drag_moved,shared,dirty,layout_changed;
    int drag_x,drag_y,drag_pane,last_mouse_x,last_mouse_y;
    int64_t drag_start,drag_end,drag_revision;
    Atom pending_selection,pending_target,incoming_type;
    Window send_window; Atom send_property,send_type;
    char *sending; size_t send_length,send_offset;
    Window drop_source; Atom drop_type;
    int drop_version,drop_x,drop_y,drop_pane; int64_t drop_line,drop_column,pending_state_id; bool drop_accept,drop_pending,anchored;
    bool menu_open; int menu_x,menu_y,menu_width,menu_hover;
    int64_t transfer_deadline,send_deadline;
    char font_name[128],window_title[512],notice[256];
} Gui;
typedef struct { int pane; int64_t line,column; } Location;
static bool locate(Gui *g,int x,int y,Location *at);
static void mouse_point(Gui *g,int x,int y,bool extend);
static void draw(Gui *g);
static void finish_drop(Gui *g,bool accepted);
static void copy_selection(Gui *g,bool cut);
static void flush_key_batch(Gui *g);
static int64_t milliseconds(void) {
    struct timespec now;clock_gettime(CLOCK_MONOTONIC,&now);
    return (int64_t)now.tv_sec*1000+now.tv_nsec/1000000;
}
static int text_columns(const char *s,size_t n) {
    int columns=0;mbstate_t state={0};
    for(size_t i=0;i<n;){
        if((unsigned char)s[i]>=32 && (unsigned char)s[i]<127){columns++;i++;continue;}
        wchar_t wc;size_t k=mbrtowc(&wc,s+i,n-i,&state);if(k==(size_t)-1||k==(size_t)-2||!k){memset(&state,0,sizeof state);k=1;wc=L'?';}int w=wcwidth(wc);columns+=w<0?1:w;i+=k;
    }return columns;
}
static char *safe_label(const char *s) {
    size_t n=strlen(s);char *out=malloc(n+1);if(!out)return NULL;for(size_t i=0;i<n;i++)out[i]=(unsigned char)s[i]<32 || s[i]==127?' ':s[i];out[n]=0;return out;
}
/* Minibuffer control characters are data (for example a newline in a search),
 * so show caret notation and keep the byte cursor aligned with that display. */
static char *input_label(const char *s,size_t point,size_t *visible_point) {
    size_t n=strlen(s),used=0;if(point>n)point=n;
    char *out=malloc(2*n+1);if(!out)return NULL;
    for(size_t i=0;i<n;i++){
        if(i==point)*visible_point=used;
        unsigned char ch=(unsigned char)s[i];
        if(ch<32 || ch==127){out[used++]='^';out[used++]=ch==127?'?':(char)(ch+64);}
        else out[used++]=(char)ch;
    }
    if(point==n)*visible_point=used;out[used]=0;return out;
}
static bool face_colors(int style,int *foreground,int *background) {
    int face=style&~CP_FACE_SELECTION_MASK;
    if(style<0 || face>=CP_COLOR_COUNT)return false;
    bool mouse=(style&CP_FACE_MOUSE_SELECTED)!=0 || face==CP_FACE_MOUSE_REGION;
    bool selected=mouse || (style&CP_FACE_SELECTED)!=0 || face==CP_FACE_REGION;
    *foreground=face;*background=-1;
    if(selected){
        *background=mouse?CP_FACE_MOUSE_REGION:CP_FACE_REGION;
        if(face==CP_FACE_REGION || face==CP_FACE_MOUSE_REGION)*foreground=CP_FACE_DEFAULT;
    }else if(face==CP_FACE_SEARCH || face==CP_FACE_SEARCH_OTHER){
        *background=face;*foreground=face==CP_FACE_SEARCH?CP_FACE_BACKGROUND:CP_FACE_DEFAULT;
    }
    return true;
}
static void put_text(Gui *g,int x,int y,const char *s,size_t n,int color) {
    XSetForeground(g->display,g->gc,g->pixels[color]);
    if(g->fonts)Xutf8DrawString(g->display,g->back,color==2&&g->comment_fonts?g->comment_fonts:g->fonts,g->gc,x,y+g->ascent,s,(int)n);
    else {
        char *ascii=malloc(n+1);if(!ascii)return;size_t j=0;for(size_t i=0;i<n;i++)if((unsigned char)s[i]<128)ascii[j++]=s[i];else if(((unsigned char)s[i]&0xc0)!=0x80)ascii[j++]='?';
        XDrawString(g->display,g->back,g->gc,x,y+g->ascent,ascii,(int)j);free(ascii);
    }
}
static void rectangle(Gui *g,int x,int y,int width,int height,int color) {
    if(width<=0||height<=0)return;XSetForeground(g->display,g->gc,g->pixels[color]);XFillRectangle(g->display,g->back,g->gc,x,y,(unsigned)width,(unsigned)height);
}
static void load_font(Gui *g,const char *name,int size) {
    if(g->fonts){XFreeFontSet(g->display,g->fonts);g->fonts=NULL;}if(g->comment_fonts){XFreeFontSet(g->display,g->comment_fonts);g->comment_fonts=NULL;}if(g->fallback){XFreeFont(g->display,g->fallback);g->fallback=NULL;}
    char pattern[512];int pixels=size<14?13:size<17?15:size<20?18:20;
    if(!strcmp(name,"fixed"))snprintf(pattern,sizeof pattern,"-misc-fixed-medium-r-normal--%d-*-*-*-*-*-*-*,fixed",pixels);else snprintf(pattern,sizeof pattern,"%.250s,fixed",name);
    char **missing=NULL,*default_string=NULL;int missing_count=0;
    g->fonts=XCreateFontSet(g->display,pattern,&missing,&missing_count,&default_string);if(missing)XFreeStringList(missing);
    if(g->fonts){XFontSetExtents *ext=XExtentsOfFontSet(g->fonts);g->cell_width=Xutf8TextEscapement(g->fonts,"M",1);g->line_height=ext->max_logical_extent.height+4;g->ascent=-ext->max_logical_extent.y+2;}
    else{g->fallback=XLoadQueryFont(g->display,"fixed");if(!g->fallback){fputs("cpymacs-gui: no usable X11 font\n",stderr);g->done=true;return;}XSetFont(g->display,g->gc,g->fallback->fid);g->cell_width=g->fallback->max_bounds.width;g->line_height=g->fallback->ascent+g->fallback->descent+4;g->ascent=g->fallback->ascent+2;}
    if(g->fonts && !strcmp(name,"fixed")){
        snprintf(pattern,sizeof pattern,"-misc-fixed-medium-o-normal--%d-*-*-*-*-*-*-*,-misc-fixed-medium-i-normal--%d-*-*-*-*-*-*-*,fixed",pixels,pixels);
        missing=NULL;g->comment_fonts=XCreateFontSet(g->display,pattern,&missing,&missing_count,&default_string);if(missing)XFreeStringList(missing);
        if(g->comment_fonts && Xutf8TextEscapement(g->comment_fonts,"M",1)!=g->cell_width){XFreeFontSet(g->display,g->comment_fonts);g->comment_fonts=NULL;}
    }
    if(g->cell_width<1)g->cell_width=8;if(g->line_height<1)g->line_height=18;g->font_size=size;snprintf(g->font_name,sizeof g->font_name,"%s",name);
    XSizeHints hints={0};hints.flags=PMinSize|PResizeInc;hints.min_width=12*g->cell_width;hints.min_height=4*g->line_height;
    hints.width_inc=g->cell_width;hints.height_inc=g->line_height;XSetWMNormalHints(g->display,g->window,&hints);
}
static void allocate_colors(Gui *g,json_object *state) {
    static const unsigned long defaults[CP_COLOR_COUNT]=CP_CYBERPUNK_COLORS;
    json_object *colors=json_field(state,"colors");Colormap map=DefaultColormap(g->display,g->screen);
    for(int i=0;i<CP_COLOR_COUNT;i++){
        json_object *value=json_object_array_get_idx(colors,(size_t)i);
        unsigned long rgb=value?(unsigned long)json_object_get_int64(value):defaults[i];
        if(g->color_ready[i]&&g->rgb[i]==rgb)continue;
        if(g->color_allocated[i])XFreeColors(g->display,map,&g->pixels[i],1,0);
        g->rgb[i]=rgb;g->color_ready[i]=true;XColor c={0};
        c.red=(unsigned short)(((rgb>>16)&255)*257);c.green=(unsigned short)(((rgb>>8)&255)*257);c.blue=(unsigned short)((rgb&255)*257);c.flags=DoRed|DoGreen|DoBlue;
        g->color_allocated[i]=XAllocColor(g->display,map,&c)!=0;
        g->pixels[i]=g->color_allocated[i]?c.pixel:i==1?BlackPixel(g->display,g->screen):WhitePixel(g->display,g->screen);
    }
}
static const char *glyph_at(const char *s,int column,size_t *length,int *width) {
    size_t n=strlen(s);int position=0;
    for(size_t i=0;i<n;){mbstate_t state={0};wchar_t wc;size_t k=mbrtowc(&wc,s+i,n-i,&state);if(k==(size_t)-1||k==(size_t)-2||!k)k=1,wc=L'?';int w=wcwidth(wc);if(w<0)w=1;
        if(w && position<=column && position+w>column){size_t end=i+k;
            while(end<n){memset(&state,0,sizeof state);size_t extra=mbrtowc(&wc,s+end,n-end,&state);if(!extra||extra==(size_t)-1||extra==(size_t)-2||wcwidth(wc)!=0)break;end+=extra;}
            *length=end-i;*width=w;return s+i;
        }position+=w;i+=k;
    }*length=1;*width=1;return " ";
}
/* Clip a printable UTF-8 label by display cells. Wide glyph fragments become
 * blanks; combining marks are retained only with a visible base glyph. */
static char *text_viewport(const char *s,size_t left,size_t columns) {
    size_t n=strlen(s),used=0,position=0,right=left+columns;
    char *out=malloc(n+columns+1);if(!out)return NULL;bool visible_base=false;
    for(size_t i=0;i<n;){mbstate_t state={0};wchar_t wc;
        size_t k=mbrtowc(&wc,s+i,n-i,&state);if(!k||k==(size_t)-1||k==(size_t)-2){k=1;wc=L'?';}
        int width=wcwidth(wc);if(width<0)width=1;
        if(width && position>=right)break;
        if(!width){if(visible_base){memcpy(out+used,s+i,k);used+=k;}}
        else if(position>=left && position+(size_t)width<=right){memcpy(out+used,s+i,k);used+=k;visible_base=true;}
        else{size_t start=position>left?position:left,end=position+(size_t)width<right?position+(size_t)width:right;
            while(start<end){out[used++]=' ';start++;}visible_base=false;}
        position+=(size_t)width;i+=k;
    }
    out[used]=0;return out;
}
static void draw(Gui *g) {
    if(!g->state || !g->back || !g->dirty)return;g->dirty=false;allocate_colors(g,g->state);rectangle(g,0,0,g->width,g->height,1);
    json_object *panes=json_field(g->state,"panes");int cursor_x=0,cursor_y=0,cursor_width=1;const char *cursor_glyph=" ";size_t cursor_length=1;int rows=(int)json_int(g->state,"rows",24),cols=(int)json_int(g->state,"cols",80);
    const char *prompt=json_string(g->state,"prompt","");
    const char *hint=*prompt?(*g->notice?g->notice:json_string(g->state,"message","")):"";
    for(size_t i=0;i<json_object_array_length(panes);i++) {
        json_object *pane=json_object_array_get_idx(panes,i);int px=(int)json_int(pane,"x",0)*g->cell_width,py=(int)json_int(pane,"y",0)*g->line_height;
        int width=(int)json_int(pane,"width",cols)*g->cell_width,height=(int)json_int(pane,"height",rows-1),gutter=(int)json_int(pane,"gutter",0);
        XRectangle clip={(short)px,(short)py,(unsigned short)width,(unsigned short)(height*g->line_height)};XSetClipRectangles(g->display,g->gc,0,0,&clip,1,Unsorted);
        json_object *lines=json_field(pane,"lines");
        for(size_t r=0;r<json_object_array_length(lines);r++) {
            json_object *line=json_object_array_get_idx(lines,r);int y=py+(int)r*g->line_height,x=px+gutter*g->cell_width;
            if(gutter && json_int(line,"line",-1)>=0){char number[32];snprintf(number,sizeof number,"%6lld",(long long)json_int(line,"line",0)+1);put_text(g,px,y,number,strlen(number),19);}
            const char *text=json_string(line,"text","");size_t n=strlen(text);json_object *spans=json_field(line,"spans");
            if(spans && json_object_array_length(spans))for(size_t j=0;j<json_object_array_length(spans);j++) {
                json_object *s=json_object_array_get_idx(spans,j);size_t a=(size_t)json_object_get_int64(json_object_array_get_idx(s,0)),z=(size_t)json_object_get_int64(json_object_array_get_idx(s,1));int style=json_object_get_int(json_object_array_get_idx(s,2)),face,background;
                if(z>n||a>z||!face_colors(style,&face,&background))continue;
                int pixels=text_columns(text+a,z-a)*g->cell_width;if(background>=0)rectangle(g,x,y,pixels,g->line_height,background);put_text(g,x,y,text+a,z-a,face);x+=pixels;
            }else put_text(g,x,y,text,n,0);
            if(jbool(line,"eol_selected",false)){
                int tail=px+(gutter+text_columns(text,n))*g->cell_width;
                rectangle(g,tail,y,px+width-tail,g->line_height,8);
            }
            int eol_face=(int)json_int(line,"eol_face",0);
            if(eol_face==CP_FACE_SEARCH || eol_face==CP_FACE_SEARCH_OTHER){
                int tail=px+(gutter+text_columns(text,n))*g->cell_width;
                rectangle(g,tail,y,g->cell_width,g->line_height,eol_face);
            }
        }
        bool active=jbool(pane,"active",false);int my=py+(height-1)*g->line_height;
        rectangle(g,px,my,width,g->line_height,active?9:15);
        if(active){XSetForeground(g->display,g->gc,g->pixels[17]);XDrawRectangle(g->display,g->back,g->gc,px,my,(unsigned)(width-1),(unsigned)(g->line_height-1));}
        char *label=safe_label(active && *hint?hint:json_string(pane,"modeline",""));if(label){put_text(g,px,my,label,strlen(label),active?17:16);free(label);}
        if(active){int cr=(int)json_int(pane,"cursor_row",0),cc=(int)json_int(pane,"cursor_col",0);
            cursor_x=px+cc*g->cell_width;cursor_y=py+cr*g->line_height;
            if(cr>=0&&(size_t)cr<json_object_array_length(lines))cursor_glyph=glyph_at(json_string(json_object_array_get_idx(lines,(size_t)cr),"text",""),cc-gutter,&cursor_length,&cursor_width);
        }
    }
    XSetClipMask(g->display,g->gc,None);int echo_y=(rows-1)*g->line_height;
    char *prompt_cursor=NULL;
    if(*prompt){
        size_t at=0;char *label=safe_label(prompt),*input=input_label(json_string(g->state,"input",""),(size_t)json_int(g->state,"input_point",0),&at);
        if(label&&input){
            size_t label_columns=(size_t)text_columns(label,strlen(label)),input_columns=(size_t)text_columns(input,at);
            const char *glyph=glyph_at(input,(int)input_columns,&cursor_length,&cursor_width);
            prompt_cursor=malloc(cursor_length+1);if(prompt_cursor){memcpy(prompt_cursor,glyph,cursor_length);prompt_cursor[cursor_length]=0;cursor_glyph=prompt_cursor;}
            else{cursor_glyph=" ";cursor_length=1;cursor_width=1;}
            size_t available=(size_t)(g->width/g->cell_width);if(!available)available=1;
            size_t caret=label_columns+input_columns,visible_cursor=(size_t)cursor_width<available?(size_t)cursor_width:available;
            size_t left=caret+visible_cursor>available?caret+visible_cursor-available:0;
            char *label_slice=text_viewport(label,left,available);
            size_t input_x=label_columns>left?label_columns-left:0;
            char *input_slice=input_x<available?text_viewport(input,left>label_columns?left-label_columns:0,available-input_x):NULL;
            XRectangle clip={0,(short)echo_y,(unsigned short)g->width,(unsigned short)g->line_height};XSetClipRectangles(g->display,g->gc,0,0,&clip,1,Unsorted);
            int prompt_face=(int)json_int(g->state,"prompt_face",CP_FACE_PROMPT),input_face=(int)json_int(g->state,"input_face",CP_FACE_DEFAULT);
            if(prompt_face<0 || prompt_face>=CP_COLOR_COUNT)prompt_face=CP_FACE_PROMPT;
            if(input_face<0 || input_face>=CP_COLOR_COUNT)input_face=CP_FACE_DEFAULT;
            if(label_slice)put_text(g,0,echo_y,label_slice,strlen(label_slice),prompt_face);
            if(input_slice)put_text(g,(int)input_x*g->cell_width,echo_y,input_slice,strlen(input_slice),input_face);
            XSetClipMask(g->display,g->gc,None);
            cursor_x=(int)(caret-left)*g->cell_width;cursor_y=echo_y;cursor_width=(int)visible_cursor;
            free(label_slice);free(input_slice);
        }
        free(label);free(input);
    }
    else{char *s=safe_label(*g->notice?g->notice:json_string(g->state,"message",""));if(s){put_text(g,0,echo_y,s,strlen(s),*g->notice?CP_FACE_ERROR:CP_FACE_DEFAULT);free(s);}}
    if(cursor_x<0)cursor_x=0;if(cursor_y<0)cursor_y=0;
    if(cursor_x<g->width && cursor_y<g->height){
        XRectangle clip={(short)cursor_x,(short)cursor_y,(unsigned short)(cursor_width*g->cell_width),(unsigned short)g->line_height};
        XSetClipRectangles(g->display,g->gc,0,0,&clip,1,Unsorted);
        rectangle(g,cursor_x,cursor_y,cursor_width*g->cell_width,g->line_height,10);put_text(g,cursor_x,cursor_y,cursor_glyph,cursor_length,1);XSetClipMask(g->display,g->gc,None);
    }
    free(prompt_cursor);
    if((g->dragging&&g->drag_selection&&g->drag_moved)||g->drop_accept){
        int dx=g->drop_accept?g->drop_x/g->cell_width:g->last_mouse_x,dy=g->drop_accept?g->drop_y/g->line_height:g->last_mouse_y;
        rectangle(g,dx*g->cell_width,dy*g->line_height,2,g->line_height,10);
    }
    if(g->menu_open) {
        static const char *labels[]={"Copy  Ctrl+Ins","Cut   Shift+Del","Paste Shift+Ins"};
        int row_height=g->line_height+6;
        rectangle(g,g->menu_x,g->menu_y,g->menu_width,row_height*3,9);
        for(int row=0;row<3;row++) {
            if(row==g->menu_hover)rectangle(g,g->menu_x,g->menu_y+row*row_height,g->menu_width,row_height,8);
            put_text(g,g->menu_x+g->cell_width,g->menu_y+row*row_height+3,labels[row],strlen(labels[row]),0);
        }
        XSetForeground(g->display,g->gc,g->pixels[2]);
        XDrawRectangle(g->display,g->back,g->gc,g->menu_x,g->menu_y,(unsigned)(g->menu_width-1),(unsigned)(row_height*3-1));
    }
    XCopyArea(g->display,g->back,g->window,g->gc,0,0,(unsigned)g->width,(unsigned)g->height,0,0);XFlush(g->display);
}
static json_object *send_request(Gui *g,json_object *request) {
    if(g->key_batch){flush_key_batch(g);if(g->done){json_object_put(request);return NULL;}}
    json_set_int(request,"rows",g->height/g->line_height);json_set_int(request,"cols",g->width/g->cell_width);
    const char *op=json_string(request,"op","");bool quiet=!strcmp(op,"poll")||!strcmp(op,"hit_test")||!strcmp(op,"selection");
    const char *serialized=json_object_to_json_string_ext(request,JSON_C_TO_STRING_PLAIN);
    if(strlen(serialized)>=CP_MAX_FRAME){
        json_object_put(request);snprintf(g->notice,sizeof g->notice,"Clipboard/request exceeds the protocol transfer limit; nothing was pasted");g->dirty=true;
        json_object *failure=json_object_new_object();json_object_object_add(failure,"ok",json_object_new_boolean(false));json_set_string(failure,"error",g->notice);return failure;
    }
    json_object *response=connection_request(&g->connection,request);json_object_put(request);
    if(response&&!jbool(response,"ok",false)){snprintf(g->notice,sizeof g->notice,"%s",json_string(response,"error","Request failed"));g->dirty=true;}
    else if(!quiet && *g->notice){*g->notice=0;g->dirty=true;}
    if(!response){g->done=true;fputs("cpymacs-gui: backend disconnected\n",stderr);return NULL;}
    json_object *state=json_field(response,"state");
    if(state){
        bool changed=!g->state || !json_object_equal(g->state,state);
        if(g->state)json_object_put(g->state);g->state=json_object_get(state);g->dirty|=changed;
        if(jbool(state,"quit",false)||jbool(state,"detach",false))g->done=true;
        const char *font=json_string(state,"font","fixed");int size=(int)json_int(state,"font_size",16);
        if(size!=g->font_size||strcmp(font,g->font_name)){int old_width=g->cell_width,old_height=g->line_height;load_font(g,font,size);g->dirty=true;g->layout_changed=old_width!=g->cell_width||old_height!=g->line_height;}
        if(changed){json_object *panes=json_field(state,"panes");for(size_t i=0;i<json_object_array_length(panes);i++){
            json_object *p=json_object_array_get_idx(panes,i);if(jbool(p,"active",false)){
                const char *name=json_string(p,"name","");size_t length=strlen(name);if(length>400)length=400;
                while(length && ((unsigned char)name[length]&0xc0)==0x80)length--;
                char title[512];snprintf(title,sizeof title,"%s%.*s - cpymacs",jbool(p,"modified",false)?"* ":"",(int)length,name);
                if(strcmp(title,g->window_title)){snprintf(g->window_title,sizeof g->window_title,"%s",title);XStoreName(g->display,g->window,title);}break;
            }
        }}
    }
    return response;
}
static void refresh(Gui *g){json_object *r=send_request(g,request_new("snapshot"));if(r)json_object_put(r);}
static void poll_backend(Gui *g) {
    json_object *req=request_new("poll");json_set_int(req,"since",json_int(g->state,"state_id",-1));
    json_object *r=send_request(g,req);if(r)json_object_put(r);
}
/* Keep complete key events in order, but render just once for an already queued
 * burst. Any request needing fresh state flushes before doing its own work. */
static void flush_key_batch(Gui *g) {
    if(!g->key_batch)return;
    json_object *keys=g->key_batch;g->key_batch=NULL;
    json_object *req=request_new("keys");json_object_object_add(req,"keys",keys);
    json_object *r=send_request(g,req);if(r)json_object_put(r);
}
static void key_request(Gui *g,const char *key) {
    if(g->batching_keys){
        if(!g->key_batch)g->key_batch=json_object_new_array();
        json_object_array_add(g->key_batch,json_object_new_string(key));return;
    }
    json_object *req=request_new("key");json_set_string(req,"key",key);
    json_object *r=send_request(g,req);if(r)json_object_put(r);
}
static bool insert_clipboard(Gui *g,const char *s,size_t n) {
    if(n>CLIPBOARD_LIMIT){snprintf(g->notice,sizeof g->notice,"Clipboard exceeds 8 MiB; nothing was pasted");g->dirty=true;return false;}
    json_object *req=request_new("clipboard_paste");json_object_object_add(req,"text",json_object_new_string_len(s,(int)n));
    if(g->anchored)json_set_int(req,"expected_state_id",g->pending_state_id);
    if(g->drop_pending){json_set_int(req,"pane",g->drop_pane);json_set_int(req,"line",g->drop_line);json_set_int(req,"column",g->drop_column);}
    json_object *r=send_request(g,req);bool ok=r && jbool(r,"ok",false);if(r)json_object_put(r);return ok;
}
static void clear_incoming(Gui *g) {
    g->receiving=false;g->pending_selection=None;g->pending_target=None;
    g->incoming_type=None;g->transfer_deadline=0;g->anchored=false;
    free(g->incoming);g->incoming=NULL;g->incoming_len=g->incoming_cap=0;
}
static void paste(Gui *g,Atom selection) {
    flush_key_batch(g);if(g->done)return;
    /* Serialize conversions so an earlier SelectionNotify cannot satisfy a
       newer paste request using the same selection property. */
    if(g->pending_selection!=None){snprintf(g->notice,sizeof g->notice,"Waiting for clipboard data");g->dirty=true;return;}
    clear_incoming(g);
    Window owner=XGetSelectionOwner(g->display,selection);
    /* An empty or unsupported OS clipboard must never paste stale kill-ring text. */
    if(owner==None){snprintf(g->notice,sizeof g->notice,"Clipboard is empty");g->dirty=true;return;}
    refresh(g);if(g->done||!g->state)return;g->pending_state_id=json_int(g->state,"state_id",-1);g->anchored=true;
    if(owner==g->window){const char *s=selection==XA_PRIMARY?g->primary_text:g->clipboard_text;if(s)insert_clipboard(g,s,strlen(s));clear_incoming(g);return;}
    g->pending_selection=selection;g->pending_target=g->utf8;g->transfer_deadline=milliseconds()+15000;
    XDeleteProperty(g->display,g->window,g->selection_property);
    XConvertSelection(g->display,selection,g->pending_target,g->selection_property,g->window,CurrentTime);
}
static char *latin1_to_utf8(const unsigned char *s,size_t n,size_t *length) {
    if(n>CLIPBOARD_LIMIT)return NULL;size_t bytes=n;
    for(size_t i=0;i<n;i++)if(s[i]>=128 && ++bytes>CLIPBOARD_LIMIT)return NULL;
    char *out=malloc(bytes+1);if(!out)return NULL;size_t j=0;
    for(size_t i=0;i<n;i++){if(s[i]<128)out[j++]=(char)s[i];else{out[j++]=(char)(0xc0|(s[i]>>6));out[j++]=(char)(0x80|(s[i]&63));}}
    out[j]=0;*length=j;return out;
}
static char *utf8_to_latin1(const char *s,size_t n,size_t *length) {
    char *out=malloc(n+1);if(!out)return NULL;size_t j=0;
    for(size_t i=0;i<n;){unsigned char c=(unsigned char)s[i++];if(c<128)out[j++]=(char)c;
        else if((c==0xc2||c==0xc3)&&i<n&&((unsigned char)s[i]&0xc0)==0x80)out[j++]=(char)(((c&3)<<6)|((unsigned char)s[i++]&63));
        else{free(out);return NULL;}}
    out[j]=0;*length=j;return out;
}
static bool selection_type(Gui *g,Atom type) {
    return type==g->pending_target||type==g->utf8||type==g->plain_utf8||type==g->plain||type==XA_STRING;
}
static void selection_request(Gui *g,XSelectionRequestEvent *request) {
    XSelectionEvent response={0};response.type=SelectionNotify;response.display=request->display;response.requestor=request->requestor;response.selection=request->selection;response.target=request->target;response.time=request->time;response.property=None;
    Atom property=request->property==None?request->target:request->property;
    const char *text=request->selection==XA_PRIMARY?g->primary_text:g->clipboard_text;
    if(request->selection!=XA_PRIMARY && request->selection!=g->clipboard)text=NULL;
    if(text && request->target==g->targets){
        Atom targets[]={g->targets,g->utf8,g->plain_utf8,g->plain,XA_STRING};
        size_t length;char *legacy=utf8_to_latin1(text,strlen(text),&length);int count=legacy?5:4;free(legacy);
        XChangeProperty(g->display,request->requestor,property,XA_ATOM,32,PropModeReplace,(unsigned char*)targets,count);response.property=property;
    } else if(text && (request->target==g->utf8 || request->target==g->plain_utf8 || request->target==g->plain || request->target==XA_STRING)) {
        size_t n=strlen(text);char *converted=NULL;
        if(request->target==XA_STRING){converted=utf8_to_latin1(text,n,&n);text=converted;}
        if(text && n<=65536){XChangeProperty(g->display,request->requestor,property,request->target,8,PropModeReplace,(const unsigned char*)text,(int)n);response.property=property;}
        else if(text && !g->sending){
            g->sending=strdup(text);if(g->sending){g->send_length=n;g->send_offset=0;g->send_window=request->requestor;g->send_property=property;g->send_type=request->target;g->send_deadline=milliseconds()+15000;
                unsigned long size=(unsigned long)n;XWindowAttributes attributes;
                if(XGetWindowAttributes(g->display,request->requestor,&attributes))XSelectInput(g->display,request->requestor,attributes.your_event_mask|PropertyChangeMask);
                XChangeProperty(g->display,request->requestor,property,g->incr,32,PropModeReplace,(unsigned char*)&size,1);response.property=property;}
        }
        free(converted);
    }
    XSendEvent(g->display,request->requestor,False,0,(XEvent*)&response);XFlush(g->display);
}
static int hex_digit(unsigned char c) {
    if(c>='0'&&c<='9')return c-'0';if(c>='a'&&c<='f')return c-'a'+10;if(c>='A'&&c<='F')return c-'A'+10;return -1;
}
static bool valid_utf8_text(const char *s,size_t n) {
    for(size_t i=0;i<n;){unsigned char a=(unsigned char)s[i++];if(!a)return false;if(a<128)continue;
        unsigned need;uint32_t value,minimum;
        if(a>=0xc2&&a<=0xdf){need=1;value=a&31u;minimum=0x80;}
        else if(a>=0xe0&&a<=0xef){need=2;value=a&15u;minimum=0x800;}
        else if(a>=0xf0&&a<=0xf4){need=3;value=a&7u;minimum=0x10000;}
        else return false;
        if(n-i<need)return false;
        for(unsigned j=0;j<need;j++){unsigned char c=(unsigned char)s[i++];if((c&0xc0)!=0x80)return false;value=(value<<6)|(c&63u);}
        if(value<minimum||value>0x10ffff||(value>=0xd800&&value<=0xdfff))return false;
    }return true;
}
static char *decode_file_uri(const char *data,size_t n) {
    if(n<8||memcmp(data,"file://",7))return NULL;size_t p=7;
    if(n-p>=10&&!memcmp(data+p,"localhost/",10))p+=9;
    if(p==n||data[p]!='/')return NULL;
    char *path=malloc(n-p+1);if(!path)return NULL;size_t used=0;
    while(p<n){unsigned char c=(unsigned char)data[p++];
        if(c=='%'){if(p+1>=n||hex_digit((unsigned char)data[p])<0||hex_digit((unsigned char)data[p+1])<0){free(path);return NULL;}
            c=(unsigned char)(hex_digit((unsigned char)data[p])*16+hex_digit((unsigned char)data[p+1]));p+=2;}
        if(!c){free(path);return NULL;}path[used++]=(char)c;
    }
    path[used]=0;if(!valid_utf8_text(path,used)){free(path);return NULL;}return path;
}
static bool open_uris(Gui *g,const char *data,size_t n) {
    /* Parse all entries before opening any file, to avoid partial invalid drops. */
    char *paths[64];size_t count=0;bool ok=true;
    for(size_t i=0;i<n && ok;){
        size_t a=i;while(i<n&&data[i]!='\r'&&data[i]!='\n')i++;size_t z=i;while(i<n&&(data[i]=='\r'||data[i]=='\n'))i++;
        if(a==z||data[a]=='#')continue;
        if(count==64){ok=false;break;}char *path=decode_file_uri(data+a,z-a);
        if(!path){ok=false;break;}paths[count++]=path;
    }
    if(!count)ok=false;
    if(ok)for(size_t i=0;i<count;i++){
        json_object *req=request_new("open");json_set_string(req,"path",paths[i]);
        if(g->anchored&&i==0)json_set_int(req,"expected_state_id",g->pending_state_id);
        json_object_object_add(req,"no_snapshot",json_object_new_boolean(i+1<count));
        json_object *r=send_request(g,req);if(!r||!jbool(r,"ok",false))ok=false;if(r)json_object_put(r);if(!ok)break;
    }
    for(size_t i=0;i<count;i++)free(paths[i]);return ok;
}
static void deliver_selection(Gui *g,const char *s,size_t n,Atom type) {
    char *converted=NULL;
    if(type==XA_STRING){converted=latin1_to_utf8((const unsigned char*)s,n,&n);if(!converted){if(g->drop_pending)finish_drop(g,false);clear_incoming(g);return;}s=converted;}
    if(!valid_utf8_text(s,n)){snprintf(g->notice,sizeof g->notice,"Paste cancelled: clipboard text must be UTF-8 without NUL bytes");g->dirty=true;free(converted);if(g->drop_pending)finish_drop(g,false);clear_incoming(g);return;}
    bool ok=false;
    if(g->drop_pending){
        if(g->drop_type==g->uri_list)ok=open_uris(g,s,n);
        else ok=insert_clipboard(g,s,n);
        finish_drop(g,ok);
    }else ok=insert_clipboard(g,s,n);
    (void)ok;free(converted);clear_incoming(g);
}
static void property_event(Gui *g,XPropertyEvent *event) {
    if(g->sending && event->window==g->send_window && event->atom==g->send_property && event->state==PropertyDelete) {
        size_t n=g->send_length-g->send_offset;if(n>65536)n=65536;
        XChangeProperty(g->display,g->send_window,g->send_property,g->send_type,8,PropModeReplace,(unsigned char*)g->sending+g->send_offset,(int)n);g->send_offset+=n;g->send_deadline=milliseconds()+15000;
        if(!n){free(g->sending);g->sending=NULL;}return;
    }
    if(g->receiving && event->window==g->window && event->atom==g->selection_property && event->state==PropertyNewValue) {
        Atom type;int format;unsigned long count,after;unsigned char *data=NULL;
        if(XGetWindowProperty(g->display,g->window,g->selection_property,0,CP_MAX_FRAME/4,True,AnyPropertyType,&type,&format,&count,&after,&data)!=Success)return;
        bool valid=format==8&&!after&&selection_type(g,type)&&count<=CLIPBOARD_LIMIT-g->incoming_len&&(!g->incoming_type||type==g->incoming_type);
        if(!valid){if(g->drop_pending)finish_drop(g,false);clear_incoming(g);XDeleteProperty(g->display,g->window,g->selection_property);}
        else if(!count){char *complete=g->incoming;size_t length=g->incoming_len;Atom encoding=g->incoming_type?g->incoming_type:type;g->incoming=NULL;deliver_selection(g,complete?complete:"",length,encoding);free(complete);}
        else{
            size_t needed=g->incoming_len+count+1;
            if(needed>g->incoming_cap){size_t capacity=g->incoming_cap?g->incoming_cap:65536;while(capacity<needed){if(capacity>CLIPBOARD_LIMIT/2){capacity=CLIPBOARD_LIMIT+1;break;}capacity*=2;}char *p=realloc(g->incoming,capacity);
                if(!p){if(g->drop_pending)finish_drop(g,false);clear_incoming(g);}else{g->incoming=p;g->incoming_cap=capacity;}}
            if(g->receiving){memcpy(g->incoming+g->incoming_len,data,count);g->incoming_len+=count;g->incoming[g->incoming_len]=0;g->incoming_type=type;g->transfer_deadline=milliseconds()+15000;}
        }
        if(data)XFree(data);
    }
}
static void selection_notify(Gui *g,XSelectionEvent *event) {
    if(event->requestor!=g->window||event->selection!=g->pending_selection||event->target!=g->pending_target)return;
    if(event->property==None){
        if(!g->drop_pending && g->pending_target!=XA_STRING){
            g->pending_target=g->pending_target==g->utf8?g->plain_utf8:g->pending_target==g->plain_utf8?g->plain:XA_STRING;
            g->transfer_deadline=milliseconds()+15000;XConvertSelection(g->display,g->pending_selection,g->pending_target,g->selection_property,g->window,event->time);
        }
        else{snprintf(g->notice,sizeof g->notice,"Clipboard does not provide a supported text format");g->dirty=true;if(g->drop_pending)finish_drop(g,false);clear_incoming(g);}return;
    }
    if(event->property!=g->selection_property)return;
    Atom type;int format;unsigned long count,after;unsigned char *data=NULL;
    if(XGetWindowProperty(g->display,g->window,event->property,0,CP_MAX_FRAME/4,True,AnyPropertyType,&type,&format,&count,&after,&data)!=Success)return;
    if(type==g->incr && format==32 && count==1 && !after && data && *(unsigned long*)data<=CLIPBOARD_LIMIT){g->receiving=true;g->transfer_deadline=milliseconds()+15000;}
    else if(format==8 && !after && selection_type(g,type) && count<=CLIPBOARD_LIMIT && data)deliver_selection(g,(const char*)data,count,type);
    else{snprintf(g->notice,sizeof g->notice,"Paste cancelled: unsupported or oversized clipboard data");g->dirty=true;if(g->drop_pending)finish_drop(g,false);clear_incoming(g);}
    if(data)XFree(data);
}
static void key_event(Gui *g,XKeyEvent *event) {
    if(g->dragging && XLookupKeysym(event,0)==XK_Escape){g->dragging=g->drag_selection=false;g->dirty=true;return;}
    if(g->menu_open){
        KeySym key=XLookupKeysym(event,0);g->dirty=true;
        if(key==XK_Up || key==XK_KP_Up || key==XK_Down || key==XK_KP_Down){
            bool up=key==XK_Up || key==XK_KP_Up;
            g->menu_hover=g->menu_hover<0?(up?2:0):(g->menu_hover+(up?2:1))%3;return;
        }
        g->menu_open=false;
        if(key==XK_Escape || ((event->state&ControlMask)&&key==XK_g))return;
        int row=(key==XK_Return || key==XK_KP_Enter)?g->menu_hover:key==XK_c?0:key==XK_x?1:(key==XK_v || key==XK_p)?2:-1;
        if(row==0){copy_selection(g,false);return;}
        if(row==1){copy_selection(g,true);return;}
        if(row==2){paste(g,g->clipboard);return;}
    }
    if(event->state&ShiftMask){KeySym shortcut=XLookupKeysym(event,0);
        if(shortcut==XK_Insert||shortcut==XK_KP_Insert||((event->state&ControlMask)&&shortcut==XK_v)){paste(g,g->clipboard);return;}
        if((event->state&ControlMask)&&shortcut==XK_c){copy_selection(g,false);return;}
        if(shortcut==XK_Delete||shortcut==XK_KP_Delete){copy_selection(g,true);return;}
    }
    if(event->state&ControlMask){KeySym shortcut=XLookupKeysym(event,0);if(shortcut==XK_Insert||shortcut==XK_KP_Insert){copy_selection(g,false);return;}}
    bool control=(event->state&ControlMask)!=0,meta=(event->state&Mod1Mask)!=0;KeySym symbol=NoSymbol;char text[256]={0};int n=0;Status status=0;
    if(g->ic && !control && !meta){n=Xutf8LookupString(g->ic,event,text,sizeof text-1,&symbol,&status);if(status==XBufferOverflow){
        if(n<=0||(unsigned)n>CLIPBOARD_LIMIT)return;int capacity=n;char *large=malloc((size_t)capacity+1);if(!large)return;
        n=Xutf8LookupString(g->ic,event,large,capacity,&symbol,&status);
        if(n<0||n>capacity||status==XBufferOverflow){free(large);return;}
        large[n]=0;json_object *req=request_new("insert");json_set_string(req,"text",large);json_object *r=send_request(g,req);if(r)json_object_put(r);free(large);return;
    }}
    else n=XLookupString(event,text,sizeof text-1,&symbol,NULL);
    if(n<0)n=0;text[n]=0;const char *special=NULL;char key[100]={0},base[80]={0};
    switch(symbol){case XK_Return:case XK_KP_Enter:special="RET";break;case XK_Tab:case XK_KP_Tab:case XK_ISO_Left_Tab:special="TAB";break;case XK_BackSpace:special="DEL";break;case XK_Delete:case XK_KP_Delete:special="<delete>";break;
        case XK_Left:case XK_KP_Left:special="<left>";break;case XK_Right:case XK_KP_Right:special="<right>";break;case XK_Up:case XK_KP_Up:special="<up>";break;case XK_Down:case XK_KP_Down:special="<down>";break;case XK_Home:case XK_KP_Home:special="<home>";break;case XK_End:case XK_KP_End:special="<end>";break;case XK_Page_Up:case XK_KP_Page_Up:special="<prior>";break;case XK_Page_Down:case XK_KP_Page_Down:special="<next>";break;case XK_Escape:special="ESC";break;default:break;}
    if(symbol>=XK_F1 && symbol<=XK_F12){snprintf(base,sizeof base,"<f%lu>",(unsigned long)(symbol-XK_F1+1));special=base;}
    if(control){
        if(symbol==XK_space || symbol==XK_at)strcpy(key,"C-SPC");
        else if(symbol==XK_slash)strcpy(key,"C-/");else if(symbol==XK_underscore)strcpy(key,"C-_");else if(symbol==XK_question)strcpy(key,"C-?");
        else if(symbol==XK_Left||symbol==XK_KP_Left)strcpy(key,"M-b");else if(symbol==XK_Right||symbol==XK_KP_Right)strcpy(key,"M-f");
        else if(symbol==XK_Home||symbol==XK_KP_Home)strcpy(key,"M-<");else if(symbol==XK_End||symbol==XK_KP_End)strcpy(key,"M->");
        else if(symbol==XK_BackSpace)strcpy(key,"M-DEL");else if(symbol==XK_Delete||symbol==XK_KP_Delete)strcpy(key,"M-d");
        else{KeySym unshift=XLookupKeysym(event,0);if(unshift>=XK_a && unshift<=XK_z)snprintf(key,sizeof key,"C-%c",(char)unshift);else if(unshift>=XK_A && unshift<=XK_Z)snprintf(key,sizeof key,"C-%c",(char)(unshift-XK_A+'a'));else if(special)snprintf(key,sizeof key,"C-%s",special);}
    }else if(meta){if(special)snprintf(key,sizeof key,"M-%s",special);else if(n)snprintf(key,sizeof key,"M-%.70s",text);}
    else if(special)snprintf(key,sizeof key,"%s",special);
    /* An input method may commit multiple Unicode code points in one event. */
    else if(n){
        mbstate_t commit_state={0};wchar_t commit_char;size_t first_commit=mbrtowc(&commit_char,text,(size_t)n,&commit_state);
        if(first_commit<(size_t)n){json_object *req=request_new("insert");json_set_string(req,"text",text);json_object *r=send_request(g,req);if(r)json_object_put(r);return;}
        if((size_t)n<sizeof key)memcpy(key,text,(size_t)n+1);else return;
    }
    if(!*key)return;
    if(!strcmp(key,"C-g")){g->dragging=g->drag_selection=false;g->dirty=true;}
    key_request(g,key);
}
static bool locate(Gui *g,int x,int y,Location *at) {
    if(!g->state||x<0||y<0)return false;
    json_object *panes=json_field(g->state,"panes");int cx=x/g->cell_width,cy=y/g->line_height;
    for(size_t i=0;i<json_object_array_length(panes);i++){
        json_object *p=json_object_array_get_idx(panes,i);int px=(int)json_int(p,"x",0),py=(int)json_int(p,"y",0),w=(int)json_int(p,"width",0),h=(int)json_int(p,"height",0),gutter=(int)json_int(p,"gutter",0);
        if(cx<px||cx>=px+w||cy<py||cy>=py+h-1)continue;
        at->pane=(int)json_int(p,"index",0);at->line=json_int(p,"top",0)+cy-py;
        int column=cx-px-gutter;if(column<0)column=0;at->column=json_int(p,"left",0)+column;return true;
    }return false;
}
static json_object *location_request(const char *op,const Location *at) {
    json_object *req=request_new(op);json_set_int(req,"pane",at->pane);json_set_int(req,"line",at->line);json_set_int(req,"column",at->column);return req;
}
static void mouse_point(Gui *g,int x,int y,bool extend) {
    Location at;if(!locate(g,x,y,&at))return;
    json_object *req=location_request("click",&at);json_object_object_add(req,"extend",json_object_new_boolean(extend));
    json_object *r=send_request(g,req);if(r)json_object_put(r);
}
static void select_primary(Gui *g) {
    json_object *req=request_new("selection");json_object_object_add(req,"no_snapshot",json_object_new_boolean(true));json_object *r=send_request(g,req);
    if(r && jbool(r,"ok",false)){json_object *s=json_field(r,"result");if(s && json_object_is_type(s,json_type_string) && *json_object_get_string(s)){free(g->primary_text);g->primary_text=strdup(json_object_get_string(s));XSetSelectionOwner(g->display,XA_PRIMARY,g->window,CurrentTime);}}
    if(r)json_object_put(r);
}
static void copy_selection(Gui *g,bool cut) {
    /* GUI clipboard operations are independent of Emacs mark/kill/yank commands.
       The backend returns the exact range and keeps Copy's selection active. */
    json_object *r=send_request(g,request_new(cut?"clipboard_cut":"clipboard_copy"));
    json_object *value=json_field(r,"result");
    if(r&&jbool(r,"ok",false)&&value&&json_object_is_type(value,json_type_string)&&json_object_get_string_len(value)>0){
        char *selected=strdup(json_object_get_string(value));
        if(selected){free(g->clipboard_text);g->clipboard_text=selected;XSetSelectionOwner(g->display,g->clipboard,g->window,CurrentTime);}
    }
    if(r)json_object_put(r);
}
static int menu_row(Gui *g,int x,int y) {
    if(!g->menu_open||x<g->menu_x||x>=g->menu_x+g->menu_width||y<g->menu_y||y>=g->menu_y+3*(g->line_height+6))return -1;
    return (y-g->menu_y)/(g->line_height+6);
}
static void button_press(Gui *g,XButtonEvent *event) {
    if(g->menu_open){int row=menu_row(g,event->x,event->y);g->menu_open=false;g->dirty=true;
        if(event->button==Button1){if(row==0)copy_selection(g,false);else if(row==1)copy_selection(g,true);else if(row==2)paste(g,g->clipboard);return;}}
    if(event->button==Button3){
        g->dragging=g->drag_selection=false;
        Location at;if(locate(g,event->x,event->y,&at)){
            json_object *req=location_request("hit_test",&at);json_object_object_add(req,"no_snapshot",json_object_new_boolean(true));
            json_object *r=send_request(g,req);bool inside=r&&jbool(r,"ok",false)&&jbool(json_field(r,"result"),"selected",false);
            if(r)json_object_put(r);if(!inside)mouse_point(g,event->x,event->y,false);
        }
        g->menu_width=18*g->cell_width;if(g->menu_width>g->width)g->menu_width=g->width;
        g->menu_x=event->x;g->menu_y=event->y;
        if(g->menu_x+g->menu_width>g->width)g->menu_x=g->width-g->menu_width;
        int height=3*(g->line_height+6);if(g->menu_y+height>g->height)g->menu_y=g->height-height;
        if(g->menu_y<0)g->menu_y=0;g->menu_hover=0;g->menu_open=true;g->dirty=true;return;
    }
    if(event->button==Button1){
        Location at;if(!locate(g,event->x,event->y,&at))return;
        g->dragging=true;g->drag_selection=false;g->drag_moved=false;g->drag_x=event->x;g->drag_y=event->y;
        g->last_mouse_x=event->x/g->cell_width;g->last_mouse_y=event->y/g->line_height;
        if(!(event->state&ShiftMask)){
            json_object *req=location_request("hit_test",&at);json_object_object_add(req,"no_snapshot",json_object_new_boolean(true));
            json_object *r=send_request(g,req),*hit=json_field(r,"result");
            if(r&&jbool(r,"ok",false)&&jbool(hit,"selected",false)){
                g->drag_selection=true;g->drag_pane=at.pane;g->drag_start=json_int(hit,"start",0);g->drag_end=json_int(hit,"end",0);g->drag_revision=json_int(hit,"revision",-1);
            }
            if(r)json_object_put(r);
        }
        if(!g->drag_selection)mouse_point(g,event->x,event->y,(event->state&ShiftMask)!=0);
    }else if(event->button==Button2)paste(g,XA_PRIMARY);
    else if(event->button==Button4||event->button==Button5){
        json_object *req=request_new("command");json_set_string(req,"name",event->button==Button4?"scroll-down-command":"scroll-up-command");json_set_int(req,"count",3);
        json_object *r=send_request(g,req);if(r)json_object_put(r);
    }
}
static void motion(Gui *g,XMotionEvent *event) {
    if(g->menu_open){int row=menu_row(g,event->x,event->y);if(row!=g->menu_hover){g->menu_hover=row;g->dirty=true;}return;}
    if(!g->dragging)return;
    if(abs(event->x-g->drag_x)>=4||abs(event->y-g->drag_y)>=4)g->drag_moved=true;
    int cx=event->x/g->cell_width,cy=event->y/g->line_height;
    if(cx==g->last_mouse_x&&cy==g->last_mouse_y)return;g->last_mouse_x=cx;g->last_mouse_y=cy;
    if(g->drag_selection){g->dirty=true;return;}
    mouse_point(g,event->x,event->y,true);
}
static void button_release(Gui *g,XButtonEvent *event) {
    if(event->button!=Button1||!g->dragging)return;
    if(g->drag_selection){
        if(g->drag_moved){Location at;if(locate(g,event->x,event->y,&at)){
            json_object *req=location_request("drag",&at);json_set_int(req,"source_pane",g->drag_pane);json_set_int(req,"start",g->drag_start);json_set_int(req,"end",g->drag_end);json_set_int(req,"revision",g->drag_revision);
            json_object_object_add(req,"copy",json_object_new_boolean((event->state&ControlMask)!=0));
            json_object *r=send_request(g,req);if(r)json_object_put(r);
        }}else mouse_point(g,event->x,event->y,false);
    }else if(g->drag_moved)mouse_point(g,event->x,event->y,true);
    g->dragging=g->drag_selection=false;g->dirty=true;select_primary(g);
}
static void xdnd_message(Gui *g,Window target,Atom kind,long a,long b,long c,long d,long e) {
    XEvent event={0};event.xclient.type=ClientMessage;event.xclient.display=g->display;event.xclient.window=target;event.xclient.message_type=kind;event.xclient.format=32;
    event.xclient.data.l[0]=a;event.xclient.data.l[1]=b;event.xclient.data.l[2]=c;event.xclient.data.l[3]=d;event.xclient.data.l[4]=e;
    XSendEvent(g->display,target,False,NoEventMask,&event);XFlush(g->display);
}
static void finish_drop(Gui *g,bool accepted) {
    if(g->drop_source)xdnd_message(g,g->drop_source,g->xdnd_finished,(long)g->window,accepted?1:0,accepted?(long)g->xdnd_copy:0,0,0);
    g->drop_source=None;g->drop_type=None;g->drop_pending=g->drop_accept=false;g->dirty=true;
}
static Atom supported_drop_type(Gui *g,const Atom *types,size_t count) {
    Atom wanted[]={g->uri_list,g->utf8,g->plain_utf8,g->plain,XA_STRING};
    for(size_t i=0;i<sizeof wanted/sizeof *wanted;i++)for(size_t j=0;j<count;j++)if(types[j]==wanted[i])return wanted[i];return None;
}
static void xdnd_event(Gui *g,XClientMessageEvent *event) {
    if(event->format!=32)return;
    if(event->message_type==g->xdnd_enter){
        if(g->drop_pending)return;
        g->drop_source=(Window)event->data.l[0];g->drop_version=(int)((unsigned long)event->data.l[1]>>24);g->drop_type=None;g->drop_accept=false;
        if(g->drop_version<3||g->pending_selection!=None)return;
        if(event->data.l[1]&1){Atom actual;int format;unsigned long count,after;unsigned char *data=NULL;
            if(XGetWindowProperty(g->display,g->drop_source,g->xdnd_types,0,1024,False,XA_ATOM,&actual,&format,&count,&after,&data)==Success&&format==32&&!after&&data)g->drop_type=supported_drop_type(g,(Atom*)data,count);
            if(data)XFree(data);
        }else{Atom types[]={(Atom)event->data.l[2],(Atom)event->data.l[3],(Atom)event->data.l[4]};g->drop_type=supported_drop_type(g,types,3);}
    }else if(event->message_type==g->xdnd_position && (Window)event->data.l[0]==g->drop_source){
        int rx=(short)((unsigned long)event->data.l[2]>>16),ry=(short)((unsigned long)event->data.l[2]&65535);Window child;
        XTranslateCoordinates(g->display,DefaultRootWindow(g->display),g->window,rx,ry,&g->drop_x,&g->drop_y,&child);
        Location at;g->drop_accept=g->drop_type!=None&&locate(g,g->drop_x,g->drop_y,&at);
        xdnd_message(g,g->drop_source,g->xdnd_status,(long)g->window,g->drop_accept?3:2,0,0,g->drop_accept?(long)g->xdnd_copy:0);g->dirty=true;
    }else if(event->message_type==g->xdnd_leave && (Window)event->data.l[0]==g->drop_source && !g->drop_pending){g->drop_source=None;g->drop_type=None;g->drop_accept=false;g->dirty=true;}
    else if(event->message_type==g->xdnd_drop && (Window)event->data.l[0]==g->drop_source){
        if(!g->drop_accept||g->drop_pending||g->pending_selection!=None){finish_drop(g,false);return;}
        clear_incoming(g);refresh(g);Location at;
        if(g->done||!locate(g,g->drop_x,g->drop_y,&at)){finish_drop(g,false);return;}
        g->drop_pane=at.pane;g->drop_line=at.line;g->drop_column=at.column;
        g->pending_state_id=json_int(g->state,"state_id",-1);g->anchored=true;g->drop_pending=true;g->pending_selection=g->xdnd_selection;g->pending_target=g->drop_type;g->transfer_deadline=milliseconds()+15000;
        XDeleteProperty(g->display,g->window,g->selection_property);
        XConvertSelection(g->display,g->xdnd_selection,g->drop_type,g->selection_property,g->window,(Time)event->data.l[2]);
    }
}
static int ignore_x_error(Display *display,XErrorEvent *event){char error[256];XGetErrorText(display,event->error_code,error,sizeof error);fprintf(stderr,"cpymacs-gui: X11: %s\n",error);return 0;}
int main(int argc,char **argv) {
    setlocale(LC_ALL,"");XSetLocaleModifiers("");const char *backend="cpymacs",*connect=NULL;char **forward=calloc((size_t)argc,sizeof(char*));if(!forward)return 1;int count=0;
    for(int i=1;i<argc;i++){if(!strcmp(argv[i],"--backend-exe") && i+1<argc)backend=argv[++i];else if(!strcmp(argv[i],"--connect") && i+1<argc)connect=argv[++i];else if(!strcmp(argv[i],"--help")){puts("Usage: cpymacs-gui [--backend-exe PATH] [--connect SOCKET] [backend options] [FILE ...]");free(forward);return 0;}else forward[count++]=argv[i];}
    char resolved[4096];if(!strchr(backend,'/')){ssize_t n=readlink("/proc/self/exe",resolved,sizeof resolved-1);if(n>0){resolved[n]=0;char *s=strrchr(resolved,'/');if(s){strcpy(s+1,"cpymacs");backend=resolved;}}}
    Gui g;memset(&g,0,sizeof g);g.connection.fd=-1;g.shared=connect!=NULL;g.dirty=true;g.width=1000;g.height=720;g.display=XOpenDisplay(NULL);
    if(!g.display){fputs("cpymacs-gui: cannot open DISPLAY; run cpymacs --nox\n",stderr);free(forward);return 1;}
    XSetErrorHandler(ignore_x_error);g.screen=DefaultScreen(g.display);g.window=XCreateSimpleWindow(g.display,RootWindow(g.display,g.screen),0,0,(unsigned)g.width,(unsigned)g.height,0,0,BlackPixel(g.display,g.screen));
    XClassHint hint={"cpymacs","Cpymacs"};XSetClassHint(g.display,g.window,&hint);XStoreName(g.display,g.window,"cpymacs");
    XSelectInput(g.display,g.window,ExposureMask|KeyPressMask|KeyReleaseMask|StructureNotifyMask|FocusChangeMask|ButtonPressMask|ButtonReleaseMask|PointerMotionMask|PropertyChangeMask);
    g.gc=XCreateGC(g.display,g.window,0,NULL);g.back=XCreatePixmap(g.display,g.window,(unsigned)g.width,(unsigned)g.height,(unsigned)DefaultDepth(g.display,g.screen));
    g.wm_protocols=XInternAtom(g.display,"WM_PROTOCOLS",False);g.wm_delete=XInternAtom(g.display,"WM_DELETE_WINDOW",False);XSetWMProtocols(g.display,g.window,&g.wm_delete,1);
    g.utf8=XInternAtom(g.display,"UTF8_STRING",False);g.clipboard=XInternAtom(g.display,"CLIPBOARD",False);g.targets=XInternAtom(g.display,"TARGETS",False);g.selection_property=XInternAtom(g.display,"CPYMACS_SELECTION",False);g.incr=XInternAtom(g.display,"INCR",False);
    g.plain=XInternAtom(g.display,"text/plain",False);g.plain_utf8=XInternAtom(g.display,"text/plain;charset=utf-8",False);
    g.xdnd_aware=XInternAtom(g.display,"XdndAware",False);g.xdnd_enter=XInternAtom(g.display,"XdndEnter",False);
    g.xdnd_position=XInternAtom(g.display,"XdndPosition",False);g.xdnd_status=XInternAtom(g.display,"XdndStatus",False);
    g.xdnd_leave=XInternAtom(g.display,"XdndLeave",False);g.xdnd_drop=XInternAtom(g.display,"XdndDrop",False);
    g.xdnd_finished=XInternAtom(g.display,"XdndFinished",False);g.xdnd_selection=XInternAtom(g.display,"XdndSelection",False);
    g.xdnd_types=XInternAtom(g.display,"XdndTypeList",False);g.xdnd_copy=XInternAtom(g.display,"XdndActionCopy",False);
    g.uri_list=XInternAtom(g.display,"text/uri-list",False);
    unsigned long xdnd_version=5;XChangeProperty(g.display,g.window,g.xdnd_aware,XA_ATOM,32,PropModeReplace,(unsigned char*)&xdnd_version,1);
    load_font(&g,"fixed",16);g.im=XOpenIM(g.display,NULL,NULL,NULL);
    if(g.im){XIMStyles *styles=NULL;XGetIMValues(g.im,XNQueryInputStyle,&styles,NULL);XIMStyle selected=0;if(styles){for(unsigned short i=0;i<styles->count_styles;i++)if(styles->supported_styles[i]==(XIMPreeditNothing|XIMStatusNothing)){selected=styles->supported_styles[i];break;}XFree(styles);}if(selected)g.ic=XCreateIC(g.im,XNInputStyle,selected,XNClientWindow,g.window,XNFocusWindow,g.window,NULL);}
    XMapWindow(g.display,g.window);
    if(!connection_open(&g.connection,connect,backend,forward,count)){perror("cpymacs-gui backend");g.done=true;}
    else {
        if(connect)for(int i=0;i<count;i++){if(forward[i][0]=='-'){fprintf(stderr,"cpymacs-gui: backend options cannot be changed on attach\n");g.done=true;break;}json_object *req=request_new("open");json_set_string(req,"path",forward[i]);json_object *r=send_request(&g,req);if(r)json_object_put(r);}
        if(!g.done)refresh(&g);
    }
    free(forward);
    while(!g.done) {
        int processed=0;g.batching_keys=true;
        while(XPending(g.display) && !g.done && processed++<64) {
            XEvent event;XNextEvent(g.display,&event);if(XFilterEvent(&event,g.window))continue;
            /* Keep input order, but replace adjacent obsolete pointer/resize events. */
            if(event.type==MotionNotify||event.type==ConfigureNotify)while(XPending(g.display)){
                XEvent next;XPeekEvent(g.display,&next);if(next.type!=event.type||next.xany.window!=event.xany.window)break;XNextEvent(g.display,&event);
            }
            if(event.type!=KeyPress && event.type!=KeyRelease){flush_key_batch(&g);if(g.done)break;}
            switch(event.type) {
            case Expose:g.dirty=true;break;
            case ConfigureNotify:if(g.width!=event.xconfigure.width || g.height!=event.xconfigure.height){
                g.width=event.xconfigure.width;g.height=event.xconfigure.height;g.menu_open=false;g.dirty=true;
                XFreePixmap(g.display,g.back);g.back=XCreatePixmap(g.display,g.window,(unsigned)g.width,(unsigned)g.height,(unsigned)DefaultDepth(g.display,g.screen));refresh(&g);
            }break;
            case KeyPress:key_event(&g,&event.xkey);break;
            case FocusIn:if(g.ic)XSetICFocus(g.ic);break;
            case FocusOut:if(g.ic)XUnsetICFocus(g.ic);break;
            case ClientMessage:if(event.xclient.message_type==g.wm_protocols&&event.xclient.format==32&&(Atom)event.xclient.data.l[0]==g.wm_delete)key_request(&g,"C-x"),key_request(&g,"C-c");else xdnd_event(&g,&event.xclient);break;
            case ButtonPress:button_press(&g,&event.xbutton);break;
            case MotionNotify:motion(&g,&event.xmotion);break;
            case ButtonRelease:button_release(&g,&event.xbutton);break;
            case SelectionRequest:selection_request(&g,&event.xselectionrequest);break;
            case SelectionNotify:selection_notify(&g,&event.xselection);break;
            case PropertyNotify:property_event(&g,&event.xproperty);break;
            default:break;
            }
        }
        g.batching_keys=false;flush_key_batch(&g);
        if(g.done)break;
        if(g.layout_changed){g.layout_changed=false;refresh(&g);}
        if(g.transfer_deadline && milliseconds()>g.transfer_deadline){snprintf(g.notice,sizeof g.notice,"Paste cancelled: clipboard owner did not respond");g.dirty=true;if(g.drop_pending)finish_drop(&g,false);clear_incoming(&g);}
        if(g.sending && milliseconds()>g.send_deadline){free(g.sending);g.sending=NULL;}
        draw(&g);XFlush(g.display);
        if(XPending(g.display))continue;
        struct pollfd waiting[2]={{ConnectionNumber(g.display),POLLIN,0},{g.connection.fd,0,0}};
        int timeout=g.shared?200:(g.transfer_deadline||g.sending?1000:-1);
        int ready=poll(waiting,2,timeout);
        if(waiting[0].revents&(POLLERR|POLLHUP|POLLNVAL)||waiting[1].revents&(POLLERR|POLLHUP|POLLNVAL))break;
        if(ready==0 && g.shared)poll_backend(&g);else if(ready<0 && errno!=EINTR)break;
    }
    if(g.key_batch)json_object_put(g.key_batch);if(g.state)json_object_put(g.state);if(g.ic)XDestroyIC(g.ic);if(g.im)XCloseIM(g.im);if(g.fonts)XFreeFontSet(g.display,g.fonts);if(g.comment_fonts)XFreeFontSet(g.display,g.comment_fonts);if(g.fallback)XFreeFont(g.display,g.fallback);
    XFreePixmap(g.display,g.back);XFreeGC(g.display,g.gc);XDestroyWindow(g.display,g.window);XCloseDisplay(g.display);connection_close(&g.connection);
    free(g.clipboard_text);free(g.primary_text);free(g.incoming);free(g.sending);return 0;
}
