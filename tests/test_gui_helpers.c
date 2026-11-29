/* Only the operating-system boundary is substituted. Mouse/menu functions,
 * clipboard state machine, protocol client and editor backend remain production
 * code, so this test can run when the host forbids creating an X11 socket. */
#define XStoreName test_XStoreName
#define XSetSelectionOwner test_XSetSelectionOwner
#define XGetSelectionOwner test_XGetSelectionOwner
#define XConvertSelection test_XConvertSelection
#define XDeleteProperty test_XDeleteProperty
#define XGetWindowProperty test_XGetWindowProperty
#define XFree test_XFree
#define XLookupKeysym test_XLookupKeysym
#define XLookupString test_XLookupString
#define Xutf8LookupString test_Xutf8LookupString
#define main cpymacs_gui_main_for_helpers
#include "../src/gui_x11.c"
#undef main
#include <assert.h>

static Atom test_clipboard_atom;
static Window test_clipboard_owner,test_primary_owner;
static unsigned test_clipboard_sets,test_property_deletes,test_property_reads,test_conversions;
static Atom test_property_type;
static int test_property_format;
static const unsigned char *test_property_bytes;
static size_t test_property_length;
static unsigned long test_incr_size;
static const char *test_commit;

int test_XStoreName(Display *d,Window w,const char *name) {(void)d;(void)w;(void)name;return 1;}
int test_XSetSelectionOwner(Display *d,Atom selection,Window owner,Time time) {
    (void)d;(void)time;if(selection==test_clipboard_atom){test_clipboard_owner=owner;test_clipboard_sets++;}else test_primary_owner=owner;return 1;
}
Window test_XGetSelectionOwner(Display *d,Atom selection) {(void)d;return selection==test_clipboard_atom?test_clipboard_owner:test_primary_owner;}
int test_XConvertSelection(Display *d,Atom selection,Atom target,Atom property,Window requestor,Time time) {
    (void)d;(void)selection;(void)target;(void)property;(void)requestor;(void)time;test_conversions++;return 1;
}
int test_XDeleteProperty(Display *d,Window w,Atom property) {(void)d;(void)w;(void)property;test_property_deletes++;return 1;}
int test_XGetWindowProperty(Display *d,Window w,Atom property,long offset,long length,Bool del,Atom requested,
                           Atom *actual,int *format,unsigned long *count,unsigned long *after,unsigned char **data) {
    (void)d;(void)w;(void)property;(void)offset;(void)length;(void)requested;test_property_reads++;
    *actual=test_property_type;*format=test_property_format;*after=0;
    if(test_property_format==32){*count=1;*data=malloc(sizeof(unsigned long));assert(*data);memcpy(*data,&test_incr_size,sizeof test_incr_size);}
    else{*count=(unsigned long)test_property_length;*data=malloc(test_property_length+1);assert(*data);if(test_property_length)memcpy(*data,test_property_bytes,test_property_length);(*data)[test_property_length]=0;}
    if(del)test_property_deletes++;return Success;
}
int test_XFree(void *memory){free(memory);return 1;}
KeySym test_XLookupKeysym(XKeyEvent *event,int index){(void)index;return event->keycode;}
int test_XLookupString(XKeyEvent *event,char *buffer,int bytes,KeySym *symbol,XComposeStatus *status){
    (void)status;*symbol=event->keycode;if(bytes<1)return 0;buffer[0]=(char)event->keycode;return 1;
}
int test_Xutf8LookupString(XIC ic,XKeyPressedEvent *event,char *buffer,int bytes,KeySym *symbol,Status *status){
    (void)ic;(void)event;size_t n=test_commit?strlen(test_commit):0;*symbol=NoSymbol;
    if(n>(size_t)bytes){*status=XBufferOverflow;return (int)n;}
    memcpy(buffer,test_commit,n);*status=XLookupChars;return (int)n;
}

static json_object *test_call(Gui *g,const char *op,const char *field,const char *text) {
    json_object *request=request_new(op);if(field)json_set_string(request,field,text);
    json_object *response=send_request(g,request);assert(response&&jbool(response,"ok",false));return response;
}
static char *test_result(Gui *g,const char *op){
    json_object *response=test_call(g,op,NULL,NULL);char *result=strdup(json_object_get_string(json_field(response,"result")));assert(result);json_object_put(response);return result;
}
static void test_text_is(Gui *g,const char *expected){char *actual=test_result(g,"get_text");if(strcmp(actual,expected)){fprintf(stderr,"Expected [%s], received [%s]\n",expected,actual);abort();}free(actual);}
static void test_set_text(Gui *g,const char *text){json_object *response=test_call(g,"set_text","text",text);json_object_put(response);key_request(g,"C-g");key_request(g,"M-<");}
static void test_mouse_press(Gui *g,unsigned button,int x,int y){XButtonEvent event={0};event.button=button;event.x=x;event.y=y;button_press(g,&event);}
static void test_mouse_select(Gui *g,int first,int last){
    test_mouse_press(g,Button1,first*g->cell_width+1,g->line_height/2);
    XMotionEvent movement={0};movement.x=last*g->cell_width+1;movement.y=g->line_height/2;movement.state=Button1Mask;motion(g,&movement);
    XButtonEvent release={0};release.button=Button1;release.x=movement.x;release.y=movement.y;button_release(g,&release);
}
static void test_context(Gui *g,int column,int item){
    test_mouse_press(g,Button3,column*g->cell_width+1,g->line_height/2);assert(g->menu_open);
    test_mouse_press(g,Button1,g->menu_x+g->cell_width,g->menu_y+item*(g->line_height+6)+(g->line_height+6)/2);assert(!g->menu_open);
}
static void test_receive(Gui *g,const char *payload,size_t length){
    test_property_type=g->utf8;test_property_format=8;test_property_bytes=(const unsigned char*)payload;test_property_length=length;
    XPropertyEvent event={0};event.window=g->window;event.atom=g->selection_property;event.state=PropertyNewValue;property_event(g,&event);
}
static void test_frontend_mouse_clipboard(const char *backend){
    Gui g={0};g.connection.fd=-1;g.window=77;g.width=640;g.height=432;g.cell_width=8;g.line_height=18;g.font_size=16;strcpy(g.font_name,"fixed");
    g.clipboard=test_clipboard_atom=101;g.utf8=102;g.selection_property=103;g.incr=104;g.plain=105;g.plain_utf8=106;
    char *args[]={"--no-python","--no-user-config"};assert(connection_open(&g.connection,NULL,backend,args,2));refresh(&g);assert(!g.done);

    /* Emacs M-w populates its ring without taking the operating-system clipboard. */
    test_clipboard_owner=88;test_set_text(&g,"keyboard ring");key_request(&g,"C-x");key_request(&g,"h");key_request(&g,"M-w");
    assert(test_clipboard_owner==88&&test_clipboard_sets==0);char *ring=test_result(&g,"kill_ring");assert(!strcmp(ring,"keyboard ring"));
    test_set_text(&g,"one two");test_mouse_select(&g,0,3);test_context(&g,1,0);
    assert(g.clipboard_text&&!strcmp(g.clipboard_text,"one")&&test_clipboard_owner==g.window);
    char *selection=test_result(&g,"selection");assert(!strcmp(selection,"one"));free(selection);
    json_object *pane=json_object_array_get_idx(json_field(g.state,"panes"),0);assert(jbool(pane,"mark_active",false));assert(!strcmp(json_string(pane,"selection_origin",""),"mouse"));
    char *after=test_result(&g,"kill_ring");assert(!strcmp(after,ring));free(after);

    /* Right-click inside retains the selection; outside moves to the clicked caret. */
    test_context(&g,7,2);test_text_is(&g,"one twoone");key_request(&g,"C-/");test_text_is(&g,"one two");
    test_mouse_select(&g,0,3);test_context(&g,1,1);test_text_is(&g," two");assert(!strcmp(g.clipboard_text,"one"));key_request(&g,"C-/");test_text_is(&g,"one two");
    after=test_result(&g,"kill_ring");assert(!strcmp(after,ring));free(after);

    /* C-y travels through the real key event handler and uses only the kill ring. */
    test_set_text(&g,"");unsigned sets=test_clipboard_sets;XKeyEvent key={0};key.state=ControlMask;key.keycode='y';key_event(&g,&key);
    test_text_is(&g,ring);assert(test_clipboard_sets==sets&&!strcmp(g.clipboard_text,"one"));

    /* Literal OS paste replaces the current selection, retains tabs/newline bytes,
       does not update the kill ring, and has exactly one undo entry. */
    test_set_text(&g,"prefix suffix");test_mouse_select(&g,0,6);
    free(g.clipboard_text);g.clipboard_text=strdup("  A\t\r\n\n日本語\rZ  ");assert(g.clipboard_text);test_context(&g,1,2);
    test_text_is(&g,"  A\t\r\n\n日本語\rZ   suffix");key_request(&g,"C-/");test_text_is(&g,"prefix suffix");
    after=test_result(&g,"kill_ring");assert(!strcmp(after,ring));free(after);

    /* A fast INCR source may write chunk 1 as soon as GetWindowProperty(delete)
       acknowledges the marker. A second DeleteProperty would discard that chunk. */
    test_set_text(&g,"");test_clipboard_owner=88;paste(&g,g.clipboard);assert(g.pending_selection==g.clipboard&&test_conversions>0);
    test_property_type=g.incr;test_property_format=32;test_incr_size=32;test_property_deletes=0;test_property_reads=0;
    XSelectionEvent notice={0};notice.requestor=g.window;notice.selection=g.clipboard;notice.target=g.utf8;notice.property=g.selection_property;selection_notify(&g,&notice);
    assert(g.receiving&&test_property_reads==1&&test_property_deletes==1);
    const char *first="  chunk1\t\n",*second="日本語\r\n\n";
    test_receive(&g,first,strlen(first));test_receive(&g,second,strlen(second));test_receive(&g,"",0);
    test_text_is(&g,"  chunk1\t\n日本語\r\n\n");assert(!g.receiving&&g.pending_selection==None);key_request(&g,"C-/");test_text_is(&g,"");
    after=test_result(&g,"kill_ring");assert(!strcmp(after,ring));free(after);free(ring);

    /* IME commits straddling the old 100-byte key buffer must all be inserted.
       Include the 255-byte lookup-buffer edge and XBufferOverflow retry. */
    const size_t commits[]={99,100,101,254,255,256,600};char committed[601];
    for(size_t i=0;i<sizeof commits/sizeof *commits;i++){
        test_set_text(&g,"");memset(committed,'x',commits[i]);committed[commits[i]]=0;
        test_commit=committed;g.ic=(XIC)(uintptr_t)1;
        XKeyEvent ime={0};key_event(&g,&ime);g.ic=NULL;test_text_is(&g,committed);
        key_request(&g,"C-/");test_text_is(&g,"");
    }
    test_set_text(&g,"");test_commit="日本語の入力確定テスト日本語の入力確定テスト日本語の入力確定テスト日本語の入力確定テスト";
    g.ic=(XIC)(uintptr_t)1;XKeyEvent ime={0};key_event(&g,&ime);g.ic=NULL;test_text_is(&g,test_commit);test_commit=NULL;

    /* NumLock-off keypad navigation has different X11 keysyms. */
    test_set_text(&g,"one two\nlast");
    const KeySym navigation[]={XK_KP_Right,XK_KP_End,XK_KP_Down,XK_KP_Home,XK_KP_Left};
    const int64_t positions[]={1,7,12,8,7};
    for(size_t i=0;i<sizeof navigation/sizeof *navigation;i++){
        XKeyEvent keypad={0};keypad.keycode=(unsigned)navigation[i];key_event(&g,&keypad);
        json_object *active=json_object_array_get_idx(json_field(g.state,"panes"),0);
        assert(json_int(active,"point",-1)==positions[i]);
    }
    XKeyEvent keypad={0};keypad.keycode=XK_KP_Delete;key_event(&g,&keypad);test_text_is(&g,"one twolast");

    /* GUI navigation must agree with the terminal's Ctrl-modified keys. */
    test_set_text(&g,"one two\nlast");
    XKeyEvent modified={0};modified.state=ControlMask;modified.keycode=XK_End;key_event(&g,&modified);
    pane=json_object_array_get_idx(json_field(g.state,"panes"),0);assert(json_int(pane,"point",-1)==12);
    modified.keycode=XK_BackSpace;key_event(&g,&modified);test_text_is(&g,"one two\n");
    modified.keycode=XK_Home;key_event(&g,&modified);
    pane=json_object_array_get_idx(json_field(g.state,"panes"),0);assert(json_int(pane,"point",-1)==0);
    modified.keycode=XK_Delete;key_event(&g,&modified);test_text_is(&g," two\n");

    /* Menu arrows/Enter activate an item; they must never reach the buffer. */
    test_set_text(&g,"menu copy");test_mouse_select(&g,0,4);
    test_mouse_press(&g,Button3,g.cell_width,g.line_height/2);assert(g.menu_open);
    XKeyEvent menu={0};menu.keycode=XK_Down;key_event(&g,&menu);assert(g.menu_open&&g.menu_hover==1);
    menu.keycode=XK_Return;key_event(&g,&menu);assert(!g.menu_open);test_text_is(&g," copy");assert(!strcmp(g.clipboard_text,"menu"));
    key_request(&g,"C-/");test_text_is(&g,"menu copy");

    /* An unsupported clipboard payload gives feedback and changes no text. */
    test_set_text(&g,"unchanged");test_clipboard_owner=88;paste(&g,g.clipboard);
    deliver_selection(&g,"a\0b",3,g.utf8);assert(strstr(g.notice,"UTF-8")&&g.pending_selection==None);
    test_text_is(&g,"unchanged");
    test_clipboard_owner=None;paste(&g,g.clipboard);assert(strstr(g.notice,"empty"));

    /* Native queued key events retain search/edit ordering and flush before an
       IME commit or clipboard request consumes the resulting cursor position. */
    test_set_text(&g,"");g.batching_keys=true;
    XKeyEvent typed={0};typed.keycode='a';key_event(&g,&typed);typed.keycode='b';key_event(&g,&typed);
    assert(g.key_batch&&json_object_array_length(g.key_batch)==2);
    g.ic=(XIC)(uintptr_t)1;test_commit="日本";XKeyEvent commit={0};key_event(&g,&commit);g.ic=NULL;test_commit=NULL;
    assert(!g.key_batch);test_text_is(&g,"ab日本");
    key_request(&g,"C-a");key_request(&g,"C-f");
    free(g.clipboard_text);g.clipboard_text=strdup("!");test_clipboard_owner=g.window;paste(&g,g.clipboard);
    assert(!g.key_batch);test_text_is(&g,"a!b日本");
    key_request(&g,"X");test_clipboard_owner=None;paste(&g,g.clipboard);
    assert(!g.key_batch&&strstr(g.notice,"empty"));test_text_is(&g,"a!Xb日本");
    g.batching_keys=false;

    json_object *quit=request_new("quit");json_object_object_add(quit,"force",json_object_new_boolean(true));json_object *response=send_request(&g,quit);assert(response&&jbool(response,"ok",false));json_object_put(response);
    connection_close(&g.connection);if(g.state)json_object_put(g.state);free(g.clipboard_text);free(g.primary_text);free(g.incoming);
    puts("Production GUI mouse/menu + backend clipboard isolation + INCR acknowledgement: passed (Xlib boundary simulated)");
}

/* These exercise production clipboard/URI/column helpers without an X server.
 * Real selection, menu and drag protocol tests remain in test_frontends.py. */
int main(int argc,char **argv) {
    assert(setlocale(LC_ALL,"C.UTF-8"));
    unsigned char bytes[256];for(size_t i=0;i<256;i++)bytes[i]=(unsigned char)i;
    size_t n=0,m=0;char *utf=latin1_to_utf8(bytes,sizeof bytes,&n);assert(utf&&n==384);
    char *latin=utf8_to_latin1(utf,n,&m);assert(latin&&m==sizeof bytes&&!memcmp(latin,bytes,m));free(latin);free(utf);
    assert(!utf8_to_latin1("日本語",strlen("日本語"),&n));
    assert(!utf8_to_latin1("\xc3",1,&n));
    assert(valid_utf8_text("\t\r\n日本語e\xcc\x81",strlen("\t\r\n日本語e\xcc\x81")));
    assert(!valid_utf8_text("\xc0\x80",2));assert(!valid_utf8_text("\xed\xa0\x80",3));
    assert(!valid_utf8_text("\xf4\x90\x80\x80",4));assert(!valid_utf8_text("a\0b",3));
    assert(valid_utf8_text("",0));assert(valid_utf8_text("\xf4\x8f\xbf\xbf",4));
    const char *uri="file:///tmp/a%20b%23%25-%E6%97%A5.py";
    char *path=decode_file_uri(uri,strlen(uri));assert(path&&!strcmp(path,"/tmp/a b#%-日.py"));free(path);
    uri="file://localhost/tmp/local.py";path=decode_file_uri(uri,strlen(uri));assert(path&&!strcmp(path,"/tmp/local.py"));free(path);
    const char *invalid[]={"file://remote/tmp/a","https://example.org/a","file:///tmp/a%00b","file:///tmp/%FF","file:///tmp/%","file:///tmp/%XY","file://",NULL};
    for(size_t i=0;invalid[i];i++)assert(!decode_file_uri(invalid[i],strlen(invalid[i])));
    int width;const char *s="a日本e\xcc\x81z";const char *glyph=glyph_at(s,1,&n,&width);assert(width==2&&n==3&&!memcmp(glyph,"日",n));
    glyph=glyph_at(s,2,&n,&width);assert(width==2&&n==3&&!memcmp(glyph,"日",n));
    glyph=glyph_at(s,5,&n,&width);assert(width==1&&n==3&&!memcmp(glyph,"e\xcc\x81",n));
    glyph=glyph_at(s,7,&n,&width);assert(width==1&&n==1&&*glyph==' ');
    assert(text_columns(s,strlen(s))==7);
    char *view=text_viewport("0123456789abcdefghij",12,8);assert(view&&!strcmp(view,"cdefghij"));free(view);
    view=text_viewport("a日本e\xcc\x81z",2,4);assert(view&&!strcmp(view," 本e\xcc\x81"));assert(text_columns(view,strlen(view))==4);free(view);
    view=text_viewport("a日本e\xcc\x81z",0,2);assert(view&&!strcmp(view,"a "));free(view);
    view=text_viewport("a日本e\xcc\x81z",5,1);assert(view&&!strcmp(view,"e\xcc\x81"));free(view);
    view=text_viewport("\xcc\x81" "abc",0,2);assert(view&&!strcmp(view,"ab"));free(view);
    view=text_viewport("path",0,0);assert(view&&!*view);free(view);
    size_t caret=0;view=input_label("a\n日本\t",2,&caret);assert(view&&!strcmp(view,"a^J日本^I")&&caret==3);free(view);
    view=input_label("\x7f",1,&caret);assert(view&&!strcmp(view,"^?")&&caret==2);free(view);
    int foreground,background;
    assert(face_colors(CP_FACE_SEARCH,&foreground,&background)&&foreground==CP_FACE_BACKGROUND&&background==CP_FACE_SEARCH);
    assert(face_colors(CP_FACE_SEARCH_OTHER,&foreground,&background)&&foreground==CP_FACE_DEFAULT&&background==CP_FACE_SEARCH_OTHER);
    assert(face_colors(CP_FACE_MOUSE_SELECTED|CP_FACE_KEYWORD,&foreground,&background)&&foreground==CP_FACE_KEYWORD&&background==CP_FACE_MOUSE_REGION);
    assert(face_colors(CP_FACE_ERROR,&foreground,&background)&&foreground==CP_FACE_ERROR&&background==-1);
    puts("GUI clipboard encoding, URI validation and display-cell helpers: passed");
    if(argc>1)test_frontend_mouse_clipboard(argv[1]);return 0;
}
