#define _DEFAULT_SOURCE
#define _XOPEN_SOURCE 700
#include "editor.h"
#include <dirent.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static size_t component_start(const Editor *e) {
    size_t at=e->input_point;
    while(at && e->input[at-1]!='/')at--;
    return at;
}
static size_t component_end(const Editor *e) {
    return e->input_point+strcspn(e->input+e->input_point,"/");
}
static const char *candidate(json_object *names,size_t index) {
    return json_object_get_string(json_object_array_get_idx(names,index));
}
static int compare_candidates(const void *a,const void *b) {
    return strcmp(json_object_get_string(*(json_object *const *)a),
                  json_object_get_string(*(json_object *const *)b));
}
/* Deprioritize build products on TAB. Keep them available to '?' and when
   they are the only matches. */
static bool ignored_candidate(const char *name,size_t n) {
    static const char *const ignored[]={
        "~",".o",".bin",".lbin",".so",".a",".ln",".blg",".bbl",".elc",".lof",
        ".glo",".idx",".lot",".fmt",".tfm",".class",".fas",".lib",".mem",".x86f",
        ".sparcf",".dfsl",".pfsl",".d64fsl",".p64fsl",".lx64fsl",".lx32fsl",
        ".dx64fsl",".dx32fsl",".fx64fsl",".fx32fsl",".sx64fsl",".sx32fsl",
        ".wx64fsl",".wx32fsl",".fasl",".ufsl",".fsl",".dxl",".lo",".la",".gmo",
        ".mo",".toc",".aux",".cp",".fn",".ky",".pg",".tp",".vr",".cps",".fns",
        ".kys",".pgs",".tps",".vrs",".pyc",".pyo",NULL
    };
    if(name[n-1]=='/'){
        static const char *const dirs[]={"./","../",".git/",".svn/",".hg/",".bzr/","CVS/","_darcs/","_MTN/",NULL};
        for(size_t i=0;dirs[i];i++)if(!strcmp(name,dirs[i]))return true;
        return false;
    }
    for(size_t i=0;ignored[i];i++){
        size_t k=strlen(ignored[i]);
        if(n>k && !strcmp(name+n-k,ignored[i]))return true;
    }
    return false;
}
/* First try literal prefixes. Only if that fails, allow omitted text
   before a separator or at '*'. Keep the matching iterative and bounded
   by this component, including when point is in the middle of a word. */
static bool separator(char c) {
    return c=='-' || c=='_' || c=='.' || c==' ';
}
static bool abbreviated(const char *name,size_t n,const char *input,size_t len) {
    size_t i=0,j=0;
    while(j<len){
        bool gap=(j && separator(input[j])) || input[j]=='*';
        while(j<len && input[j]=='*')j++;
        if(j==len)return true;
        size_t begin=j++;
        while(j<len && input[j]!='*' && !separator(input[j]))j++;
        size_t chunk=j-begin;
        while(chunk<=n-i && memcmp(name+i,input+begin,chunk)){
            if(!gap)return false;
            i++;
        }
        if(chunk>n-i)return false;
        i+=chunk;
    }
    return true;
}
static bool is_directory(DIR *dir,const struct dirent *entry) {
    if(entry->d_type==DT_DIR)return true;
    if(entry->d_type!=DT_UNKNOWN && entry->d_type!=DT_LNK)return false;
    struct stat st;
    return fstatat(dirfd(dir),entry->d_name,&st,0)==0 && S_ISDIR(st.st_mode);
}
/* Expand only unambiguous missing directory components, from left to
   right. Never guess across an unreadable directory or a literal file. */
static bool expand_parent(Editor *e,size_t end) {
    char path[CP_PROMPT_MAX],expanded[CP_PROMPT_MAX];
    size_t split=0,used=0;
    const char *base=editor_relative_base(e);
    if(end && e->input[0]=='/'){base="/";split=1;}
    else if(end>=2 && !strncmp(e->input,"~/",2)){
        base=getenv("HOME");if(!base)return false;split=2;
    }
    if(strlen(base)>=sizeof path)return false;
    strcpy(path,base);
    memcpy(expanded,e->input,split);used=split;
    unsigned scans=0;
    while(split<end){
        const char *part=e->input+split;
        size_t len=strcspn(part,"/"),at=strlen(path);
        if(at && path[at-1]!='/'){
            if(at+1>=sizeof path)return false;
            path[at++]='/';path[at]=0;
        }
        if(len>=sizeof path-at)return false;
        memcpy(path+at,part,len);path[at+len]=0;
        struct stat st;
        if(stat(path,&st)!=0){
            if(errno!=ENOENT || !len || ++scans>16)return false;
            /* ENOENT also describes a dangling symlink. It is a literal
               directory entry, so never redirect it to a longer sibling. */
            if(lstat(path,&st)==0 || errno!=ENOENT)return false;
            path[at]=0;
            DIR *dir=opendir(at?path:".");if(!dir)return false;
            bool found=false;
            for(;;){
                errno=0;struct dirent *entry=readdir(dir);
                if(!entry){if(errno)found=false;break;}
                const char *name=entry->d_name;
                if(strncmp(name,part,len) || !is_directory(dir,entry))continue;
                size_t n=strlen(name);
                if(found || n>=sizeof path-at || !utf8_valid(name,n)){found=false;break;}
                memcpy(path+at,name,n+1);found=true;
            }
            closedir(dir);if(!found)return false;
        }else if(!S_ISDIR(st.st_mode))return false;
        size_t n=strlen(path+at);
        if(n+1>=sizeof expanded-used)return false;
        memcpy(expanded+used,path+at,n);used+=n;expanded[used++]='/';
        split+=len+1;
    }
    size_t offset=e->input_point-end;
    if(used==end || !editor_input_replace(e,0,end,expanded,used))return false;
    e->input_point+=offset;
    return true;
}
static DIR *open_parent(Editor *e,size_t start) {
    char path[CP_PROMPT_MAX];
    const char *home=getenv("HOME");
    int size;
    if(start>=2 && !strncmp(e->input,"~/",2))
        size=snprintf(path,sizeof path,"%s%.*s",home?home:".",(int)start-1,e->input+1);
    else size=snprintf(path,sizeof path,"%s%.*s",editor_relative_base(e),start?(int)start:1,start?e->input:".");
    if(size<0 || (size_t)size>=sizeof path){errno=ENAMETOOLONG;return NULL;}
    return opendir(path);
}
static json_object *file_candidates(Editor *e,bool allow_expansion) {
    size_t start=component_start(e);
    DIR *dir=open_parent(e,start);
    if(!dir && errno==ENOENT && start && allow_expansion){
        if(!expand_parent(e,start)){
            if(!*e->message)editor_message(e,"No unique directory completion");
            return NULL;
        }
        start=component_start(e);
        dir=open_parent(e,start);
    }
    if(!dir){editor_message(e,"Cannot read directory: %s",strerror(errno));return NULL;}
    size_t end=component_end(e),prefix=e->input_point-start,suffix=end-e->input_point;
    bool directories=editor_directory_prompt(e->prompt_command) || e->input[end]=='/';
    bool partial=false,can_abbreviate=false;
    for(size_t i=0;i<prefix;i++){
        char c=e->input[start+i];
        if(c=='*' || (i && separator(c))){can_abbreviate=true;break;}
    }
    json_object *names=json_object_new_array();
    for(;;){
        errno=0;struct dirent *entry=readdir(dir);
        if(!entry){
            if(errno){editor_message(e,"Cannot read directory: %s",strerror(errno));goto fail;}
            if(!partial && can_abbreviate && !json_object_array_length(names)){
                partial=true;rewinddir(dir);continue;
            }
            break;
        }
        const char *name=entry->d_name;size_t n=strlen(name);
        if(n<suffix || (!partial && n<prefix+suffix) || memcmp(name+n-suffix,e->input+e->input_point,suffix))continue;
        if(partial?!abbreviated(name,n-suffix,e->input+start,prefix):memcmp(name,e->input+start,prefix)!=0)continue;
        if(!utf8_valid(name,n))continue;
        bool isdir=is_directory(dir,entry);
        if(directories && !isdir)continue;
        if(json_object_array_length(names)>=65536){
            editor_message(e,"Too many completions; type a longer prefix");goto fail;
        }
        char item[CP_PROMPT_MAX];
        if(n+(size_t)isdir>=sizeof item){editor_message(e,"Filename too long for minibuffer");goto fail;}
        memcpy(item,name,n);
        if(isdir)item[n++]='/';
        json_object_array_add(names,json_object_new_string_len(item,(int)n));
    }
    closedir(dir);
    if(!json_object_array_length(names)){
        editor_message(e,allow_expansion?"No match":"No completions");json_object_put(names);return NULL;
    }
    json_object_array_sort(names,compare_candidates);
    return names;
fail:
    closedir(dir);json_object_put(names);return NULL;
}
/* Keep the replacement range stable across M-down previews. In particular,
   previewing a directory must not move the next replacement inside it. */
static bool use_candidate(Editor *e,const char *name) {
    size_t n=strlen(name),from=e->completion_from;
    /* A literal entry picked at the start of a relative path must survive
       the home-directory expansion performed on submission. */
    if(!from && editor_filename_prompt(e->prompt_command) &&
       (!strcmp(name,"~") || !strcmp(name,"~/"))){
        name=n==1?"./~":"./~/";n+=2;
    }
    if(e->input[e->completion_to]=='/' && n && name[n-1]=='/')n--;
    if(!editor_input_replace(e,e->completion_from,e->completion_to,name,n))return false;
    e->completion_from=from;e->completion_to=e->input_point;
    return true;
}
/* Commands retain the quick modeline hint. Repeating TAB, requesting help
   or using M-v opens the same selectable grid as the filename prompt. */
static void complete_names(Editor *e,bool list_only) {
    bool commands=!strcmp(e->prompt_command,"execute-extended-command");
    bool repeated=e->completion_tab;
    editor_clear_completions(e);
    json_object *source=commands?editor_command_names(e):json_object_new_array();
    if(!commands){
        for(size_t i=0;i<e->buffer_count;i++)if(*e->buffers[i]->name)
            json_object_array_add(source,json_object_new_string(e->buffers[i]->name));
    }
    json_object *matches=json_object_new_array();
    size_t len=strlen(e->input),common=0;const char *first=NULL;
    char choices[1800]="";
    for(int pass=0;pass<2 && !first;pass++){
        for(size_t i=0;i<json_object_array_length(source);i++){
            const char *name=candidate(source,i);
            if(!pass?strncmp(name,e->input,len)!=0:
                (commands?!abbreviated(name,strlen(name),e->input,len):!strstr(name,e->input)))continue;
            if(!first){first=name;common=strlen(name);}
            else{size_t k=0;while(k<common && first[k]==name[k])k++;common=k;}
            if(strlen(choices)+strlen(name)+3<sizeof choices){
                strcat(choices,name);strcat(choices,"  ");
            }
            json_object_array_add(matches,json_object_get(json_object_array_get_idx(source,i)));
        }
    }
    json_object_put(source);
    if(!first){editor_message(e,"No completions");json_object_put(matches);return;}
    size_t count=json_object_array_length(matches);
    common=utf8_complete_prefix(first,common);
    e->completion_tab=!list_only;
    if(!list_only && (count==1 || (common>len && !strncmp(first,e->input,len)))){
        editor_input_replace(e,0,len,first,common);
        json_object_put(matches);return;
    }
    if(!list_only && commands && !repeated){
        editor_message(e,"%s",choices);json_object_put(matches);return;
    }
    e->completion_from=0;e->completion_to=len;
    json_object_array_sort(matches,compare_candidates);
    editor_show_completions(e,matches);
}
static void complete_file(Editor *e,bool list_only) {
    bool repeated=e->completion_tab;
    editor_clear_completions(e);
    size_t start=component_start(e);
    if(!list_only && !strcmp(e->input+start,"~") && e->input_point==start+1){
        e->completion_tab=editor_input_replace(e,0,start+1,"~/",2);return;
    }
    json_object *names=file_candidates(e,!list_only);if(!names)return;
    e->completion_tab=!list_only;
    e->completion_from=start=component_start(e);
    size_t end=e->completion_to=component_end(e);
    size_t count=json_object_array_length(names),prefix=e->input_point-start,suffix=end-e->input_point;
    if(!list_only){
        size_t matches=0,common=0;const char *first=NULL;
        bool exact=start && !prefix && !suffix;
        for(int pass=0;pass<2 && !matches;pass++){
            for(size_t i=0;i<count;i++){
                const char *name=candidate(names,i);
                size_t n=strlen(name);
                if(!pass && ignored_candidate(name,n))continue;
                if(name[n-1]=='/')n--;
                if(n==prefix+suffix && !memcmp(name,e->input+start,n))exact=true;
                n-=suffix;
                if(!matches){first=name;common=n;}
                else{size_t k=0;while(k<common && k<n && name[k]==first[k])k++;common=k;}
                matches++;
            }
        }
        if(matches==1){
            if(exact && prefix && first[strlen(first)-1]!='/')editor_message(e,"Sole completion");
            use_candidate(e,first);json_object_put(names);return;
        }
        common=utf8_complete_prefix(first,common);
        if(common>prefix && abbreviated(first,common,e->input+start,prefix)){
            editor_input_replace(e,start,e->input_point,first,common);
            json_object_put(names);return;
        }
        if(exact){
            editor_message(e,"Complete, but not unique");
            if(!repeated){json_object_put(names);return;}
        }
    }
    editor_show_completions(e,names);
}
void editor_remember_file(Editor *e) {
    const char *base=editor_relative_base(e);
    if(!*e->input || strlen(base)+strlen(e->input)>=CP_PROMPT_MAX)return;
    char path[CP_PROMPT_MAX];strcpy(path,base);strcat(path,e->input);
    if(e->history_count && !strcmp(path,e->file_history[0]))return;
    size_t limit=sizeof e->file_history/sizeof *e->file_history;
    if(e->history_count==limit)free(e->file_history[--e->history_count]);
    memmove(e->file_history+1,e->file_history,e->history_count*sizeof *e->file_history);
    e->file_history[0]=xstrdup(path);e->history_count++;
}
static void recall_file(Editor *e,bool older) {
    if((older && e->history_index==e->history_count) || (!older && !e->history_index)){
        editor_message(e,older?"Beginning of history":"End of history");return;
    }
    if(!e->history_index){
        strcpy(e->history_draft,e->input);e->history_point=e->input_point;
    }
    if(older)e->history_index++;else e->history_index--;
    if(e->history_index){
        strcpy(e->input,e->file_history[e->history_index-1]);e->input_point=strlen(e->input);
    }else{
        strcpy(e->input,e->history_draft);e->input_point=e->history_point;
    }
    if(e->completions)editor_completion_edited(e);
}

/* Track replacement boundaries at edit time. Pure motion such as C-a
   must not retarget an existing preview to the first path component. */
void editor_completion_edited(Editor *e) {
    bool file=editor_filename_prompt(e->prompt_command);
    e->completion_from=file?component_start(e):0;
    e->completion_to=file?component_end(e):strlen(e->input);
}

static bool insert_choice(Editor *e) {
    size_t i=editor_completion_at(e->completion.buffer);
    if(i==SIZE_MAX){editor_message(e,"No completion here");return false;}
    return use_candidate(e,candidate(e->completions,i));
}

static void window_key(Editor *e,const char *key) {
    CompletionWindow *w=&e->completion;
    int last=e->pane_count-1;
    if(!strcmp(key,"o")){
        PaneRect rects[CP_MAX_PANES];
        editor_window_rects(e,e->rows,e->cols,rects);
        int next=w->focused || w->body?e->active_pane+1:0;
        while(next<=last && !rects[next].visible)next++;
        editor_completion_select(e,next>last?-1:next);
    }else if(strlen(key)==1 && *key>='0' && *key<='3'){
        editor_completion_arrange(e,*key);
    }else if(strcmp(key,"C-g"))editor_message(e,"C-x %s is undefined",key);
}

/* Return false for ordinary minibuffer editing and for a completed file
   handed to the original callback. Directory selection resumes input. */
bool editor_completion_key(Editor *e,const char **key,bool file) {
    const char *k=*key;
    CompletionWindow *w=&e->completion;
    bool backward=!strcmp(k,"<backtab>"),tab=backward || !strcmp(k,"TAB");
    bool enter=!strcmp(k,"RET") || !strcmp(k,"C-j"),accept=!strcmp(k,"M-RET");
    bool focus=!strcmp(k,"M-v") || !strcmp(k,"<prior>");
    bool preview=!strcmp(k,"M-<down>") || !strcmp(k,"M-<up>");
    if(e->completion_quote){
        e->completion_quote=false;
        if(!strcmp(k,"C-g"))return false;
        if(tab)k="\t";
        else if(enter)k="\n";
        else if(strlen(k)>1 && (unsigned char)*k<128){
            editor_message(e,"Quote a character, TAB or RET");return true;
        }
        editor_input_replace(e,e->input_point,e->input_point,k,strlen(k));return true;
    }
    if(e->completion_cx){
        e->completion_cx=false;window_key(e,k);return true;
    }
    if(!strcmp(k,"C-x")){
        e->completion_tab=false;e->completion_cx=true;editor_message(e,"C-x-");return true;
    }
    if(w->body){
        editor_prompt_buffer_key(e,k);return true;
    }
    if(!tab)e->completion_tab=false;
    if(!e->completions && (focus || preview || accept)){
        if(file)complete_file(e,true);else complete_names(e,true);
        if(!e->completions)return true;
    }
    if(e->completions){
        Buffer *b=w->buffer;
        Pane *p=&e->panes[e->pane_count-1];
        if(focus && !w->focused){
            if(!b->point)b->point=b->completion_list[0].start;
            p->point=b->point;editor_completion_select(e,e->pane_count-1);return true;
        }
        if(preview){
            editor_completion_move(b,k);p->point=b->point;
            insert_choice(e);return true;
        }
        if((enter && w->focused) || accept){
            if(!insert_choice(e))return true;
            const char *name=candidate(e->completions,editor_completion_at(b));
            bool directory=file && name[strlen(name)-1]=='/';
            editor_clear_completions(e);
            if(directory)return true;
            *key="RET";return false;
        }
        if(w->focused){
            if(!strcmp(k,"q") || !strcmp(k,"z") || !strcmp(k,"C-g")){
                editor_clear_completions(e);
                if(*k=='z'){
                    editor_drop_buffer(e,b);editor_completion_select(e,e->active_pane);
                }
            }else if(focus || !strcmp(k,"C-v") || !strcmp(k,"<next>") || !strcmp(k," ") || !strcmp(k,"DEL")){
                editor_completion_scroll(e,focus || !strcmp(k,"DEL"),false);
            }else if(!editor_completion_move(b,k)){
                editor_prompt_buffer_key(e,k);
                if(!strcmp(k,"M->")){
                    PaneRect rects[CP_MAX_PANES];
                    editor_window_rects(e,e->rows,e->cols,rects);
                    int rows=rects[e->active_pane].height-1;
                    size_t lines=text_lines(&b->text);
                    if(rows>2 && lines>p->top+(size_t)rows)p->top=lines-(size_t)rows+2;
                }
            }
            return true;
        }
        if(tab && e->completion_tab){
            editor_completion_scroll(e,backward,true);return true;
        }
        if(!strcmp(k,"C-M-v") || !strcmp(k,"M-C-v") || !strcmp(k,"C-M-S-v")){
            editor_completion_scroll(e,!strcmp(k,"C-M-S-v"),false);return true;
        }
        if(!strcmp(k,"C-v")){editor_message(e,"End of buffer");return true;}
    }
    if(enter || !strcmp(k,"C-g"))editor_clear_completions(e);
    if(tab || !strcmp(k,"?")){
        if(file)complete_file(e,!tab);else complete_names(e,!tab);
        return true;
    }
    if(!strcmp(k,"C-q")){
        e->completion_quote=true;editor_message(e,"Quoted insert");return true;
    }
    if(!strcmp(k,"M-<")){e->input_point=0;return true;}
    if(!strcmp(k,"M->")){e->input_point=strlen(e->input);return true;}
    if(!file)return false;
    if(!strcmp(k,"M-p") || !strcmp(k,"<up>")){recall_file(e,true);return true;}
    if(!strcmp(k,"M-n") || !strcmp(k,"<down>") || !strcmp(k,"<next>")){recall_file(e,false);return true;}
    if(enter)*key="RET";
    return false;
}
