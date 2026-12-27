#define _GNU_SOURCE
#include "transport.h"
#include "term_style.h"
#include "theme.h"
#include "text.h"
#include <termios.h>
#include <sys/ioctl.h>
#include <poll.h>
#include <unistd.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <wchar.h>
#include <locale.h>
#include <errno.h>
#include <time.h>
#include <limits.h>

#define CPYMACS_TUI_ROW_CACHE 1
/* A CSI-u key can carry 32 seven-digit Unicode scalars, alternate key codes,
 * modifiers and event metadata. Bound the complete sequence without cutting
 * valid associated text at the former function-key-sized 64-byte limit. */
#define CPYMACS_INPUT_SEQUENCE_MAX 512

static struct termios saved_terminal;
static bool terminal_active;
static volatile sig_atomic_t stopping;
static volatile sig_atomic_t resized;
static void restore(void) {
    if(terminal_active){tcsetattr(STDIN_FILENO,TCSAFLUSH,&saved_terminal);fputs("\033[0m\033[?25h\033[?1002l\033[?1006l\033[?2004l\033[?1049l",stdout);fflush(stdout);terminal_active=false;}
}
static void stop(int signo){(void)signo;stopping=1;}
static void resize_terminal(int signo){(void)signo;resized=1;}

typedef struct {
    Connection *connection;
    json_object *state, *clipboard, *painted_panes;
    int rows, cols, failure_errno;
    bool done, failed, changed, menu, selecting, drag_pending, dragging, notice_presented, editor_mouse, paste_active;
    int menu_x, menu_y, menu_hover, start_x, start_y, mouse_x, mouse_y, source_pane;
    int painted_cursor_x, painted_cursor_y, painted_menu_y, painted_completion_rows;
    bool painted_body_cursor, painted_menu;
    int64_t drag_start, drag_end, drag_revision, paste_state;
    char notice[256],painted_hint[2048];
} Terminal;

/* This explicit editor mode has an independent clipboard. The default terminal
 * mode leaves mouse selection and the system clipboard to the terminal client. */
static const char *const menu_items[] = {"Copy  (c)", "Cut   (x)", "Paste (v)"};
#define MENU_ROWS 3
#define MENU_WIDTH 12
static TermPalette terminal_palette;
static TermColors terminal_colors;
static bool software_cursor;

typedef struct {
    FILE *out;
    int used, limit, cursor, face;
    bool last_cursor;
} Paint;
static void paint_face(Paint *p, int face) {
    if (face != p->face) {
        term_face_write(p->out, &terminal_palette, terminal_colors, face);
        p->face = face;
    }
}
/* Ordinary code and padding are overwhelmingly ASCII. Write each same-face run
 * at once, splitting only at the one software-cursor cell. */
static void paint_ascii(Paint *p,const char *text,size_t length,int face) {
    if(length>(size_t)(p->limit-p->used))length=(size_t)(p->limit-p->used);
    if(!length)return;
    size_t before=length;
    if(software_cursor && p->cursor>=p->used && (size_t)(p->cursor-p->used)<length)
        before=(size_t)(p->cursor-p->used);
    if(before){paint_face(p,face);fwrite(text,1,before,p->out);}
    if(before<length){
        paint_face(p,TERM_CURSOR_FACE);fputc((unsigned char)text[before],p->out);
        if(before+1<length){paint_face(p,face);fwrite(text+before+1,1,length-before-1,p->out);}
    }
    p->used+=(int)length;p->last_cursor=before<length && before+1==length;
}
static void paint_text(Paint *p, const char *text, size_t length, int face) {
    mbstate_t state = {0};
    for (size_t i = 0; i < length;) {
        if((unsigned char)text[i]>=32 && (unsigned char)text[i]<127) {
            size_t end=i,available=(size_t)(p->limit-p->used);
            while(end<length && end-i<available && (unsigned char)text[end]>=32 && (unsigned char)text[end]<127)end++;
            if(end==i)break;
            paint_ascii(p,text+i,end-i,face);i=end;continue;
        }
        wchar_t wc;
        size_t n = mbrtowc(&wc, text+i, length-i, &state);
        bool invalid = n == (size_t)-1 || n == (size_t)-2 || !n;
        if (invalid) { memset(&state, 0, sizeof state); n = 1; wc = L'?'; }
        int width = wcwidth(wc);bool escaped=width<0;
        if (escaped) width = wc<32 || wc==127?2:1;
        if (p->used + width > p->limit || (p->used == p->limit && width > 0)) break;
        if (!width && !p->used) { i += n; continue; }
        bool cursor = width == 0 ? p->last_cursor :
            software_cursor && p->cursor >= p->used && p->cursor < p->used+width;
        paint_face(p, cursor ? TERM_CURSOR_FACE : face);
        if (invalid) fputc('?', p->out);
        else if (escaped) {
            /* Only ASCII controls have a two-cell caret representation.
               Reducing a Unicode scalar modulo 128 can itself emit ESC or
               another terminal control, as well as disagreeing with backend
               cursor columns. The stored character remains untouched. */
            if(wc<32 || wc==127){fputc('^',p->out);fputc(wc==127?'?':(int)wc+64,p->out);}
            else fputc('?',p->out);
        } else fwrite(text+i, 1, n, p->out);
        p->used += width; i += n; p->last_cursor = cursor;
    }
}
/* Clip by display columns, including a partially visible wide/control glyph.
 * Prompt and input share the skip counter so long file names retain their tail. */
static void paint_scrolled(Paint *p,const char *text,size_t length,int face,int *skip) {
    mbstate_t state={0};size_t at=0;
    while(at<length && *skip>0) {
        wchar_t wc;size_t n=mbrtowc(&wc,text+at,length-at,&state);
        if(n==(size_t)-1 || n==(size_t)-2 || !n){memset(&state,0,sizeof state);n=1;wc=L'?';}
        int width=wcwidth(wc);if(width<0)width=wc<32 || wc==127?2:1;
        at+=n;
        if(width>*skip) {
            int visible=width-*skip;*skip=0;
            while(visible-->0)paint_text(p," ",1,face);
        } else *skip-=width;
    }
    if(!*skip)paint_text(p,text+at,length-at,face);
}
static void paint_padding(Paint *p, int face) {
    static const char spaces[]="                                                                ";
    while(p->used<p->limit)paint_ascii(p,spaces,sizeof spaces-1,face);
    p->last_cursor=false;
}
static int text_columns(const char *text, size_t length, int limit) {
    int columns = 0; mbstate_t state = {0};
    for (size_t i = 0; i < length && columns < limit;) {
        if((unsigned char)text[i]>=32 && (unsigned char)text[i]<127){columns++;i++;continue;}
        wchar_t wc; size_t n = mbrtowc(&wc, text+i, length-i, &state);
        if (n == (size_t)-1 || n == (size_t)-2 || !n) {
            memset(&state, 0, sizeof state); n = 1; wc = L'?';
        }
        int width = wcwidth(wc); if (width < 0) width = wc<32 || wc==127?2:1;
        if (columns+width > limit) break;
        columns += width; i += n;
    }
    return columns;
}
/* Snapshot rows are immutable protocol values. Compare their inputs before
 * allocating streams and composing SGR output: cursor movement normally needs
 * only the two cursor rows, the modeline and the minibuffer. */
static bool same_layout(json_object *panes,json_object *previous) {
    if(!previous || json_object_array_length(panes)!=json_object_array_length(previous))return false;
    static const char *const fields[]={"x","y","width","height","gutter","active","modeline_visible","separator_width"};
    for(size_t i=0;i<json_object_array_length(panes);i++){
        json_object *a=json_object_array_get_idx(panes,i),*b=json_object_array_get_idx(previous,i);
        for(size_t j=0;j<sizeof fields/sizeof *fields;j++)
            if(!json_object_equal(json_field(a,fields[j]),json_field(b,fields[j])))return false;
    }
    return true;
}
typedef struct {
    json_object *lines,*previous_lines;
    const char *modeline,*previous_modeline;
    int x,y,width,height,gutter,separator;
    bool active, modeline_visible;
} PanePaint;
static bool same_row(const PanePaint *panes,size_t count,int screenrow) {
    for(size_t i=0;i<count;i++){
        const PanePaint *p=&panes[i];
        if(screenrow<p->y || screenrow>=p->y+p->height)continue;
        if(p->modeline_visible && screenrow==p->y+p->height-1){
            const char *current=p->modeline,*before=p->previous_modeline;
            if(strcmp(current,before))return false;
        }else{
            json_object *a=json_object_array_get_idx(p->lines,(size_t)(screenrow-p->y));
            json_object *b=json_object_array_get_idx(p->previous_lines,(size_t)(screenrow-p->y));
            if(a==b)continue;
            /* An edit above the viewport shifts raw byte offsets without
             * changing these cells. Compare only rendered fields. */
            static const char *const fields[]={"text","spans","eol_selected","eol_face"};
            for(size_t j=0;j<sizeof fields/sizeof *fields;j++)
                if(!json_object_equal(json_field(a,fields[j]),json_field(b,fields[j])))return false;
            if(p->gutter>0 && json_int(a,"line",-1)!=json_int(b,"line",-1))return false;
        }
    }
    return true;
}
static void draw_state(Terminal *terminal, char **cache, int *oldrows, int *oldcols) {
    json_object *state = terminal->state;
    static int hardware_x = -1, hardware_y = -1;
    bool output = false;
    int rows = (int)json_int(state,"rows",24), cols = (int)json_int(state,"cols",80);
    if (rows < 1 || rows > 200 || cols < 1 || cols > 500) return;
    uint32_t colors[CP_COLOR_COUNT] = CP_CYBERPUNK_COLORS;
    json_object *palette = json_field(state,"colors");
    if (palette && json_object_is_type(palette,json_type_array))
        for (size_t i = 0; i < CP_COLOR_COUNT && i < json_object_array_length(palette); ++i)
            colors[i] = (uint32_t)json_object_get_int64(json_object_array_get_idx(palette,i)) & 0xffffff;
    bool palette_changed=!terminal_palette.initialized || memcmp(terminal_palette.source,colors,sizeof colors)!=0;
    term_palette_update(&terminal_palette, colors);
    bool resized_frame=rows!=*oldrows || cols!=*oldcols;
    if (rows != *oldrows || cols != *oldcols) {
        term_face_write(stdout, &terminal_palette, terminal_colors, 0);
        /* Paint spaces too: erase-background behaviour is configurable. */
        fputs("\033[2J",stdout); output = true;
        for (int i = 0; i < 200; ++i) { free(cache[i]); cache[i] = NULL; }
        *oldrows = rows; *oldcols = cols;
    }
    json_object *panes = json_field(state,"panes");
    if (!panes || !json_object_is_type(panes,json_type_array)) return;
    int cursor_y = 0, cursor_x = 0, minibuffer_left = 0;
    const char *prompt = json_string(state,"prompt","");
    const char *input = json_string(state,"input","");
    const char *hint=*prompt?(*terminal->notice?terminal->notice:json_string(state,"message","")):"";
    json_object *choices=json_field(state,"completions");
    int choice_rows=0,choice_count=0,choice_columns=1;
    int selected=(int)json_int(state,"completion_index",-1);
    bool focused=jbool(state,"completion_focus",false);
    if(*prompt && rows>=3 && json_object_is_type(choices,json_type_array)){
        int64_t columns=json_int(state,"completion_columns",1);
        if(columns>0 && columns<=cols)choice_columns=(int)columns;
        size_t count=json_object_array_length(choices);
        if(count<=(size_t)(rows-2)*(size_t)choice_columns){
            choice_count=(int)count;
            choice_rows=(choice_count+choice_columns-1)/choice_columns;
        }
    }
    bool list_cursor=focused && selected>=0 && selected<choice_count;
    int cell_width=cols/choice_columns;
    int heading=choice_rows && rows>=choice_rows+6?1:0;
    int overlay=choice_rows+heading;
    /* Read pane geometry once, rather than repeating dictionary lookups for
       every visible row in both the comparison and painting passes. */
    size_t pane_count=json_object_array_length(panes);
    if(pane_count>200)return;
    PanePaint layout[200];
    for (size_t i = 0; i < pane_count; ++i) {
        json_object *p = json_object_array_get_idx(panes,i);
        json_object *old=terminal->painted_panes?json_object_array_get_idx(terminal->painted_panes,i):NULL;
        PanePaint *info=&layout[i];
        *info=(PanePaint){.lines=json_field(p,"lines"),.previous_lines=json_field(old,"lines"),
            .x=(int)json_int(p,"x",0),.y=(int)json_int(p,"y",0),
            .width=(int)json_int(p,"width",cols),.height=(int)json_int(p,"height",rows-1),
            .gutter=(int)json_int(p,"gutter",0),.active=jbool(p,"active",false),
            .separator=(int)json_int(p,"separator_width",0),
            .modeline_visible=jbool(p,"modeline_visible",true)};
        info->modeline=info->active && *hint?hint:json_string(p,"modeline","");
        info->previous_modeline=info->active && *terminal->painted_hint?terminal->painted_hint:json_string(old,"modeline","");
        if (info->active) {
            cursor_y = info->y + (int)json_int(p,"cursor_row",0);
            cursor_x = info->x + (int)json_int(p,"cursor_col",0);
        }
    }
    if (*prompt) {
        size_t point = (size_t)json_int(state,"input_point",0);
        if (point > strlen(input)) point = strlen(input);
        cursor_y = rows-1;
        cursor_x = text_columns(prompt,strlen(prompt),INT_MAX) + text_columns(input,point,INT_MAX);
        if(cursor_x>=cols)minibuffer_left=cursor_x-cols+1;
        cursor_x-=minibuffer_left;
    }
    if(list_cursor){
        cursor_y=rows-2-choice_rows+selected/choice_columns;
        cursor_x=selected%choice_columns*cell_width+(cell_width>2?2:0);
    }
    if (terminal->dragging) { cursor_y = terminal->mouse_y; cursor_x = terminal->mouse_x; }
    if (cursor_y < 0) cursor_y = 0; if (cursor_y >= rows) cursor_y = rows-1;
    if (cursor_x < 0) cursor_x = 0; if (cursor_x >= cols) cursor_x = cols-1;
    bool compatible=!palette_changed && !resized_frame && same_layout(panes,terminal->painted_panes);
    bool body_cursor=software_cursor && !*prompt;
    for (int screenrow = 0; screenrow < rows; ++screenrow) {
        bool menu_row=(terminal->menu && screenrow>=terminal->menu_y && screenrow<terminal->menu_y+MENU_ROWS) ||
            (terminal->painted_menu && screenrow>=terminal->painted_menu_y && screenrow<terminal->painted_menu_y+MENU_ROWS);
        int current_cursor=body_cursor && screenrow==cursor_y?cursor_x:-1;
        int previous_cursor=terminal->painted_body_cursor && screenrow==terminal->painted_cursor_y?terminal->painted_cursor_x:-1;
        /* Also repaint the old overlay when editing resumes or the last
           page is shorter. The underlying panes may be byte-for-byte equal. */
        bool completion_row=(overlay && screenrow>=rows-2-overlay) ||
            (terminal->painted_completion_rows && screenrow>=rows-2-terminal->painted_completion_rows);
        if(compatible && cache[screenrow] && screenrow<rows-1 && !menu_row && !completion_row && current_cursor==previous_cursor &&
           same_row(layout,pane_count,screenrow))continue;
        char *line = NULL; size_t length = 0;
        FILE *out = open_memstream(&line,&length); if (!out) return;
        if (screenrow == rows-1) {
            fprintf(out,"\033[%d;1H",rows);
            Paint paint = {.out=out, .limit=cols, .cursor=*prompt && !list_cursor?cursor_x:-1, .face=-1};
            if (*prompt) {
                int skip=minibuffer_left;
                paint_scrolled(&paint,prompt,strlen(prompt),(int)json_int(state,"prompt_face",CP_FACE_PROMPT),&skip);
                paint_scrolled(&paint,input,strlen(input),(int)json_int(state,"input_face",CP_FACE_DEFAULT),&skip);
                if(*hint && (choice_rows || !strcmp(hint,"Sole completion") ||
                    !strcmp(hint,"Complete, but not unique") || !strcmp(hint,"No completions"))){
                    paint_text(&paint," [",2,CP_FACE_PROMPT);
                    paint_text(&paint,hint,strlen(hint),CP_FACE_PROMPT);
                    paint_text(&paint,"]",1,CP_FACE_PROMPT);
                }
            } else {
                const char *message = *terminal->notice ? terminal->notice : json_string(state,"message","");
                paint_text(&paint,message,strlen(message),*terminal->notice?CP_FACE_ERROR:CP_FACE_DEFAULT);
            }
            paint_padding(&paint,0);
        } else if(overlay && screenrow>=rows-2-overlay) {
            int row=screenrow-(rows-2-choice_rows);
            fprintf(out,"\033[%d;1H",screenrow+1);
            Paint paint={.out=out,.limit=cols,.cursor=list_cursor && screenrow==cursor_y?cursor_x:-1,.face=-1};
            int64_t start=json_int(state,"completion_start",0),total=json_int(state,"completion_total",0);
            if(row<0){
                char label[128];
                snprintf(label,sizeof label,"%lld possible completion%s    %s",(long long)total,total==1?"":"s",
                    focused?"TAB next  S-TAB previous  C-g minibuffer":"M-Down / M-Up preview   M-RET choose");
                paint_text(&paint,label,strlen(label),CP_FACE_PROMPT);
                paint_padding(&paint,CP_FACE_DEFAULT);
            }else if(row==choice_rows) {
                char label[180];
                snprintf(label,sizeof label,"*Completions* %lld-%lld of %lld   %s",
                    (long long)start+1,(long long)start+choice_count,(long long)total,
                    focused?"n/p move   RET choose   q close":"TAB page   M-v select");
                const char *title=*terminal->notice?terminal->notice:label;
                paint_text(&paint,title,strlen(title),CP_FACE_MODELINE);
                paint_padding(&paint,CP_FACE_MODELINE);
            }else{
                for(int col=0;col<choice_columns;col++){
                    int index=row*choice_columns+col;
                    if(index>=choice_count)break;
                    paint.limit=col==choice_columns-1?cols:(col+1)*cell_width;
                    int face=index==selected?CP_FACE_REGION:CP_FACE_DEFAULT;
                    const char *name=json_object_get_string(json_object_array_get_idx(choices,(size_t)index));
                    if(cell_width>2)paint_ascii(&paint,index==selected?"> ":"  ",2,face);
                    if(name)paint_text(&paint,name,strlen(name),face);
                    paint_padding(&paint,CP_FACE_DEFAULT);
                }
                paint.limit=cols;
                paint_padding(&paint,CP_FACE_DEFAULT);
            }
        } else for (size_t i = 0; i < pane_count; ++i) {
            const PanePaint *info=&layout[i];
            int x=info->x, y=info->y,width=info->width,height=info->height,gutter=info->gutter;
            if (screenrow < y || screenrow >= y+height || x < 0 || x+width > cols) continue;
            bool modeline = info->modeline_visible && screenrow == y+height-1;
            int separator=!modeline && info->separator==1 && width>0?1:0;
            int face = modeline ? (info->active ? 9 : 15) : 0;
            fprintf(out,"\033[%d;%dH",screenrow+1,x+1);
            Paint paint = {.out=out,.limit=width-separator,.face=-1,.cursor=-1};
            if (!*prompt && !modeline && screenrow == cursor_y && cursor_x>=x && cursor_x<x+width &&
                (terminal->dragging || info->active))paint.cursor = cursor_x-x;
            if (modeline) {
                const char *text = info->modeline;
                paint_text(&paint,text,strlen(text),face);
            } else {
                json_object *row = json_object_array_get_idx(info->lines,(size_t)(screenrow-y));
                if (gutter) {
                    char text[32]; int64_t n = json_int(row,"line",-1);
                    if (n >= 0) snprintf(text,sizeof text,"%6lld  ",(long long)n+1);
                    else strcpy(text,"        ");
                    int saved_limit = paint.limit;
                    paint.limit = gutter < saved_limit ? gutter : saved_limit;
                    paint_text(&paint,text,strlen(text),19); paint_padding(&paint,19);
                    paint.limit = saved_limit;
                }
                const char *text = json_string(row,"text",""); size_t n = strlen(text), at = 0;
                json_object *spans = json_field(row,"spans");
                if (spans && json_object_is_type(spans,json_type_array)) {
                    for (size_t j = 0; j < json_object_array_length(spans); ++j) {
                        json_object *span = json_object_array_get_idx(spans,j);
                        size_t a=(size_t)json_object_get_int64(json_object_array_get_idx(span,0));
                        size_t z=(size_t)json_object_get_int64(json_object_array_get_idx(span,1));
                        int style=json_object_get_int(json_object_array_get_idx(span,2));
                        if (a < at || a > z || z > n || style < 0 || style >= TERM_FACE_COUNT) continue;
                        paint_text(&paint,text+at,a-at,0);
                        paint_text(&paint,text+a,z-a,style); at = z;
                    }
                }
                paint_text(&paint,text+at,n-at,0);
                if(jbool(row,"eol_selected",false))face=CP_FACE_REGION;
                int eol_face=(int)json_int(row,"eol_face",0);
                if(eol_face==CP_FACE_SEARCH || eol_face==CP_FACE_SEARCH_OTHER)paint_text(&paint," ",1,eol_face);
            }
            paint_padding(&paint,face);
            if(separator){paint.limit=width;paint.cursor=-1;paint_ascii(&paint,"|",1,CP_FACE_MODELINE_INACTIVE);}
        }
        if (terminal->menu && screenrow >= terminal->menu_y && screenrow < terminal->menu_y+MENU_ROWS) {
            int width = cols-terminal->menu_x;
            if (width > MENU_WIDTH) width = MENU_WIDTH;
            fprintf(out,"\033[%d;%dH",screenrow+1,terminal->menu_x+1);
            Paint menu = {.out=out,.limit=width,.cursor=-1,.face=-1};
            const char *item = menu_items[screenrow-terminal->menu_y];
            int face=screenrow-terminal->menu_y==terminal->menu_hover?CP_FACE_REGION:CP_FACE_MODELINE;
            paint_text(&menu,item,strlen(item),face); paint_padding(&menu,face);
        }
        fclose(out);
        if (!cache[screenrow] || strcmp(cache[screenrow],line)) {
            if (!output) fputs("\033[?25l",stdout);
            output = true; fwrite(line,1,length,stdout); free(cache[screenrow]); cache[screenrow]=line;
        } else free(line);
    }
    /* Hardware position stays correct for input methods and terminal tools.
       The default block is painted above, independent of PuTTY's cursor palette. */
    if (output || hardware_x != cursor_x || hardware_y != cursor_y) {
        fprintf(stdout,"\033[%d;%dH",cursor_y+1,cursor_x+1);
        if (!software_cursor) fputs("\033[?25h",stdout);
        fflush(stdout); hardware_x = cursor_x; hardware_y = cursor_y;
    }
    if(terminal->painted_panes)json_object_put(terminal->painted_panes);
    terminal->painted_panes=json_object_get(panes);
    terminal->painted_cursor_x=cursor_x;terminal->painted_cursor_y=cursor_y;
    terminal->painted_body_cursor=body_cursor;
    terminal->painted_menu=terminal->menu;terminal->painted_menu_y=terminal->menu_y;
    terminal->painted_completion_rows=overlay;
    snprintf(terminal->painted_hint,sizeof terminal->painted_hint,"%s",hint);
}

/* Input is a stream, not a sequence of read() calls. A network packet boundary
 * must never become an edit, a missing UTF-8 byte, or the end of a paste. */
typedef struct {
    unsigned char *bytes;
    size_t start, length, capacity;
    char *paste_text;
    size_t paste_length, paste_capacity, paste_encoded;
    unsigned char paste_tail[3];
    size_t paste_tail_length;
    bool paste, capture, paste_rejected, discard_sequence;
    unsigned char control_string, control_utf8_left;
    int64_t escape_since;
    int escape_timeout;
} Input;
typedef enum { EVENT_KEY, EVENT_REQUEST, EVENT_MOUSE, EVENT_NOTICE, EVENT_PASTE_START } EventType;
typedef struct {
    EventType type;
    char key[80];
    json_object *request;
    unsigned button;
    int x, y;
    bool release, paste_manual, paste_end;
    const char *notice;
} InputEvent;
static void sequence_key(const char *seq,char *key);
static int extended_sequence(const char *seq,InputEvent *event);
static int64_t milliseconds(void) {
    struct timespec now; clock_gettime(CLOCK_MONOTONIC,&now);
    return (int64_t)now.tv_sec*1000+now.tv_nsec/1000000;
}
static void consume(Input *input,size_t n) {
    input->start += n; input->length -= n;
    if (!input->length) input->start = 0;
    input->escape_since = 0;
}
static bool read_input(Input *input) {
    if (input->start && input->start+input->length+65536 > input->capacity) {
        memmove(input->bytes,input->bytes+input->start,input->length); input->start=0;
    }
    size_t needed=input->start+input->length+65536;
    if (needed>input->capacity) {
        unsigned char *bytes=realloc(input->bytes,needed);
        if(!bytes)return false; input->bytes=bytes;input->capacity=needed;
    }
    ssize_t n=read(STDIN_FILENO,input->bytes+input->start+input->length,65536);
    if(n<0 && errno==EINTR)return true;
    if(n<=0)return false;input->length+=(size_t)n;return true;
}
static void base_key(int c,char *key) {
    if(c==0)strcpy(key,"C-SPC");else if(c==9)strcpy(key,"TAB");
    else if(c==13)strcpy(key,"RET");else if(c==127)strcpy(key,"DEL");
    else if(c>0 && c<27)snprintf(key,80,"C-%c",'a'+c-1);
    else if(c==31)strcpy(key,"C-_");else if(c<32)snprintf(key,80,"C-%c",c+64);
    else{key[0]=(char)c;key[1]=0;}
}
static size_t character_length(const unsigned char *s,size_t n,bool *invalid) {
    *invalid=false;if(!n)return 0;
    size_t need=s[0]<0x80?1:s[0]>=0xc2 && s[0]<=0xdf?2:s[0]>=0xe0 && s[0]<=0xef?3:s[0]>=0xf0 && s[0]<=0xf4?4:0;
    if(!need){*invalid=true;return 1;}
    for(size_t i=1;i<need && i<n;i++) {
        if((s[i]&0xc0)!=0x80 || (i==1 && ((s[0]==0xe0 && s[i]<0xa0)||(s[0]==0xed && s[i]>=0xa0)||(s[0]==0xf0 && s[i]<0x90)||(s[0]==0xf4 && s[i]>=0x90)))){*invalid=true;return i;}
    }
    return n<need?0:need;
}
static bool append_paste(Input *input,const unsigned char *s,size_t n) {
    /* Track the consumed bytes even after rejecting a payload. A later raw
       C1 closer must still be distinguished from a UTF-8 continuation byte,
       without retaining the oversized or allocation-failed paste itself. */
    if(n>=sizeof input->paste_tail) {
        memcpy(input->paste_tail,s+n-sizeof input->paste_tail,sizeof input->paste_tail);
        input->paste_tail_length=sizeof input->paste_tail;
    } else if(n) {
        size_t keep=input->paste_tail_length;
        if(keep>sizeof input->paste_tail-n)keep=sizeof input->paste_tail-n;
        memmove(input->paste_tail,input->paste_tail+input->paste_tail_length-keep,keep);
        memcpy(input->paste_tail+keep,s,n);input->paste_tail_length=keep+n;
    }
    if(input->paste_rejected)return true;
    size_t encoded=0;
    /* json-c uses two-byte escapes for ordinary line endings and tabs. The
       former six-byte estimate rejected valid newline-dense pastes well below
       the actual protocol limit. Other control bytes use \\u00xx. */
    for(size_t i=0;i<n;i++)encoded+=s[i]<32?
        (s[i]=='\b'||s[i]=='\f'||s[i]=='\n'||s[i]=='\r'||s[i]=='\t'?2:6):
        (s[i]=='"'||s[i]=='\\'||s[i]=='/'?2:1);
    if(encoded>CP_MAX_FRAME-4096-input->paste_encoded){input->paste_rejected=true;return true;}
    input->paste_encoded+=encoded;
    size_t needed=input->paste_length+n+1;
    if(needed>input->paste_capacity) {
        size_t capacity=input->paste_capacity?input->paste_capacity:4096;
        while(capacity<needed)capacity*=2;
        char *p=realloc(input->paste_text,capacity);if(!p)return false;
        input->paste_text=p;input->paste_capacity=capacity;
    }
    memcpy(input->paste_text+input->paste_length,s,n);input->paste_length+=n;
    input->paste_text[input->paste_length]=0;return true;
}
/* A raw C1 paste or capture marker must not match a continuation byte of literal
 * UTF-8 clipboard text (for example U+009B followed by "201~"). The previous
 * bytes may already be in paste_tail when a read divided the code point. */
static bool paste_c1_boundary(const Input *input,const unsigned char *s,size_t at) {
    /* All supported C1 markers continue with ASCII. Keep a trailing 0x9b
       pending until the next read. A marker following broken UTF-8 must
       still close the paste so the rejection cannot swallow later keys. */
    if(at+1==input->length)return true;
    if(s[at+1]>=0x80)return false;
    unsigned char scalar[4];
    scalar[3]=s[at];
    for(size_t back=1;back<=3;back++) {
        unsigned char c;
        if(at>=back)c=s[at-back];
        else {
            if(back-at>input->paste_tail_length)return true;
            c=input->paste_tail[input->paste_tail_length-(back-at)];
        }
        scalar[3-back]=c;
        if(c>=0x80 && c<0xc0)continue;
        bool invalid;
        return character_length(scalar+3-back,back+1,&invalid)!=back+1 || invalid;
    }
    return true;
}
static void finish_paste(Input *input,InputEvent *event,bool cancel) {
    input->paste=input->capture=false;event->paste_end=true;
    if(cancel){event->type=EVENT_NOTICE;event->notice="Paste cancelled";}
    else if(input->paste_rejected) {
        event->type=EVENT_NOTICE;event->notice="Paste cancelled: payload exceeds the protocol limit or memory is exhausted";
    } else if(!utf8_valid(input->paste_text?input->paste_text:"",input->paste_length)) {
        event->type=EVENT_NOTICE;event->notice="Paste cancelled: clipboard text must be UTF-8 without NUL bytes";
    } else {
        event->type=EVENT_REQUEST;event->request=request_new("terminal_paste");
        json_object_object_add(event->request,"text",json_object_new_string_len(input->paste_text?input->paste_text:"",(int)input->paste_length));
    }
    input->paste_length=input->paste_encoded=input->paste_tail_length=0;input->paste_rejected=false;
    if(input->paste_capacity>65536) {
        free(input->paste_text);input->paste_text=NULL;input->paste_capacity=0;
    }
}
static bool sequence_number(const char **cursor,unsigned *value);
static bool sgr_mouse(const char *seq,InputEvent *event) {
    const char *at=seq+1;unsigned button,x,y;
    if(!sequence_number(&at,&button) || *at++!=';' ||
       !sequence_number(&at,&x) || *at++!=';' ||
       !sequence_number(&at,&y) || (*at!='M' && *at!='m') || at[1] ||
       !x || !y || x>INT_MAX || y>INT_MAX)return false;
    if(event) {
        event->type=EVENT_MOUSE;event->button=button;
        event->x=(int)x-1;event->y=(int)y-1;event->release=*at=='m';
    }
    return true;
}
/* Literal capture is explicit: a fast typist and an unbracketed paste can send
 * identical bytes, so timing heuristics cannot safely distinguish them. F8
 * opens/closes capture and C-g cancels; everything else is collected without
 * dispatching editor commands. Bracketed sub-pastes remain completely literal.
 * Recognized mouse, modifier and key-release reports are ignored outside their
 * brackets. Extended encodings of F8/C-g keep their capture controls. */
static bool capture_event(Input *input,InputEvent *event) {
    const unsigned char *s=input->bytes+input->start;size_t n=input->length;
    size_t take=0;
    while(take<n && s[take]!=27 && s[take]!=7 &&
          (s[take]!=0x9b || !paste_c1_boundary(input,s,take)))take++;
    if(take){if(!append_paste(input,s,take))input->paste_rejected=true;consume(input,take);return false;}
    if(s[0]==7){consume(input,1);finish_paste(input,event,true);return true;}
    /* Both forms of CSI can start capture. Accept both forms inside it,
       including a bracketed sub-paste containing literal C-g and F8. */
    if(n==1)return false;
    size_t prefix=s[0]==0x9b?1:s[1]=='['?2:0;
    if(n==prefix)return false;
    if(prefix && s[prefix]=='M') {
        /* Never discard a NUL, C-g or a new escape as an X10 coordinate. */
        size_t i=prefix+1;
        while(i<n && i<prefix+4 && s[i]>=(i==prefix+1?32:33))i++;
        if(i==prefix+4){consume(input,i);return false;}
        if(i==n)return false;
    }
    if(prefix && (s[prefix]=='<' || (s[prefix]>='0' && s[prefix]<='9'))) {
        size_t end=prefix;
        while(end<n && end<CPYMACS_INPUT_SEQUENCE_MAX && s[end]>=0x20 && s[end]<0x40)end++;
        if(end==n && end<CPYMACS_INPUT_SEQUENCE_MAX)return false;
        if(end<CPYMACS_INPUT_SEQUENCE_MAX && s[end]>=0x40 && s[end]<=0x7e) {
            char seq[CPYMACS_INPUT_SEQUENCE_MAX+1];size_t length=end-prefix+1;
            memcpy(seq,s+prefix,length);seq[length]=0;
            if(!strcmp(seq,"200~") || !strcmp(seq,"201~")) {
                input->paste=!strcmp(seq,"200~");consume(input,end+1);return false;
            }
            if(seq[0]=='<' && sgr_mouse(seq,NULL)){consume(input,end+1);return false;}
            InputEvent decoded={.type=EVENT_KEY};int extended=extended_sequence(seq,&decoded);
            if(!extended)sequence_key(seq,decoded.key);
            bool finish=decoded.type==EVENT_KEY && !strcmp(decoded.key,"<f8>");
            bool cancel=decoded.type==EVENT_KEY && !strcmp(decoded.key,"C-g");
            if(decoded.request)json_object_put(decoded.request);
            if(extended==2 || finish || cancel) {
                consume(input,end+1);
                if(finish || cancel){finish_paste(input,event,cancel);return true;}
                return false;
            }
            /* Other sequences are clipboard contents, not editor commands. */
            if(!append_paste(input,s,end+1))input->paste_rejected=true;
            consume(input,end+1);return false;
        }
    }
    if(!append_paste(input,s,1))input->paste_rejected=true;consume(input,1);return false;
}
/* Reports are asynchronous terminal metadata, never editor key presses. In
 * particular, dispatching an unknown report would cancel C-x and allow its
 * suffix (o, 0, 1, ...) to be inserted as ordinary text. */
static bool terminal_report(const char *seq) {
    size_t n=strlen(seq);if(n<2)return false;
    char final=seq[n-1];
    if(final=='c' || final=='n' || final=='t' || final=='R')return true;
    if(final=='y' && n>2 && seq[n-2]=='$')return true;
    return final=='u' && seq[0]=='?';
}
static void sequence_key(const char *seq,char *key) {
    const char *mapped=NULL;
    if(!strcmp(seq,"A"))mapped="<up>";else if(!strcmp(seq,"B"))mapped="<down>";
    else if(!strcmp(seq,"C"))mapped="<right>";else if(!strcmp(seq,"D"))mapped="<left>";
    else if(!strcmp(seq,"H"))mapped="<home>";else if(!strcmp(seq,"F"))mapped="<end>";
    else if(!strcmp(seq,"P")||!strcmp(seq,"[A"))mapped="<f1>";
    else if(!strcmp(seq,"Q")||!strcmp(seq,"[B"))mapped="<f2>";
    else if(!strcmp(seq,"R")||!strcmp(seq,"[C"))mapped="<f3>";
    else if(!strcmp(seq,"S")||!strcmp(seq,"[D"))mapped="<f4>";
    else if(!strcmp(seq,"[E"))mapped="<f5>";
    else if(!strcmp(seq,"Z"))mapped="<backtab>";
    unsigned code=0,modifier=1;char final=0;
    if(!mapped) {
        const char *p=seq;
        if(sequence_number(&p,&code)) {
            bool valid=true;
            if(*p==';'){p++;valid=sequence_number(&p,&modifier);}
            if(valid && modifier && modifier<=256 && !((modifier-1)&(8u|16u)) && *p && !p[1])final=*p;
        }
        if(final=='~') {
            switch(code) {
            case 1:case 7:mapped="<home>";break;case 4:case 8:mapped="<end>";break;
            case 2:mapped=modifier==2?"C-y":"<insert>";break;
            case 3:mapped=modifier==5?"M-d":modifier==2?"C-w":"<delete>";break;
            case 5:mapped="<prior>";break;case 6:mapped="<next>";break;
            case 11:mapped="<f1>";break;case 12:mapped="<f2>";break;
            case 13:mapped="<f3>";break;case 14:mapped="<f4>";break;
            case 15:mapped="<f5>";break;case 17:mapped="<f6>";break;
            case 18:mapped="<f7>";break;case 19:mapped="<f8>";break;
            case 20:mapped="<f9>";break;case 21:mapped="<f10>";break;
            case 23:mapped="<f11>";break;case 24:mapped="<f12>";break;
            default:break;
            }
        } else if(code==1) {
            bool word=modifier==3 || modifier==5 || modifier==7;
            switch(final) {
            case 'A':mapped=modifier==3?"M-<up>":"<up>";break;
            case 'B':mapped=modifier==3?"M-<down>":"<down>";break;
            case 'C':mapped=word?"M-f":"<right>";break;
            case 'D':mapped=word?"M-b":"<left>";break;
            case 'H':mapped=word?"M-<":"<home>";break;
            case 'F':mapped=word?"M->":"<end>";break;
            case 'P':mapped="<f1>";break;case 'Q':mapped="<f2>";break;case 'S':mapped="<f4>";break;
            default:break;
            }
        }
    }
    snprintf(key,80,"%s",mapped?mapped:"<unknown>");
}
static bool sequence_number(const char **cursor,unsigned *value) {
    const char *p=*cursor;unsigned n=0;
    if(*p<'0' || *p>'9')return false;
    do {
        unsigned digit=(unsigned)(*p-'0');
        if(n>(UINT_MAX-digit)/10)return false;
        n=n*10+digit;p++;
    }while(*p>='0' && *p<='9');
    *cursor=p;*value=n;return true;
}
static bool unicode_scalar(unsigned value) {
    return value<=0x10ffff && (value<0xd800 || value>0xdfff);
}
static void scalar_key(unsigned code,char *key) {
    size_t n=0;
    if(code<0x80)key[n++]=(char)code;
    else if(code<0x800){key[n++]=(char)(0xc0|(code>>6));key[n++]=(char)(0x80|(code&63));}
    else if(code<0x10000){key[n++]=(char)(0xe0|(code>>12));key[n++]=(char)(0x80|((code>>6)&63));key[n++]=(char)(0x80|(code&63));}
    else{key[n++]=(char)(0xf0|(code>>18));key[n++]=(char)(0x80|((code>>12)&63));key[n++]=(char)(0x80|((code>>6)&63));key[n++]=(char)(0x80|(code&63));}
    key[n]=0;
}
static void modified_character(unsigned code,unsigned modifier,char *key) {
    unsigned bits=modifier-1;char base[80];
    /* Lock state is metadata; unsupported Super/Hyper must not insert text. */
    if((bits&(8u|16u)) || (code>=128 && code<160) || (code>=57344 && code<=63743)){strcpy(key,"<unknown>");return;}
    bool control=(bits&4)!=0,meta=(bits&(2u|32u))!=0;
    if(control) {
        if(code>='a' && code<='z')code-='a'-1;
        else if(code>='A' && code<='Z')code-='A'-1;
        else if(code==' ' || code=='@' || code=='2')code=0;
        else if(code=='[' || code=='3')code=27;
        else if(code=='\\' || code=='4')code=28;
        else if(code==']' || code=='5')code=29;
        else if(code=='^' || code=='~' || code=='6')code=30;
        else if(code=='_' || code=='/' || code=='7')code=31;
        else if(code=='?' || code=='8')code=127;
        else if(code>=32 && code!=127) {
            char character[8];scalar_key(code,character);
            snprintf(key,80,"%sC-%s",meta?"M-":"",character);return;
        }
    }else if((bits&1) && code>='a' && code<='z')code-='a'-'A';
    if(code==27)strcpy(base,"ESC");
    else if(code==9 && (bits&1) && !control)strcpy(base,"<backtab>");
    else if(code<128)base_key((int)code,base);
    else scalar_key(code,base);
    snprintf(key,80,"%s%.75s",meta?"M-":"",base);
}
/* CSI-u and xterm modifyOtherKeys can encode the same C-x as the legacy byte
 * 0x18. Treating them as unknown dropped that prefix and inserted o/0/1.
 * Kitty release/modifier-only reports are not key presses and must not cancel
 * a prefix (or execute its command twice). Do not enable a terminal protocol;
 * decode these forms when an existing terminal/multiplexer already sends them.
 * References: sw.kovidgoyal.net/kitty/keyboard-protocol/ and
 * invisible-island.net/xterm/ctlseqs/ctlseqs.html .
 * Return 0 for another/invalid sequence, 1 for an event, 2 for ignored reports. */
static int extended_sequence(const char *seq,InputEvent *event) {
    size_t length=strlen(seq);if(!length)return 0;
    char final=seq[length-1];bool unicode=final=='u';
    bool xterm=final=='~' && !strncmp(seq,"27;",3);
    if(!unicode && !xterm && !strchr(seq,':'))return 0;
    const char *p=seq;unsigned code,shifted=0,layout=0,modifier=1,type=1,text[32];size_t texts=0;
    if(!sequence_number(&p,&code))return 0;
    if(unicode && *p==':') {
        p++;if(*p>='0' && *p<='9' && !sequence_number(&p,&shifted))return 0;
        if(*p==':'){p++;if(!sequence_number(&p,&layout))return 0;}
        if(!unicode_scalar(shifted) || !unicode_scalar(layout))return 0;
    }
    if(*p==';') {
        p++;if(*p>='0' && *p<='9' && !sequence_number(&p,&modifier))return 0;
        if(*p==':'){p++;if(xterm || !sequence_number(&p,&type))return 0;}
    }
    if(*p==';' && (unicode || xterm)) {
        p++;
        do {
            if(texts==sizeof text/sizeof *text || !sequence_number(&p,&text[texts]) || !unicode_scalar(text[texts]))return 0;
            if(unicode && (text[texts]<32 || (text[texts]>=127 && text[texts]<160)))return 0;
            texts++;
            if(*p!=':' || xterm)break;p++;
        }while(true);
    }
    if(*p!=final || p[1] || !modifier || modifier>256 || type<1 || type>3)return 0;
    if(xterm){if(texts!=1)return 0;code=text[0];texts=0;}
    if((unicode || xterm) && !unicode_scalar(code))return 0;
    if(type==3 || (unicode && ((code>=57358 && code<=57360) ||
                              (code>=57441 && code<=57454))))return 2;
    if((modifier-1)&(8u|16u)){strcpy(event->key,"<unknown>");return 1;}
    if(!unicode && !xterm) {
        char normal[48];snprintf(normal,sizeof normal,"%u;%u%c",code,((modifier-1)&63)+1,final);
        sequence_key(normal,event->key);return 1;
    }
    if(texts && !((modifier-1)&62)) {
        /* Associated IME text can contain more than one Unicode scalar. Keep
           it as ordered key events, including user bindings and macro hooks. */
        json_object *keys=json_object_new_array();
        for(size_t i=0;i<texts;i++){char key[8];scalar_key(text[i],key);json_object_array_add(keys,json_object_new_string(key));}
        event->type=EVENT_REQUEST;event->request=request_new("keys");
        json_object_object_add(event->request,"keys",keys);return 1;
    }
    if((modifier-1)&4){if(layout)code=layout;}
    else if(((modifier-1)&1) && shifted)code=shifted;
    modified_character(code,modifier,event->key);return 1;
}
/* ESC ]/P/_ can also name a user-bound Meta key. Recognize actual terminal
 * response headers before entering string mode, rather than swallowing every
 * character typed after those Meta bindings. -1 means a fragmented header. */
static int terminal_string_prefix(const unsigned char *s,size_t n) {
    if(s[1]!=']' && s[1]!='P' && s[1]!='_')return 0;
    if(n<3)return -1;
    if(s[1]==']') {
        if(s[2]=='l' || s[2]=='L')return 1; /* Window/icon title response. */
        size_t at=2;
        while(at<n && at<CPYMACS_INPUT_SEQUENCE_MAX && s[at]>='0' && s[at]<='9')at++;
        if(at==2)return 0;
        if(at==CPYMACS_INPUT_SEQUENCE_MAX)return 1;
        if(at==n)return -1;
        return s[at]==';';
    }
    if(s[1]=='_')return s[2]=='G'; /* Kitty graphics reply. */
    size_t at=2;
    while(at<n && at<CPYMACS_INPUT_SEQUENCE_MAX && s[at]>=0x30 && s[at]<=0x3f)at++;
    while(at<n && at<CPYMACS_INPUT_SEQUENCE_MAX && s[at]>=0x20 && s[at]<=0x2f)at++;
    if(at==CPYMACS_INPUT_SEQUENCE_MAX)return 1;
    if(at==n)return -1;
    return at>2 && (s[at]=='r' || s[at]=='|' || s[at]=='~');
}
static bool next_event(Input *input,InputEvent *event) {
    memset(event,0,sizeof *event);
    for(;;) {
        if(!input->length || !input->bytes)return false;
        const unsigned char *s=input->bytes+input->start;size_t n=input->length;
        if(input->control_string) {
            /* Drain OSC/DCS/APC incrementally, without retaining an
               unbounded response or ever treating its payload as text. A
               split ST must remain intact across reads. C-g/CAN/SUB allow
               immediate recovery from an unterminated response. */
            size_t take=0;
            while(take<n) {
                unsigned char c=s[take];
                if(c>=0x80 && c<0xc0 && input->control_utf8_left){input->control_utf8_left--;take++;continue;}
                input->control_utf8_left=0;
                if(c>=0xc2 && c<=0xf4) {
                    input->control_utf8_left=(unsigned char)(c<0xe0?1:c<0xf0?2:3);take++;continue;
                }
                if(s[take]==27) {
                    if(take+1==n)break;
                    if(s[take+1]=='\\'){take+=2;input->control_string=0;break;}
                }
                if(s[take]==0x9c){take++;input->control_string=0;break;}
                if(s[take]==7 && input->control_string==']'){
                    take++;input->control_string=0;break;
                }
                if(s[take]==7 || s[take]==24 || s[take]==26){input->control_string=0;break;}
                take++;
            }
            consume(input,take);
            if(input->control_string)return false;
            continue;
        }
        if(input->discard_sequence) {
            size_t take=0;while(take<n && s[take]>=0x20 && s[take]<0x40)take++;
            if(take<n) {
                /* A fresh ESC or C0 control cancels an unfinished sequence.
                   Leave that byte for the ordinary decoder so C-g and a new
                   C-x prefix work immediately, even after malformed input. */
                if(s[take]>=0x40 && s[take]<=0x7e)take++;
                input->discard_sequence=false;
            }
            consume(input,take);continue;
        }
        if(input->paste) {
            const unsigned char *end=memmem(s,n,"\033[201~",6);
            const unsigned char *end8=NULL,*candidate=s;size_t remaining=n;
            while((end8=memmem(candidate,remaining,"\233201~",5))!=NULL) {
                if(paste_c1_boundary(input,s,(size_t)(end8-s)))break;
                candidate=end8+1;remaining=n-(size_t)(candidate-s);
            }
            size_t end_width=6;
            if(end8 && (!end || end8<end)){end=end8;end_width=5;}
            size_t take=end?(size_t)(end-s):n>5?n-5:0;
            if(!take && !end)return false;
            if(!append_paste(input,s,take)){input->paste_rejected=true;}
            consume(input,take+(end?end_width:0));
            if(!end)continue;
            input->paste=false;
            if(input->capture)continue;
            finish_paste(input,event,false);return true;
        }
        if(input->capture) {
            size_t before=input->length;
            if(capture_event(input,event))return true;
            if(before==input->length)return false;
            continue;
        }
        event->type=EVENT_KEY;
        /* C1 controls can arrive as raw 8-bit terminal protocol bytes. They
           are not UTF-8 text, and dropping just their introducer would insert
           the report's printable suffix. Decode them at byte boundaries only:
           the two-byte UTF-8 spellings of U+0080..U+009F remain text/control
           input and must never cause neighboring printable text to be lost. */
        if(s[0]==0x90 || s[0]==0x98 || s[0]==0x9d || s[0]==0x9e || s[0]==0x9f) {
            input->control_string=(unsigned char)(s[0]-0x40);input->control_utf8_left=0;consume(input,1);continue;
        }
        if(s[0]==0x9c){consume(input,1);continue;}
        bool csi8=s[0]==0x9b,ss3_8=s[0]==0x8f;
        if(s[0]==27 || csi8 || ss3_8) {
            size_t prefix=csi8 || ss3_8?1:2;
            if(n==1 && prefix==2) {
                int64_t now=milliseconds();if(!input->escape_since)input->escape_since=now;
                if(now-input->escape_since<input->escape_timeout)return false;
                consume(input,1);strcpy(event->key,"ESC");return true;
            }
            int string_prefix=prefix==2?terminal_string_prefix(s,n):0;
            if(string_prefix) {
                /* Retain isolated Meta bindings. Once payload follows a
                   string introducer, it belongs to that terminal response. */
                if(string_prefix<0) {
                    if(n>2){input->escape_since=0;return false;}
                    int64_t now=milliseconds();if(!input->escape_since)input->escape_since=now;
                    if(now-input->escape_since<input->escape_timeout)return false;
                } else {input->control_string=s[1];input->control_utf8_left=0;consume(input,2);continue;}
            }
            if(csi8 || ss3_8 || s[1]=='[' || s[1]=='O') {
                /* A lone ESC is ambiguous only until its introducer arrives.
                   Leaving that expired timer active makes poll spin at 100%
                   CPU while a slow SSH packet finishes the sequence. */
                input->escape_since=0;
                bool csi=csi8 || (prefix==2 && s[1]=='[');
                size_t end=prefix;
                if(n>prefix && csi && s[prefix]=='[')end++;
                while(end<n && end<CPYMACS_INPUT_SEQUENCE_MAX && s[end]>=0x20 && s[end]<0x40)end++;
                if(end==n)return false;
                if(end==CPYMACS_INPUT_SEQUENCE_MAX){consume(input,end);input->discard_sequence=true;event->type=EVENT_NOTICE;event->notice="Overlong terminal sequence discarded";return true;}
                if(s[end]<0x40 || s[end]>0x7e){consume(input,end);event->type=EVENT_NOTICE;event->notice="Malformed terminal sequence discarded";return true;}
                if(csi && s[prefix]=='M' && end==prefix) {
                    if(n<prefix+4)return false;
                    if(s[prefix+1]<32 || s[prefix+2]<33 || s[prefix+3]<33){consume(input,prefix+4);event->type=EVENT_NOTICE;event->notice="Malformed terminal mouse report discarded";return true;}
                    event->type=EVENT_MOUSE;event->button=(unsigned)s[prefix+1]-32;
                    event->x=(int)s[prefix+2]-33;event->y=(int)s[prefix+3]-33;
                    event->release=(event->button&3)==3;consume(input,prefix+4);return true;
                }
                char seq[CPYMACS_INPUT_SEQUENCE_MAX+1];size_t length=end-prefix+1;memcpy(seq,s+prefix,length);seq[length]=0;consume(input,end+1);
                if(csi && (!strcmp(seq,"200~") || !strcmp(seq,"19~"))) {
                    input->capture=!strcmp(seq,"19~");input->paste=!input->capture;
                    input->paste_length=input->paste_encoded=input->paste_tail_length=0;input->paste_rejected=false;
                    event->type=EVENT_PASTE_START;event->paste_manual=input->capture;return true;
                }
                if(csi && seq[0]=='<' && sgr_mouse(seq,event))return true;
                /* Focus reports and a stray paste closer are not key presses. */
                if(csi && (!strcmp(seq,"I")||!strcmp(seq,"O")||!strcmp(seq,"201~")||terminal_report(seq)))continue;
                int extended=csi?extended_sequence(seq,event):0;
                if(extended==2)continue;
                if(!extended)sequence_key(seq,event->key);
                if(event->type==EVENT_KEY && !strcmp(event->key,"<f8>")) {
                    input->capture=true;input->paste=false;
                    input->paste_length=input->paste_encoded=input->paste_tail_length=0;input->paste_rejected=false;
                    event->type=EVENT_PASTE_START;event->paste_manual=true;
                }
                /* A report with no supported key mapping is not a key press.
                   Sending a synthetic <unknown> would cancel a pending C-x
                   and insert the user's following o/0/1 as ordinary text. */
                if(event->type==EVENT_KEY && !strcmp(event->key,"<unknown>")) {
                    event->type=EVENT_NOTICE;event->notice="Unsupported terminal sequence ignored";
                }
                return true;
            }
            if(s[1]==27){consume(input,1);strcpy(event->key,"ESC");return true;}
            input->escape_since=0;
            bool invalid=false;size_t length=character_length(s+1,n-1,&invalid);
            if(!length)return false;
            if(invalid){consume(input,length+1);event->type=EVENT_NOTICE;event->notice="Invalid UTF-8 input discarded; select UTF-8 in the terminal";return true;}
            if(length==2 && s[1]==0xc2 && s[2]>=0x80 && s[2]<0xa0) {
                consume(input,length+1);event->type=EVENT_NOTICE;event->notice="Control character input discarded; use paste for literal text";return true;
            }
            char base[80];if(length==1)base_key(s[1],base);else{memcpy(base,s+1,length);base[length]=0;}
            snprintf(event->key,sizeof event->key,"M-%.70s",base);consume(input,length+1);return true;
        }
        bool invalid=false;size_t length=character_length(s,n,&invalid);if(!length)return false;
        if(invalid){consume(input,length);event->type=EVENT_NOTICE;event->notice="Invalid UTF-8 input discarded; select UTF-8 in the terminal";return true;}
        if(length==2 && s[0]==0xc2 && s[1]>=0x80 && s[1]<0xa0) {
            consume(input,length);event->type=EVENT_NOTICE;event->notice="Control character input discarded; use paste for literal text";return true;
        }
        if(length==1)base_key(s[0],event->key);else{memcpy(event->key,s,length);event->key[length]=0;}
        consume(input,length);return true;
    }
}
static json_object *send_request(Terminal *terminal,json_object *request) {
    json_set_int(request,"rows",terminal->rows);json_set_int(request,"cols",terminal->cols);
    json_object *response=connection_request(terminal->connection,request);
    if(!response)terminal->failure_errno=errno;
    json_object_put(request);
    if(!response){terminal->failed=!stopping;terminal->done=true;return NULL;}
    json_object *state=json_field(response,"state");
    if(state) {
        if(terminal->state)json_object_put(terminal->state);
        terminal->state=json_object_get(state);terminal->changed=true;
        if(jbool(state,"quit",false)||jbool(state,"detach",false))terminal->done=true;
    }
    if(!jbool(response,"ok",false)) {
        snprintf(terminal->notice,sizeof terminal->notice,"%s",json_string(response,"error","Request failed"));terminal->changed=true;
    }
    return response;
}
static void issue(Terminal *terminal,json_object *request) {
    if(terminal->notice_presented){terminal->notice[0]=0;terminal->notice_presented=false;}
    json_object *response=send_request(terminal,request);if(response)json_object_put(response);
}
static bool coordinates(Terminal *terminal,int x,int y,int *index,int64_t *line,int64_t *column) {
    json_object *panes=json_field(terminal->state,"panes");
    for(size_t i=0;i<json_object_array_length(panes);i++) {
        json_object *p=json_object_array_get_idx(panes,i);int px=(int)json_int(p,"x",0),py=(int)json_int(p,"y",0);
        int w=(int)json_int(p,"width",0),h=(int)json_int(p,"height",0),gutter=(int)json_int(p,"gutter",0);
        int modeline=jbool(p,"modeline_visible",true)?1:0;
        int separator=(int)json_int(p,"separator_width",0);
        if(x<px || x>=px+w-separator || y<py || y>=py+h-modeline)continue;
        *index=(int)json_int(p,"index",0);*line=json_int(p,"top",0)+y-py;
        int col=x-px-gutter;if(col<0)col=0;*column=json_int(p,"left",0)+col;return true;
    }
    return false;
}
static json_object *position_request(const char *op,int pane,int64_t line,int64_t column) {
    json_object *r=request_new(op);json_set_int(r,"pane",pane);json_set_int(r,"line",line);json_set_int(r,"column",column);return r;
}
static void menu_action(Terminal *terminal,int index) {
    terminal->menu=false;terminal->changed=true;
    if(index<0 || index>=MENU_ROWS)return;
    terminal->notice[0]=0;terminal->notice_presented=false;
    if(index==2) {
        if(!terminal->clipboard || !json_object_get_string_len(terminal->clipboard)) {
            snprintf(terminal->notice,sizeof terminal->notice,"Editor clipboard is empty; system clipboard uses --tui-mouse=terminal");return;
        }
        json_object *request=request_new("clipboard_paste");
        json_object_object_add(request,"text",json_object_get(terminal->clipboard));issue(terminal,request);return;
    }
    json_object *response=send_request(terminal,request_new(index==0?"clipboard_copy":"clipboard_cut"));
    json_object *text=json_field(response,"result");
    if(response && jbool(response,"ok",false) && text && json_object_is_type(text,json_type_string) && json_object_get_string_len(text)>0) {
        /* Retain the already-decoded result: a successful Cut cannot lose its
           clipboard text to an unnecessary second allocation. */
        if(terminal->clipboard)json_object_put(terminal->clipboard);
        terminal->clipboard=json_object_get(text);
    }
    if(response)json_object_put(response);
}
static void mouse_event(Terminal *terminal,const InputEvent *event) {
    unsigned button=event->button&3;bool motion=(event->button&32)!=0;
    bool shift=(event->button&4)!=0,copy=(event->button&16)!=0;
    int pane=0;int64_t line=0,column=0;
    bool inside=coordinates(terminal,event->x,event->y,&pane,&line,&column);
    if(event->button&128)return; /* Extra side buttons are not left clicks. */
    if(event->button&64) {
        if(event->release || button>1)return; /* Horizontal wheel is not vertical scrolling. */
        json_object *r=request_new("command");json_set_string(r,"name",button==0?"scroll-down-command":"scroll-up-command");json_set_int(r,"count",3);issue(terminal,r);return;
    }
    if(terminal->menu && !event->release && !motion) {
        int index=event->x>=terminal->menu_x && event->x<terminal->menu_x+MENU_WIDTH ? event->y-terminal->menu_y : -1;
        terminal->menu=false;terminal->changed=true;
        if(button==0 && index>=0 && index<MENU_ROWS){menu_action(terminal,index);return;}
    }
    if(event->release) {
        if(terminal->drag_pending) {
            terminal->notice[0]=0;
            if(inside) {
                json_object *r=position_request(terminal->dragging?"drag":"click",pane,line,column);
                if(terminal->dragging) {
                    json_set_int(r,"source_pane",terminal->source_pane);json_set_int(r,"start",terminal->drag_start);json_set_int(r,"end",terminal->drag_end);json_set_int(r,"revision",terminal->drag_revision);
                    json_object_object_add(r,"copy",json_object_new_boolean(copy));
                }
                issue(terminal,r);
            }
            terminal->changed=true;
        } else if(terminal->selecting && inside && pane==terminal->source_pane && (event->x!=terminal->mouse_x || event->y!=terminal->mouse_y)) {
            json_object *r=position_request("click",pane,line,column);json_object_object_add(r,"extend",json_object_new_boolean(true));issue(terminal,r);
        }
        terminal->selecting=terminal->drag_pending=terminal->dragging=false;return;
    }
    if(motion) {
        if(terminal->menu) {
            int index=event->x>=terminal->menu_x && event->x<terminal->menu_x+MENU_WIDTH ? event->y-terminal->menu_y : -1;
            if(index>=0 && index<MENU_ROWS && index!=terminal->menu_hover) {
                terminal->menu_hover=index;terminal->changed=true;
            }
            return;
        }
        if(event->x==terminal->mouse_x && event->y==terminal->mouse_y)return;
        terminal->mouse_x=event->x;terminal->mouse_y=event->y;
        if(terminal->drag_pending) {
            terminal->dragging=true;terminal->changed=true;
            snprintf(terminal->notice,sizeof terminal->notice,"Drag selection: release to move, hold Ctrl to copy");
        } else if(terminal->selecting && inside && pane==terminal->source_pane) {
            json_object *r=position_request("click",pane,line,column);json_object_object_add(r,"extend",json_object_new_boolean(true));issue(terminal,r);
        }
        return;
    }
    if(button==2) {
        terminal->selecting=terminal->drag_pending=terminal->dragging=false;
        if(inside) {
            json_object *request=position_request("hit_test",pane,line,column);
            json_object_object_add(request,"no_snapshot",json_object_new_boolean(true));
            json_object *answer=send_request(terminal,request);
            bool ok=answer && jbool(answer,"ok",false);
            bool selected=ok && jbool(json_field(answer,"result"),"selected",false);
            if(answer)json_object_put(answer);
            if(!ok || terminal->done)return;
            /* A context menu inside the selection keeps it for Copy/Cut.
               Elsewhere it opens at the clicked insertion position for Paste. */
            if(!selected)issue(terminal,position_request("click",pane,line,column));
            if(terminal->done)return;
        }
        terminal->menu=true;terminal->menu_hover=0;terminal->menu_x=event->x;terminal->menu_y=event->y;
        if(terminal->menu_x>terminal->cols-MENU_WIDTH)terminal->menu_x=terminal->cols-MENU_WIDTH;
        if(terminal->menu_x<0)terminal->menu_x=0;
        if(terminal->menu_y>terminal->rows-MENU_ROWS)terminal->menu_y=terminal->rows-MENU_ROWS;
        if(terminal->menu_y<0)terminal->menu_y=0;
        terminal->changed=true;return;
    }
    if(button==1) {
        if(!inside)return;
        terminal->selecting=terminal->drag_pending=terminal->dragging=false;
        json_object *request=position_request("click",pane,line,column);
        json_object *answer=send_request(terminal,request);
        bool ok=answer && jbool(answer,"ok",false);
        if(answer)json_object_put(answer);
        if(ok && !terminal->done)menu_action(terminal,2);
        return;
    }
    if(button!=0 || !inside)return;
    terminal->start_x=terminal->mouse_x=event->x;terminal->start_y=terminal->mouse_y=event->y;
    if(!shift) {
        json_object *r=position_request("hit_test",pane,line,column);json_object_object_add(r,"no_snapshot",json_object_new_boolean(true));
        json_object *answer=send_request(terminal,r),*hit=json_field(answer,"result");
        if(answer && jbool(answer,"ok",false) && jbool(hit,"selected",false)) {
            terminal->drag_pending=true;terminal->dragging=false;terminal->source_pane=pane;
            terminal->drag_start=json_int(hit,"start",0);terminal->drag_end=json_int(hit,"end",0);terminal->drag_revision=json_int(hit,"revision",0);
            json_object_put(answer);return;
        }
        if(answer)json_object_put(answer);if(terminal->done)return;
    }
    json_object *r=position_request("click",pane,line,column);json_object_object_add(r,"extend",json_object_new_boolean(shift));issue(terminal,r);terminal->selecting=true;terminal->source_pane=pane;
}
static void flush_keys(Terminal *terminal,json_object **keys) {
    if(!*keys)return;
    json_object *request=request_new("keys");json_object_object_add(request,"keys",*keys);*keys=NULL;issue(terminal,request);
}
static void dispatch(Terminal *terminal,InputEvent *event,json_object **keys) {
    if(event->type==EVENT_PASTE_START) {
        flush_keys(terminal,keys);if(terminal->done)return;
        terminal->paste_active=true;terminal->paste_state=json_int(terminal->state,"state_id",-1);
        terminal->menu=terminal->selecting=terminal->drag_pending=terminal->dragging=false;
        if(terminal->editor_mouse){fputs("\033[?1002l\033[?1006l",stdout);fflush(stdout);}
        terminal->notice_presented=false;
        snprintf(terminal->notice,sizeof terminal->notice,"%s",event->paste_manual?
            "Paste capture: paste text, then F8 to insert; C-g cancels":"Receiving paste...");
        terminal->changed=true;return;
    }
    if(event->paste_end && terminal->paste_active) {
        if(event->request) {
            json_set_int(event->request,"expected_state_id",terminal->paste_state);
            /* Use the existing raw insert operation, with the very same
               destination guard, on both private and shared backends. */
            const char *policy=getenv("CPYMACS_PASTE_EOL");
            if(policy && !strcmp(policy,"literal"))json_set_string(event->request,"op","insert");
            else if(policy && *policy && strcmp(policy,"target")) {
                json_object_put(event->request);event->request=NULL;event->type=EVENT_NOTICE;
                event->notice="Paste cancelled: CPYMACS_PASTE_EOL must be target or literal";
            }
        }
        terminal->paste_active=false;
        if(terminal->editor_mouse){fputs("\033[?1002h\033[?1006h",stdout);fflush(stdout);}
        /* A short paste can start and finish before its notice was painted. */
        terminal->notice[0]=0;terminal->notice_presented=false;terminal->changed=true;
    }
    if(event->type==EVENT_MOUSE && !terminal->editor_mouse)return;
    if(event->type==EVENT_KEY && terminal->drag_pending &&
       (!strcmp(event->key,"ESC") || !strcmp(event->key,"C-g"))) {
        flush_keys(terminal,keys);terminal->drag_pending=terminal->dragging=terminal->selecting=false;
        terminal->notice[0]=0;terminal->changed=true;
        if(!strcmp(event->key,"ESC"))return;
    }
    if(event->type==EVENT_KEY && !terminal->menu) {
        if(!*keys)*keys=json_object_new_array();json_object_array_add(*keys,json_object_new_string(event->key));return;
    }
    flush_keys(terminal,keys);if(terminal->done){if(event->request)json_object_put(event->request);return;}
    if(event->type==EVENT_REQUEST){terminal->menu=false;terminal->selecting=terminal->drag_pending=terminal->dragging=false;issue(terminal,event->request);}
    else if(event->type==EVENT_MOUSE)mouse_event(terminal,event);
    else if(event->type==EVENT_NOTICE){terminal->notice_presented=false;snprintf(terminal->notice,sizeof terminal->notice,"%s",event->notice);terminal->changed=true;}
    else {
        if(!strcmp(event->key,"<up>") || !strcmp(event->key,"<down>")){
            terminal->menu_hover=(terminal->menu_hover+(!strcmp(event->key,"<up>")?MENU_ROWS-1:1))%MENU_ROWS;
            terminal->changed=true;return;
        }
        terminal->menu=false;terminal->changed=true;
        if(!strcmp(event->key,"RET"))menu_action(terminal,terminal->menu_hover);
        else if(!strcmp(event->key,"c"))menu_action(terminal,0);
        else if(!strcmp(event->key,"x"))menu_action(terminal,1);
        else if(!strcmp(event->key,"v") || !strcmp(event->key,"p"))menu_action(terminal,2);
        else if(strcmp(event->key,"ESC") && strcmp(event->key,"C-g")) {
            json_object *r=request_new("key");json_set_string(r,"key",event->key);issue(terminal,r);
        }
    }
}
int tui_run(Connection *connection,const char *color_policy,const char *cursor_policy,const char *mouse_policy) {
    TermColors requested;
    if(!term_colors_parse(color_policy,&requested)) {
        fputs("cpymacs: --tui-colors must be auto, truecolor, 256, or mono\n",stderr);return 2;
    }
    if(cursor_policy && strcmp(cursor_policy,"block") && strcmp(cursor_policy,"terminal")) {
        fputs("cpymacs: --tui-cursor must be block or terminal\n",stderr);return 2;
    }
    if(mouse_policy && strcmp(mouse_policy,"terminal") && strcmp(mouse_policy,"editor")) {
        fputs("cpymacs: --tui-mouse must be terminal or editor\n",stderr);return 2;
    }
    bool editor_mouse=mouse_policy && !strcmp(mouse_policy,"editor");
    terminal_colors=term_colors_resolve(requested,getenv("TERM"),getenv("COLORTERM"));
    software_cursor=!cursor_policy || !strcmp(cursor_policy,"block");
    if(!isatty(STDIN_FILENO)||!isatty(STDOUT_FILENO)){fputs("cpymacs: terminal frontend needs a TTY; use --batch for JSON Lines\n",stderr);return 2;}
    if(tcgetattr(STDIN_FILENO,&saved_terminal)!=0)return 1;
    struct termios raw=saved_terminal;cfmakeraw(&raw);raw.c_cc[VMIN]=1;raw.c_cc[VTIME]=0;
    stopping=0;resized=1;
    struct sigaction handler={0};handler.sa_handler=stop;sigemptyset(&handler.sa_mask);
    if(sigaction(SIGTERM,&handler,NULL) || sigaction(SIGINT,&handler,NULL) ||
       sigaction(SIGHUP,&handler,NULL) || sigaction(SIGQUIT,&handler,NULL))return 1;
    handler.sa_handler=resize_terminal;
    if(sigaction(SIGWINCH,&handler,NULL) || atexit(restore)!=0)return 1;
    /* Preserve keystrokes that arrived while the backend was starting. */
    if(tcsetattr(STDIN_FILENO,TCSANOW,&raw)!=0)return 1;
    terminal_active=true;connection->interrupted=&stopping;
    fputs("\033[?1049h\033[?2004h\033[?1000l\033[?1002l\033[?1003l\033[?1006l",stdout);
    if(editor_mouse)fputs("\033[?1002h\033[?1006h",stdout);
    fputs("\033[?25l",stdout);fflush(stdout);
    Input input={.escape_timeout=250};const char *delay=getenv("CPYMACS_ESC_TIMEOUT_MS");
    if(delay){char *end=NULL;long value=strtol(delay,&end,10);if(end!=delay && !*end && value>=25 && value<=2000)input.escape_timeout=(int)value;}
    Terminal terminal={.connection=connection,.editor_mouse=editor_mouse};char *cache[200]={0};int oldrows=0,oldcols=0;
    int64_t next_poll=milliseconds()+250;
    InputEvent held={0};bool have_held=false;
    while(!stopping && !terminal.done) {
        /* A PTY can resize without delivering SIGWINCH (for example when the
           launcher did not make us its foreground process group). The cheap
           ioctl also covers that case; unchanged sizes do not contact backend. */
        struct winsize size={0};ioctl(STDOUT_FILENO,TIOCGWINSZ,&size);
        int rows=size.ws_row?size.ws_row:24,cols=size.ws_col?size.ws_col:80;
        if(rows<1)rows=1;if(rows>200)rows=200;if(cols<1)cols=1;if(cols>500)cols=500;
        if(resized || !terminal.state || rows!=terminal.rows || cols!=terminal.cols) {
            resized=0;terminal.rows=rows;terminal.cols=cols;
            terminal.menu=false;issue(&terminal,request_new("snapshot"));
            /* A private backend cannot receive other edits while bracketed
               input is being collected. A resize only changed the layout.
               Keep the strict guard for manual capture and shared sessions. */
            if(connection->child>0 && terminal.paste_active && input.paste && !input.capture && terminal.state)
                terminal.paste_state=json_int(terminal.state,"state_id",-1);
        }
        json_object *keys=NULL;InputEvent event;unsigned processed=0;
        while(processed<256 && !terminal.done) {
            if(have_held){event=held;have_held=false;}
            else if(!next_event(&input,&event))break;
            if(event.type==EVENT_MOUSE && (event.button&32)) {
                InputEvent next;unsigned coalesced=0;
                while(coalesced<256 && next_event(&input,&next)) {
                    if(next.type!=EVENT_MOUSE || !(next.button&32)) {held=next;have_held=true;break;}
                    event=next;coalesced++;
                }
            }
            dispatch(&terminal,&event,&keys);processed++;
        }
        flush_keys(&terminal,&keys);
        if(terminal.changed && terminal.state && !terminal.done) {
            draw_state(&terminal,cache,&oldrows,&oldcols);terminal.changed=false;terminal.notice_presented=*terminal.notice!=0;
        }
        if(terminal.done || stopping)break;
        if(processed==256)continue;
        int64_t now=milliseconds();int timeout=250;
        if(connection->child<=0) {
            if(now>=next_poll) {
                json_object *request=request_new("poll");json_set_int(request,"since",json_int(terminal.state,"state_id",-1));
                json_object *r=send_request(&terminal,request);if(r)json_object_put(r);next_poll=now+250;
                if(terminal.done)break;
                if(terminal.changed)continue;
            }
            timeout=(int)(next_poll-now);
        }
        if(input.escape_since) {
            int remaining=input.escape_timeout-(int)(now-input.escape_since);if(remaining<0)remaining=0;
            if(timeout<0 || remaining<timeout)timeout=remaining;
        }
        /* Private backends are never polled for updates. Observe hangup on
         * their socket while idle, before swallowing another terminal key. */
        struct pollfd fds[2]={{STDIN_FILENO,POLLIN,0},{connection->fd,0,0}};
        int ready=poll(fds,2,timeout);
        if(ready<0){if(errno==EINTR)continue;terminal.failed=true;break;}
        if(ready>0) {
            if(fds[1].revents&(POLLHUP|POLLERR|POLLNVAL)) {
                terminal.failed=!stopping;terminal.failure_errno=ECONNRESET;break;
            }
            if(fds[0].revents&POLLIN){if(!read_input(&input))break;}
            else if(fds[0].revents&(POLLHUP|POLLERR|POLLNVAL))break;
        }
    }
    connection->interrupted=NULL;
    restore();for(int i=0;i<200;i++)free(cache[i]);
    if(terminal.state)json_object_put(terminal.state);
    if(terminal.painted_panes)json_object_put(terminal.painted_panes);
    if(terminal.clipboard)json_object_put(terminal.clipboard);
    if(have_held && held.request)json_object_put(held.request);
    free(input.bytes);free(input.paste_text);
    if(terminal.failed)fprintf(stderr,"cpymacs: backend disconnected: %s\n",
                               terminal.failure_errno?strerror(terminal.failure_errno):"terminal poll failed");
    return terminal.failed?1:0;
}
