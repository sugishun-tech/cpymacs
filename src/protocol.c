#include "editor.h"
#include "recovery.h"
#include "transport.h"
#include "safety.h"
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <math.h>

static bool field_type(json_object *req,const char *name,enum json_type type,bool required) {
    json_object *value=NULL;
    if(!json_object_object_get_ex(req,name,&value))return !required;
    return value && json_object_is_type(value,type);
}
static json_object *failure(const char *message) {
    json_object *r=json_object_new_object();json_object_object_add(r,"ok",json_object_new_boolean(false));json_set_string(r,"error",message);return r;
}
static void echo_id(json_object *response,json_object *req) {
    /* json-c represents an explicit JSON null by a NULL pointer. */
    json_object *id=NULL;
    if(json_object_object_get_ex(req,"id",&id))json_object_object_add(response,"id",json_object_get(id));
}
static bool safe_values(json_object *value) {
    if(!value)return true;
    if(json_object_is_type(value,json_type_string))
        return utf8_valid(json_object_get_string(value),(size_t)json_object_get_string_len(value));
    /* JSON permits large exponents syntactically, but json-c decodes an
       overflowing double as infinity and serializes it as bare Infinity.
       Reject that conversion before edits or correlation IDs are echoed. */
    if(json_object_is_type(value,json_type_double))return isfinite(json_object_get_double(value));
    if(json_object_is_type(value,json_type_array)) {
        for(size_t i=0;i<json_object_array_length(value);i++)if(!safe_values(json_object_array_get_idx(value,i)))return false;
    } else if(json_object_is_type(value,json_type_object)) {
        json_object_object_foreach(value,key,child){if(!utf8_valid(key,strlen(key)) || !safe_values(child))return false;}
    }
    return true;
}
/* Direct API requests and mouse input bypass prompt_key. Commit an active
 * search, or stop query replacement, before their byte positions can become
 * stale or start referring to another buffer. */
static void finish_text_prompt(Editor *e) {
    if(!strncmp(e->prompt_command,"isearch-",8))editor_finish_search(e,false);
    else if(!strcmp(e->prompt_command,"query-step"))editor_key(e,"C-g");
}
static bool coordinates(Editor *e,json_object *req,const char *pane_key,int *pane,Buffer **buffer,size_t *at) {
    if(!field_type(req,pane_key,json_type_int,false) || !field_type(req,"line",json_type_int,true) || !field_type(req,"column",json_type_int,true))return false;
    int64_t p=json_int(req,pane_key,e->active_pane),row=json_int(req,"line",-1),col=json_int(req,"column",-1);
    if(p<0 || p>=e->pane_count || row<0 || col<0)return false;
    *pane=(int)p;*buffer=editor_by_id(e,e->panes[*pane].buffer);
    if(!*buffer)return false;
    *at=editor_at_column(*buffer,(size_t)row,(size_t)col);return true;
}
static bool drag_selection(Editor *e,json_object *req) {
    finish_text_prompt(e);
    if(*e->prompt_command){editor_message(e,"Finish or cancel the minibuffer before dragging text");return false;}
    int target;Buffer *b;size_t at;
    if(!coordinates(e,req,"pane",&target,&b,&at) ||
       !field_type(req,"source_pane",json_type_int,true) ||
       !field_type(req,"start",json_type_int,true) || !field_type(req,"end",json_type_int,true) ||
       !field_type(req,"buffer_id",json_type_int,false) ||
       !field_type(req,"revision",json_type_int,true) || !field_type(req,"copy",json_type_boolean,false)){
        editor_message(e,"Invalid drag coordinates or source range");return false;
    }
    int64_t source=json_int(req,"source_pane",-1),a=json_int(req,"start",-1),z=json_int(req,"end",-1),revision=json_int(req,"revision",-1);
    if(source<0 || source>=e->pane_count || e->panes[source].buffer!=b->id){editor_message(e,"Drag between different buffers is not supported; use copy/paste");return false;}
    /* Revisions are local to one buffer. A shared client can switch the
       source pane between mouse-down and release without changing the number. */
    if(json_int(req,"buffer_id",b->id)!=b->id ||
       a<0 || z<=a || (uint64_t)z>text_size(&b->text) || revision<0 || (uint64_t)revision!=b->revision ||
       !text_boundary(&b->text,(size_t)a) || !text_boundary(&b->text,(size_t)z)){
        editor_message(e,"Drag cancelled: the source changed or is invalid");return false;
    }
    if(b->readonly){editor_message(e,"Buffer is read-only");return false;}
    bool copy=jbool(req,"copy",false);size_t start=(size_t)a,end=(size_t)z,n=end-start;
    if(!copy && at>=start && at<=end)return true;
    if(n>2u*1024u*1024u){editor_message(e,"Drag selection exceeds 2 MiB");return false;}
    /* One replacement makes the move atomic even for Python text_changed hooks,
       and records one undo entry. Adjacent untouched text is included exactly. */
    size_t from=at<start?at:start,to=at>end?at:end;
    char *text;size_t length,destination;
    if(copy){from=at;to=at;length=n;text=text_slice(&b->text,start,n);destination=at;}
    else{
        length=to-from;text=xmalloc(length+1);
        if(at<start){text_copy(&b->text,start,n,text);text_copy(&b->text,at,start-at,text+n);destination=at;}
        else{text_copy(&b->text,end,at-end,text);text_copy(&b->text,start,n,text+at-end);destination=at-n;}
        text[length]=0;
    }
    e->panes[e->active_pane].point=editor_buffer(e)->point;e->active_pane=target;editor_switch(e,b);e->group++;e->last_kind=0;
    bool ok=editor_replace_deferred(e,from,to-from,text,length);free(text);
    if(ok){b->point=destination+n;b->mark=destination;b->has_mark=b->mark_active=true;b->selection_origin=CP_SELECTION_MOUSE;b->goal_valid=false;
        if(b->history_pos){Edit *d=&b->history[b->history_pos-1];d->after_point=b->point;d->after_mark=b->mark;d->after_selection=editor_selection(b);}
        plugins_event(e,"text_changed");}
    return ok;
}
json_object *editor_request(Editor *e,json_object *req) {
    if(!req || !json_object_is_type(req,json_type_object) || !field_type(req,"op",json_type_string,true))return failure("Request must be an object with a string op");
    if(!safe_values(req))return failure("Protocol values must use valid UTF-8 without NUL bytes and finite numbers");
    const char *op=json_string(req,"op","");bool ok=true;json_object *result=NULL;e->detach=false;
    if(!field_type(req,"rows",json_type_int,false) || !field_type(req,"cols",json_type_int,false) ||
       !field_type(req,"no_snapshot",json_type_boolean,false) || !field_type(req,"force",json_type_boolean,false))
        return failure("rows/cols must be integers; no_snapshot/force must be booleans");
    int64_t r64=json_int(req,"rows",e->rows),c64=json_int(req,"cols",e->cols);
    int rows=(int)(r64<1?1:r64>200?200:r64),cols=(int)(c64<1?1:c64>500?500:c64);
    if(!field_type(req,"expected_state_id",json_type_int,false))return failure("expected_state_id must be an integer");
    if(json_field(req,"expected_state_id") && (uint64_t)json_int(req,"expected_state_id",-1)!=editor_state_id(e,rows,cols))
        return failure("Paste cancelled: destination changed while reading clipboard");
    /* Layout commands use the dimensions of this request, including commands
       without snapshots and the first input after a terminal resize. */
    e->rows=rows;e->cols=cols;
    if((e->completions || e->completion.body || e->completion.saved_count) && (!strcmp(op,"open") || !strcmp(op,"save") ||
       !strcmp(op,"replace") || !strcmp(op,"set_text") || !strcmp(op,"point")))
        return failure("Finish or cancel the completion prompt first");
    if((e->completion.focused || e->completion.body || e->completion.only) && !strcmp(op,"command") &&
       strcmp(json_string(req,"name",""),"keyboard-quit") && strcmp(json_string(req,"name",""),"kill-emacs"))
        return failure("Return to the minibuffer before running another command");
    /* These prompts apply their answer to the initiating buffer. A direct
       request from another client must not redirect a save or replacement.
       Keep query-step and incremental search interruptible, as before. */
    bool bound_prompt=!strcmp(e->prompt_command,"write-file") ||
        !strcmp(e->prompt_command,"replace-from") || !strcmp(e->prompt_command,"replace-to") ||
        !strcmp(e->prompt_command,"query-from") || !strcmp(e->prompt_command,"query-to") ||
        !strcmp(e->prompt_command,"set-line-ending");
    if((e->close_mode || e->python_prompt || bound_prompt) &&
       (!strcmp(op,"open") || !strcmp(op,"save") || !strcmp(op,"replace") ||
        !strcmp(op,"set_text") || !strcmp(op,"point") ||
        (!strcmp(op,"command") && strcmp(json_string(req,"name",""),"keyboard-quit") &&
         strcmp(json_string(req,"name",""),"kill-emacs"))))
        return failure(e->python_prompt?"Finish or cancel the plugin prompt first":
                       e->close_mode?"Finish or cancel the save/close prompt first":
                       "Finish or cancel the minibuffer prompt first");
    if(!strcmp(op,"open") || !strcmp(op,"save") || !strcmp(op,"replace") ||
       !strcmp(op,"set_text") || !strcmp(op,"point"))e->last_kind=0;
    if(!strcmp(op,"poll")) {
        if(!field_type(req,"since",json_type_int,true))return failure("poll requires an integer since token");
        /* A poll can also trigger a due checkpoint. */
        if(e->safety_mode)editor_recovery_tick(e,false);
        if((uint64_t)json_int(req,"since",-1)==editor_state_id(e,rows,cols)){
            json_object *r=json_object_new_object();json_object_object_add(r,"ok",json_object_new_boolean(true));
            json_object_object_add(r,"unchanged",json_object_new_boolean(true));echo_id(r,req);return r;
        }
    }else if(!strcmp(op,"snapshot") || !strcmp(op,"hello")){}
    else if(!strcmp(op,"key")) {
        if(!field_type(req,"key",json_type_string,true))return failure("key must be a string");ok=editor_key(e,json_string(req,"key",""));
    }else if(!strcmp(op,"keys")) {
        json_object *keys=json_field(req,"keys");if(!keys || !json_object_is_type(keys,json_type_array) || json_object_array_length(keys)>10000)return failure("keys must be an array of at most 10000 strings");
        for(size_t i=0;i<json_object_array_length(keys);i++){
            json_object *key=json_object_array_get_idx(keys,i);
            if(!json_object_is_type(key,json_type_string))return failure("Every key must be a string");
            int length=json_object_get_string_len(key);
            if(!editor_key_valid(json_object_get_string(key),(size_t)length))
                return failure("Every key must contain 1 to 80 UTF-8 bytes and use canonical control-key names");
        }
        char first_error[sizeof e->message];
        for(size_t i=0;i<json_object_array_length(keys) && !e->quit && !e->detach;i++) {
            if(!editor_key(e,json_object_get_string(json_object_array_get_idx(keys,i))) && ok) {
                snprintf(first_error,sizeof first_error,"%s",*e->message?e->message:"Key failed");
                ok=false;
            }
        }
        if(!ok)editor_message(e,"%s",first_error);
    }else if(!strcmp(op,"insert") || !strcmp(op,"terminal_paste")) {
        if(!field_type(req,"text",json_type_string,true))return failure("text must be a string");
        const char *s=json_string(req,"text","");e->group++;e->last_kind=0;
        /* safe_values already validated this complete JSON string. */
        ok=!strcmp(op,"terminal_paste")?editor_terminal_paste(e,s):editor_paste(e,s);
    }else if(!strcmp(op,"command")) {
        if(!field_type(req,"name",json_type_string,true) || !field_type(req,"argument",json_type_string,false) || !field_type(req,"count",json_type_int,false))return failure("command requires name; argument must be string and count integer");
        int64_t count=json_int(req,"count",1);if(count<LONG_MIN || count>LONG_MAX)return failure("count is out of range");
        const char *name=json_string(req,"name","");
        if(strcmp(name,"keyboard-quit") && strncmp(name,"isearch-",8))finish_text_prompt(e);
        ok=editor_command(e,name,json_string(req,"argument",NULL),(long)count,json_field(req,"count")!=NULL);
    }else if(!strcmp(op,"open")) {
        if(!field_type(req,"path",json_type_string,true))return failure("path must be a string");finish_text_prompt(e);e->group++;ok=editor_open(e,json_string(req,"path",""));
    }else if(!strcmp(op,"save")) {
        if(!field_type(req,"path",json_type_string,false))return failure("path must be a string");finish_text_prompt(e);e->group++;ok=editor_save(e,json_string(req,"path",NULL),jbool(req,"force",false));
    }else if(!strcmp(op,"get_text")) {
        if(!field_type(req,"start",json_type_int,false) || !field_type(req,"end",json_type_int,false))return failure("start/end must be integers");
        Buffer *b=editor_buffer(e);int64_t at=json_int(req,"start",0),end=json_int(req,"end",(int64_t)text_size(&b->text));
        if(at<0 || end<at || (uint64_t)end>text_size(&b->text) || (uint64_t)(end-at)>2u*1024u*1024u || !text_boundary(&b->text,(size_t)at) || !text_boundary(&b->text,(size_t)end))return failure("Invalid byte range, or range exceeds 2 MiB; request chunks");
        char *s=text_slice(&b->text,(size_t)at,(size_t)(end-at));result=json_object_new_string_len(s,(int)(end-at));free(s);
    }else if(!strcmp(op,"replace")) {
        if(!field_type(req,"text",json_type_string,true)||!field_type(req,"start",json_type_int,true)||!field_type(req,"end",json_type_int,true))return failure("replace requires integer start/end and string text");
        int64_t a=json_int(req,"start",-1),z=json_int(req,"end",-1);if(a<0 || z<a)return failure("Invalid byte range");json_object *text=json_field(req,"text");finish_text_prompt(e);e->group++;ok=editor_replace(e,(size_t)a,(size_t)(z-a),json_object_get_string(text),(size_t)json_object_get_string_len(text));
    }else if(!strcmp(op,"set_text")) {
        if(!field_type(req,"text",json_type_string,true))return failure("text must be a string");json_object *text=json_field(req,"text");finish_text_prompt(e);e->group++;ok=editor_set_text(e,json_object_get_string(text),(size_t)json_object_get_string_len(text));
    }else if(!strcmp(op,"point")) {
        if(!field_type(req,"byte",json_type_int,true))return failure("byte must be an integer");
        Buffer *b=editor_buffer(e);int64_t at=json_int(req,"byte",-1);
        if(at<0 || !text_boundary(&b->text,(size_t)at))return failure("Point must be a valid UTF-8 byte boundary");finish_text_prompt(e);e->last_command[0]=0;b->point=(size_t)at;b->goal_valid=false;
    }else if(!strcmp(op,"hit_test")) {
        int pane;Buffer *b;size_t at;if(!coordinates(e,req,"pane",&pane,&b,&at))return failure("Invalid hit-test coordinates");
        size_t point=pane==e->active_pane?b->point:e->panes[pane].point;
        size_t a=point<b->mark?point:b->mark,z=point>b->mark?point:b->mark;
        result=json_object_new_object();json_set_int(result,"byte",(int64_t)at);json_set_int(result,"start",(int64_t)a);json_set_int(result,"end",(int64_t)z);
        json_set_int(result,"revision",(int64_t)b->revision);json_set_int(result,"buffer_id",b->id);
        size_t line_end=text_line_end(&b->text,(size_t)json_int(req,"line",0));
        json_object_object_add(result,"selected",json_object_new_boolean(b->mark_active && at>=a && at<z && at<line_end));
    }else if(!strcmp(op,"drag"))ok=drag_selection(e,req);
    else if(!strcmp(op,"click")) {
        if(!field_type(req,"extend",json_type_boolean,false))return failure("extend must be a boolean");
        int pane;Buffer *b;size_t at;if(!coordinates(e,req,"pane",&pane,&b,&at))return failure("Invalid click coordinates");
        finish_text_prompt(e);
        if(*e->prompt_command)return failure("Finish or cancel the minibuffer before selecting buffer text");
        e->last_command[0]=0;
        if(b!=editor_buffer(e))e->last_kind=0;
        e->panes[e->active_pane].point=editor_buffer(e)->point;
        if(pane!=e->active_pane)b->point=e->panes[pane].point;
        e->active_pane=pane;editor_switch(e,b);
        if(jbool(req,"extend",false)) {
            if(!b->mark_active || b->selection_origin!=CP_SELECTION_MOUSE)b->mark=b->point;
            b->has_mark=b->mark_active=true;
        } else b->mark_active=false;
        b->selection_origin=CP_SELECTION_MOUSE;b->point=at;b->goal_valid=false;
    }else if(!strcmp(op,"commands"))result=editor_command_names(e);
    else if(!strcmp(op,"safety_check")) {
        result=editor_safety_report(editor_buffer(e));
        json_set_string(result,"execution_mode",e->safety_mode?"safety":"fast");
        json_object_object_add(result,"automatic_guard",json_object_new_boolean(e->safety_mode));
    }
    else if(!strcmp(op,"selection")) {
        Buffer *b=editor_buffer(e);if(!b->mark_active)result=json_object_new_string("");else{size_t a=b->point<b->mark?b->point:b->mark,z=b->point>b->mark?b->point:b->mark;if(z-a>2u*1024u*1024u)return failure("Selection exceeds 2 MiB");char *s=text_slice(&b->text,a,z-a);result=json_object_new_string_len(s,(int)(z-a));free(s);}
    }else if(!strcmp(op,"kill_ring")) {
        const char *s=e->kill_count?e->kill_ring[0]:"";
        if(strlen(s)>2u*1024u*1024u)return failure("Clipboard transfer exceeds 2 MiB");
        result=json_object_new_string(s);
    }else if(!strcmp(op,"clipboard_copy") || !strcmp(op,"clipboard_cut")) {
        if(*e->prompt_command)return failure("Finish or cancel the minibuffer before copying a buffer selection");
        Buffer *b=editor_buffer(e);bool cut=!strcmp(op,"clipboard_cut");
        if(!b->has_mark || !b->mark_active || b->point==b->mark)result=json_object_new_string("");
        else {
            size_t a=b->point<b->mark?b->point:b->mark,z=b->point>b->mark?b->point:b->mark;
            if(z-a>2u*1024u*1024u)return failure("Clipboard transfer exceeds 2 MiB");
            if(cut && b->readonly)return failure("Buffer is read-only");
            char *s=text_slice(&b->text,a,z-a);
            if(cut) {
                e->group++;ok=editor_replace(e,a,z-a,"",0);
                if(ok)e->last_kind=0;
            }
            if(ok)result=json_object_new_string_len(s,(int)(z-a));free(s);
        }
    }else if(!strcmp(op,"clipboard_paste") || !strcmp(op,"yank_external")) {
        if(!field_type(req,"text",json_type_string,true))return failure("text must be a string");
        const char *s=json_string(req,"text","");
        if(json_field(req,"pane") || json_field(req,"line") || json_field(req,"column")) {
            int pane;Buffer *b;size_t at;
            if(!coordinates(e,req,"pane",&pane,&b,&at))return failure("Invalid drop coordinates");
            if(*e->prompt_command)return failure("Finish or cancel the minibuffer before dropping text");
            if(b->readonly)return failure("Buffer is read-only");
            if(*s) {
                e->panes[e->active_pane].point=editor_buffer(e)->point;e->active_pane=pane;editor_switch(e,b);
                b->point=at;b->mark_active=false;b->selection_origin=CP_SELECTION_MOUSE;b->goal_valid=false;
            }
        }
        if(*s) {
            if(!strcmp(op,"yank_external") && !*e->prompt_command)ok=editor_external_yank(e,s);
            else {e->group++;ok=editor_paste(e,s);if(ok)e->last_kind=0;}
        }
    }else if(!strcmp(op,"quit"))ok=editor_command(e,jbool(req,"force",false)?"kill-emacs":"save-buffers-kill-terminal",NULL,1,false);
    else return failure("Unknown operation");
    json_object *response=json_object_new_object();json_object_object_add(response,"ok",json_object_new_boolean(ok));if(!ok)json_set_string(response,"error",e->message);
    echo_id(response,req);if(result)json_object_object_add(response,"result",result);
    /* Recovery warnings are reflected in this response's snapshot and its
     * matching state_id, never patched into an already-hashed view. */
    if(e->safety_mode && !editor_recovery_tick(e,false))json_set_string(response,"recovery_warning",e->message);
    if(!strcmp(op,"hello"))json_set_string(response,"execution_mode",e->safety_mode?"safety":"fast");
    if(!jbool(req,"no_snapshot",false))json_object_object_add(response,"state",editor_snapshot(e,rows,cols));return response;
}
