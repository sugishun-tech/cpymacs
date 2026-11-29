#define _POSIX_C_SOURCE 200809L
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/Xatom.h>
#include <X11/keysym.h>
#include <X11/XKBlib.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* Deterministic X11 input/selection driver for real frontend tests. */
static void pause_ms(long ms){struct timespec t={ms/1000,(ms%1000)*1000000};nanosleep(&t,NULL);}
static Window find_editor(Display *d,Window w) {
    XClassHint hint={0};
    if(XGetClassHint(d,w,&hint)){
        int match=hint.res_class&&!strcmp(hint.res_class,"Cpymacs");
        if(hint.res_name)XFree(hint.res_name);if(hint.res_class)XFree(hint.res_class);
        if(match)return w;
    }
    Window root,parent,*children=NULL;unsigned count=0;
    if(!XQueryTree(d,w,&root,&parent,&children,&count))return None;
    Window result=None;for(unsigned i=0;i<count&&!result;i++)result=find_editor(d,children[i]);
    if(children)XFree(children);return result;
}
static Window wait_editor(Display *d) {
    for(int i=0;i<250;i++){Window w=find_editor(d,DefaultRootWindow(d));if(w)return w;pause_ms(20);}return None;
}
static int send_key(Display *d,Window w,const char *token) {
    unsigned state=0;const char *name=token;
    while(name[0]&&name[1]=='-'){
        if(name[0]=='C')state|=ControlMask;else if(name[0]=='M')state|=Mod1Mask;else if(name[0]=='S')state|=ShiftMask;else break;name+=2;
    }
    KeySym symbol=NoSymbol;
    if(strlen(name)==1)symbol=(unsigned char)*name;
    else if(!strcmp(name,"RET"))symbol=XK_Return;
    else if(!strcmp(name,"TAB"))symbol=XK_Tab;
    else if(!strcmp(name,"SPC"))symbol=XK_space;
    else if(!strcmp(name,"DEL"))symbol=XK_BackSpace;
    else if(!strcmp(name,"<left>"))symbol=XK_Left;
    else if(!strcmp(name,"<right>"))symbol=XK_Right;
    else if(!strcmp(name,"<up>"))symbol=XK_Up;
    else if(!strcmp(name,"<down>"))symbol=XK_Down;
    else symbol=XStringToKeysym(name);
    if(symbol==NoSymbol)return 0;
    KeyCode code=XKeysymToKeycode(d,symbol);if(!code)return 0;
    if(XkbKeycodeToKeysym(d,code,0,1)==symbol && XkbKeycodeToKeysym(d,code,0,0)!=symbol)state|=ShiftMask;
    XKeyEvent key={0};key.display=d;key.window=w;key.root=DefaultRootWindow(d);key.same_screen=True;key.keycode=code;key.state=state;key.time=CurrentTime;key.type=KeyPress;
    XSendEvent(d,w,False,KeyPressMask,(XEvent*)&key);key.type=KeyRelease;XSendEvent(d,w,False,KeyReleaseMask,(XEvent*)&key);XFlush(d);pause_ms(15);return 1;
}
static int next_event(Display *d,XEvent *event,int timeout) {
    if(XPending(d)){XNextEvent(d,event);return 1;}
    struct pollfd p={ConnectionNumber(d),POLLIN,0};if(poll(&p,1,timeout)<=0)return 0;XNextEvent(d,event);return 1;
}
static int read_clipboard(Display *d) {
    Window w=XCreateSimpleWindow(d,DefaultRootWindow(d),0,0,1,1,0,0,0);
    Atom clipboard=XInternAtom(d,"CLIPBOARD",False),utf8=XInternAtom(d,"UTF8_STRING",False),property=XInternAtom(d,"TEST_SELECTION",False),incr=XInternAtom(d,"INCR",False);
    XSelectInput(d,w,PropertyChangeMask);XConvertSelection(d,clipboard,utf8,property,w,CurrentTime);XFlush(d);int receiving=0;
    for(int i=0;i<1000;i++){
        XEvent ev;if(!next_event(d,&ev,5000))return 2;
        if(ev.type==SelectionNotify || (receiving&&ev.type==PropertyNotify&&ev.xproperty.state==PropertyNewValue)){
            if(ev.type==SelectionNotify&&ev.xselection.property==None)return 3;
            Atom type;int format;unsigned long n,after;unsigned char *bytes=NULL;
            XGetWindowProperty(d,w,property,0,4*1024*1024,True,AnyPropertyType,&type,&format,&n,&after,&bytes);
            if(type==incr){receiving=1;XFlush(d);}
            else if(format==8){if(n)fwrite(bytes,1,n,stdout);if(!receiving||!n){if(bytes)XFree(bytes);XDestroyWindow(d,w);return 0;}}
            if(bytes)XFree(bytes);XFlush(d);
        }
    }
    return 4;
}
static int serve_clipboard(Display *d,const char *text) {
    Window w=XCreateSimpleWindow(d,DefaultRootWindow(d),0,0,1,1,0,0,0);
    Atom clipboard=XInternAtom(d,"CLIPBOARD",False),utf8=XInternAtom(d,"UTF8_STRING",False);
    XSetSelectionOwner(d,clipboard,w,CurrentTime);XFlush(d);puts("ready");fflush(stdout);
    for(int i=0;i<100;i++){
        XEvent ev;if(!next_event(d,&ev,5000))return 2;
        if(ev.type==SelectionRequest){XSelectionRequestEvent *req=&ev.xselectionrequest;Atom p=req->property?req->property:req->target;
            XChangeProperty(d,req->requestor,p,utf8,8,PropModeReplace,(const unsigned char*)text,(int)strlen(text));
            XSelectionEvent out={0};out.type=SelectionNotify;out.display=d;out.requestor=req->requestor;out.selection=req->selection;out.target=req->target;out.property=p;out.time=req->time;
            XSendEvent(d,req->requestor,False,0,(XEvent*)&out);XFlush(d);pause_ms(200);XDestroyWindow(d,w);return 0;
        }
    }return 3;
}
static void send_button(Display *d,Window w,unsigned button,int x,int y,int type,unsigned state) {
    XButtonEvent ev={0};ev.display=d;ev.window=w;ev.root=DefaultRootWindow(d);ev.same_screen=True;ev.button=button;ev.x=x;ev.y=y;ev.type=type;ev.state=state;
    XSendEvent(d,w,False,type==ButtonPress?ButtonPressMask:ButtonReleaseMask,(XEvent*)&ev);XFlush(d);pause_ms(40);
}
static void send_drag(Display *d,Window w,int x1,int y1,int x2,int y2,unsigned state) {
    send_button(d,w,Button1,x1,y1,ButtonPress,state);
    XMotionEvent move={0};move.type=MotionNotify;move.display=d;move.window=w;move.root=DefaultRootWindow(d);move.same_screen=True;move.state=Button1Mask|state;move.x=x2;move.y=y2;
    XSendEvent(d,w,False,PointerMotionMask,(XEvent*)&move);XFlush(d);pause_ms(40);
    send_button(d,w,Button1,x2,y2,ButtonRelease,state);
}
static void send_client(Display *d,Window target,Atom type,long a,long b,long c,long e,long f) {
    XEvent out={0};out.xclient.type=ClientMessage;out.xclient.display=d;out.xclient.window=target;out.xclient.message_type=type;out.xclient.format=32;
    out.xclient.data.l[0]=a;out.xclient.data.l[1]=b;out.xclient.data.l[2]=c;out.xclient.data.l[3]=e;out.xclient.data.l[4]=f;
    XSendEvent(d,target,False,NoEventMask,&out);XFlush(d);
}
static int xdnd_send(Display *d,Window target,const char *type_name,const char *text,int x,int y) {
    Window source=XCreateSimpleWindow(d,DefaultRootWindow(d),0,0,1,1,0,0,0);
    Atom selection=XInternAtom(d,"XdndSelection",False),type=XInternAtom(d,type_name,False),copy=XInternAtom(d,"XdndActionCopy",False);
    Atom status=XInternAtom(d,"XdndStatus",False),finished=XInternAtom(d,"XdndFinished",False);
    XSetSelectionOwner(d,selection,source,CurrentTime);
    send_client(d,target,XInternAtom(d,"XdndEnter",False),(long)source,5L<<24,(long)type,0,0);
    Window child;int rx,ry;XTranslateCoordinates(d,target,DefaultRootWindow(d),x,y,&rx,&ry,&child);
    send_client(d,target,XInternAtom(d,"XdndPosition",False),(long)source,0,(long)(((unsigned long)(unsigned short)rx<<16)|(unsigned short)ry),CurrentTime,(long)copy);
    for(int i=0;i<100;i++){
        XEvent event;if(!next_event(d,&event,5000)){XDestroyWindow(d,source);return 2;}
        if(event.type==ClientMessage && event.xclient.message_type==status){
            if(!(event.xclient.data.l[1]&1)){XDestroyWindow(d,source);return 3;}
            send_client(d,target,XInternAtom(d,"XdndDrop",False),(long)source,0,CurrentTime,0,0);
        }else if(event.type==SelectionRequest){XSelectionRequestEvent *req=&event.xselectionrequest;Atom property=req->property?req->property:req->target;
            XChangeProperty(d,req->requestor,property,type,8,PropModeReplace,(const unsigned char*)text,(int)strlen(text));
            XSelectionEvent reply={0};reply.type=SelectionNotify;reply.display=d;reply.requestor=req->requestor;reply.selection=req->selection;reply.target=req->target;reply.property=property;reply.time=req->time;
            XSendEvent(d,req->requestor,False,0,(XEvent*)&reply);XFlush(d);
        }else if(event.type==ClientMessage&&event.xclient.message_type==finished){int ok=(event.xclient.data.l[1]&1)!=0;XDestroyWindow(d,source);return ok?0:4;}
    }
    XDestroyWindow(d,source);return 5;
}
static int serve_clipboard_file(Display *d,const char *path,const char *mode) {
    FILE *f=fopen(path,"rb");if(!f)return 2;if(fseek(f,0,SEEK_END)){fclose(f);return 2;}long size=ftell(f);if(size<0||size>8*1024*1024||fseek(f,0,SEEK_SET)){fclose(f);return 2;}
    size_t length=(size_t)size;unsigned char *text=malloc(length+1);if(!text){fclose(f);return 2;}if(fread(text,1,length,f)!=length){free(text);fclose(f);return 2;}fclose(f);
    Window source=XCreateSimpleWindow(d,DefaultRootWindow(d),0,0,1,1,0,0,0),receiver=None;Atom property=None;
    Atom clipboard=XInternAtom(d,"CLIPBOARD",False),utf8=XInternAtom(d,"UTF8_STRING",False),incr=XInternAtom(d,"INCR",False);size_t offset=0;int streaming=0;
    XSetSelectionOwner(d,clipboard,source,CurrentTime);XFlush(d);puts("ready");fflush(stdout);
    int result=3;
    for(int i=0;i<10000;i++){
        XEvent event;if(!next_event(d,&event,5000)){result=4;break;}
        if(event.type==SelectionRequest){XSelectionRequestEvent *req=&event.xselectionrequest;
            if(!strcmp(mode,"delayed"))pause_ms(500);
            XSelectionEvent reply={0};reply.type=SelectionNotify;reply.display=d;reply.requestor=req->requestor;reply.selection=req->selection;reply.target=req->target;reply.time=req->time;reply.property=None;
            int supported=strcmp(mode,"unsupported") && (strcmp(mode,"latin1")||req->target==XA_STRING);
            if(supported){receiver=req->requestor;property=req->property?req->property:req->target;reply.property=property;
                if(!strcmp(mode,"incr")){unsigned long n=(unsigned long)length;XSelectInput(d,receiver,PropertyChangeMask);XChangeProperty(d,receiver,property,incr,32,PropModeReplace,(unsigned char*)&n,1);streaming=1;}
                else XChangeProperty(d,receiver,property,!strcmp(mode,"latin1")?XA_STRING:utf8,8,PropModeReplace,text,(int)length);
            }
            XSendEvent(d,req->requestor,False,0,(XEvent*)&reply);XFlush(d);
            if((supported&&!streaming)||(!strcmp(mode,"unsupported")&&req->target==XA_STRING)){pause_ms(200);result=0;break;}
        }else if(streaming&&event.type==PropertyNotify&&event.xproperty.window==receiver&&event.xproperty.atom==property&&event.xproperty.state==PropertyDelete){
            size_t n=length-offset;if(n>32768)n=32768;XChangeProperty(d,receiver,property,utf8,8,PropModeReplace,text+offset,(int)n);offset+=n;XFlush(d);
            if(!n){pause_ms(200);result=0;break;}
        }
    }
    free(text);XDestroyWindow(d,source);return result;
}
static unsigned channel(unsigned long pixel,unsigned long mask) {
    if(!mask)return 0;unsigned shift=0;while(!(mask&1)){mask>>=1;shift++;}
    return (unsigned)(((pixel>>shift)&mask)*255/mask);
}
static int screenshot(Display *d,Window w,const char *path) {
    XWindowAttributes attr;if(!XGetWindowAttributes(d,w,&attr))return 2;
    XImage *image=XGetImage(d,w,0,0,(unsigned)attr.width,(unsigned)attr.height,AllPlanes,ZPixmap);
    if(!image)return 3;FILE *f=fopen(path,"wb");if(!f){XDestroyImage(image);return 4;}
    fprintf(f,"P6\n%d %d\n255\n",attr.width,attr.height);
    for(int y=0;y<attr.height;y++)for(int x=0;x<attr.width;x++){
        unsigned long pixel=XGetPixel(image,x,y);unsigned char rgb[3]={
            (unsigned char)channel(pixel,image->red_mask),
            (unsigned char)channel(pixel,image->green_mask),
            (unsigned char)channel(pixel,image->blue_mask)};
        fwrite(rgb,1,3,f);
    }
    XDestroyImage(image);return fclose(f)?5:0;
}
int main(int argc,char **argv) {
    if(argc<2)return 2;Display *d=XOpenDisplay(NULL);if(!d)return 3;int result=0;
    if(!strcmp(argv[1],"read-clipboard"))result=read_clipboard(d);
    else if(!strcmp(argv[1],"serve-clipboard")&&argc==3)result=serve_clipboard(d,argv[2]);
    else if(!strcmp(argv[1],"serve-clipboard-file")&&argc==4)result=serve_clipboard_file(d,argv[2],argv[3]);
    else {
        Window w=wait_editor(d);if(!w){fputs("No cpymacs window found\n",stderr);XCloseDisplay(d);return 4;}
        if(!strcmp(argv[1],"screenshot")&&argc==3)result=screenshot(d,w,argv[2]);
        else if(!strcmp(argv[1],"wait"))printf("%lu\n",w);
        else if(!strcmp(argv[1],"geometry")){XWindowAttributes a;XSizeHints h;long supplied;XGetWindowAttributes(d,w,&a);XGetWMNormalHints(d,w,&h,&supplied);printf("%d %d %d %d\n",a.width,a.height,h.width_inc,h.height_inc);}
        else if(!strcmp(argv[1],"button")&&argc==5){unsigned b=(unsigned)atoi(argv[2]);send_button(d,w,b,atoi(argv[3]),atoi(argv[4]),ButtonPress,0);send_button(d,w,b,atoi(argv[3]),atoi(argv[4]),ButtonRelease,0);}
        else if(!strcmp(argv[1],"drag")&&(argc==6||argc==7))send_drag(d,w,atoi(argv[2]),atoi(argv[3]),atoi(argv[4]),atoi(argv[5]),argc==7?ControlMask:0);
        else if(!strcmp(argv[1],"xdnd")&&argc==6)result=xdnd_send(d,w,argv[2],argv[3],atoi(argv[4]),atoi(argv[5]));
        else if(!strcmp(argv[1],"keys")){for(int i=2;i<argc;i++)if(!send_key(d,w,argv[i]))result=5;}
        else if(!strcmp(argv[1],"type")&&argc==3){for(size_t i=0;i<strlen(argv[2]);i++){char token[2]={argv[2][i],0};if(!send_key(d,w,token))result=5;}}
        else if(!strcmp(argv[1],"resize")&&argc==4){XResizeWindow(d,w,(unsigned)atoi(argv[2]),(unsigned)atoi(argv[3]));XFlush(d);}
        else if(!strcmp(argv[1],"click")&&argc==4){XButtonEvent ev={0};ev.display=d;ev.window=w;ev.root=DefaultRootWindow(d);ev.same_screen=True;ev.button=Button1;ev.x=atoi(argv[2]);ev.y=atoi(argv[3]);ev.type=ButtonPress;XSendEvent(d,w,False,ButtonPressMask,(XEvent*)&ev);ev.type=ButtonRelease;XSendEvent(d,w,False,ButtonReleaseMask,(XEvent*)&ev);XFlush(d);}
        else result=2;
    }
    XCloseDisplay(d);return result;
}
