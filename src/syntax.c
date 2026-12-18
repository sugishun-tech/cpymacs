#include "editor.h"
#include "indent.h"
#include <stdlib.h>
#include <string.h>
#include <ctype.h>

/* Plugins supply lexical policy; scanning and cache invalidation stay in C.
 * Each cached entry is the lexical state at the beginning of a physical line. */
enum { NORMAL, SINGLE, DOUBLE, TRIPLE_SINGLE, TRIPLE_DOUBLE, BLOCK_COMMENT,
       HTML_COMMENT, JINJA_COMMENT, BACKTICK };
enum { LEX_CACHE_LINES=128, LEX_CACHE_LINE_BYTES=8192 };
typedef struct {
    size_t row,length;
    uint64_t revision;
    unsigned state,end;
    char *text;
    json_object *spans;
} CachedLine;
typedef struct {
    const char *text;
    size_t length;
    uint32_t hash;
    int face;
} Word;
typedef struct {
    CachedLine line[LEX_CACHE_LINES];
    Word *words;
    size_t word_capacity;
} LexCache;
static LexCache *lex_cache(Buffer *b) {
    if(!b->lex_cache){b->lex_cache=xmalloc(sizeof(LexCache));memset(b->lex_cache,0,sizeof(LexCache));}
    return b->lex_cache;
}
void editor_lex_destroy(Buffer *b) {
    LexCache *cache=b->lex_cache;if(!cache)return;
    for(size_t i=0;i<LEX_CACHE_LINES;i++){free(cache->line[i].text);if(cache->line[i].spans)json_object_put(cache->line[i].spans);}
    free(cache->words);free(cache);b->lex_cache=NULL;
}
static uint32_t word_hash(const char *s,size_t n) {
    uint32_t hash=UINT32_C(2166136261);
    for(size_t i=0;i<n;i++){hash^=(unsigned char)s[i];hash*=UINT32_C(16777619);}
    return hash;
}
static size_t word_count(const char *list) {
    size_t count=0;const char *p=list?list:"";
    while(*p){while(*p==' ')p++;if(!*p)break;count++;while(*p && *p!=' ')p++;}
    return count;
}
static void add_words(LexCache *cache,const char *list,int face) {
    const char *p=list?list:"";size_t mask=cache->word_capacity-1;
    while(*p){
        while(*p==' ')p++;if(!*p)break;
        const char *start=p;while(*p && *p!=' ')p++;size_t length=(size_t)(p-start);
        uint32_t hash=word_hash(start,length);size_t slot=(size_t)hash&mask;
        while(cache->words[slot].text){
            Word *word=&cache->words[slot];
            if(word->hash==hash && word->length==length && !memcmp(word->text,start,length))break;
            slot=(slot+1)&mask;
        }
        /* Keywords are inserted first and retain precedence over builtins. */
        if(!cache->words[slot].text)cache->words[slot]=(Word){start,length,hash,face};
    }
}
static int word_face(Buffer *b,const char *text,size_t length) {
    LexCache *cache=lex_cache(b);
    if(!cache->words){
        size_t count=word_count(b->syntax.keywords)+word_count(b->syntax.builtins),capacity=4;
        while(capacity<count*2)capacity*=2;
        cache->word_capacity=capacity;cache->words=xmalloc(capacity*sizeof(Word));memset(cache->words,0,capacity*sizeof(Word));
        add_words(cache,b->syntax.keywords,CP_FACE_KEYWORD);add_words(cache,b->syntax.builtins,CP_FACE_BUILTIN);
    }
    uint32_t hash=word_hash(text,length);size_t mask=cache->word_capacity-1,slot=(size_t)hash&mask;
    while(cache->words[slot].text){
        Word *word=&cache->words[slot];
        if(word->hash==hash && word->length==length && !memcmp(word->text,text,length))return word->face;
        slot=(slot+1)&mask;
    }
    return 0;
}
typedef struct {
    json_object *spans;
    size_t first,limit;
} SpanWindow;
static void span(SpanWindow *out,size_t start,size_t end,int style) {
    if(!out || end<=start || end<=out->first || start>=out->limit)return;
    json_object *s=json_object_new_array_ext(3);
    json_object_array_add(s,json_object_new_int64((int64_t)start));json_object_array_add(s,json_object_new_int64((int64_t)end));json_object_array_add(s,json_object_new_int(style));json_object_array_add(out->spans,s);
}
static unsigned scan(Buffer *b,const char *s,size_t n,unsigned state,SpanWindow *out) {
    int kind=b->syntax.kind;if(!kind)return NORMAL;
    size_t i=0;int declaration=0;
    while(i<n) {
        /* Still compute the next line's state past the right edge. */
        if(out && i>=out->limit)out=NULL;
        /* Cold jumps need the state before the viewport, not token faces.
           In NORMAL, only quotes or comment openers can change that state.
           Skip ordinary source bytes with a bounded scan, without copying
           lines or inspecting identifiers/numbers that will never be drawn. */
        if(!out && state==NORMAL) {
            if(kind==1) {
                while(i<n && s[i]!='\'' && s[i]!='"' && s[i]!='#')i++;
            } else {
                bool hash=kind==5 || (kind==2 && !strcmp(b->syntax.name,"php"));
                bool markup=kind==3 || kind==5;
                while(i<n && s[i]!='\'' && s[i]!='"' && s[i]!='/' && s[i]!='`' &&
                      (!hash || s[i]!='#') && (!markup || (s[i]!='<' && s[i]!='{')))i++;
            }
            if(i==n)break;
        }
        size_t start=i;
        if(state!=NORMAL) {
            const char *close=state==TRIPLE_SINGLE?"'''":state==TRIPLE_DOUBLE?"\"\"\"":state==BLOCK_COMMENT?"*/":state==HTML_COMMENT?"-->":state==JINJA_COMMENT?"#}":state==SINGLE?"'":state==DOUBLE?"\"":"`";
            size_t len=strlen(close);bool comment=state==BLOCK_COMMENT || state==HTML_COMMENT || state==JINJA_COMMENT;
            while(i<n) {
                if(i+len<=n && !memcmp(s+i,close,len)){i+=len;state=NORMAL;break;}
                if(!comment && s[i]=='\\' && i+1<n)i+=2;else i++;
            }
            span(out,start,i,comment?2:4);continue;
        }
        if((kind==1 || kind==5 || (kind==2 && !strcmp(b->syntax.name,"php"))) && s[i]=='#') {span(out,i,n,2);return NORMAL;}
        if(kind!=1 && i+2<=n && !memcmp(s+i,"//",2)){span(out,i,n,2);return NORMAL;}
        if(kind!=1 && i+2<=n && !memcmp(s+i,"/*",2)){state=BLOCK_COMMENT;span(out,i,i+2,2);i+=2;continue;}
        if((kind==3 || kind==5) && i+4<=n && !memcmp(s+i,"<!--",4)){state=HTML_COMMENT;span(out,i,i+4,2);i+=4;continue;}
        if((kind==3 || kind==5) && i+2<=n && !memcmp(s+i,"{#",2)){state=JINJA_COMMENT;span(out,i,i+2,2);i+=2;continue;}
        if(s[i]=='\'' || s[i]=='"' || (kind!=1 && s[i]=='`')) {
            char q=s[i];size_t len=1;
            if(kind==1 && i+3<=n && s[i+1]==q && s[i+2]==q){state=q=='\''?TRIPLE_SINGLE:TRIPLE_DOUBLE;len=3;}
            else state=q=='\''?SINGLE:q=='"'?DOUBLE:BACKTICK;
            span(out,i,i+len,4);i+=len;continue;
        }
        if(isdigit((unsigned char)s[i]) && (i==0 || (!isalnum((unsigned char)s[i-1]) && s[i-1]!='_'))) {
            i++;while(i<n && (isalnum((unsigned char)s[i]) || s[i]=='_' || s[i]=='.'))i++;span(out,start,i,7);continue;
        }
        if((kind==3 || kind==5) && s[i]=='<') {
            i++;if(i<n && s[i]=='/')i++;while(i<n && (isalnum((unsigned char)s[i])||s[i]=='-'||s[i]==':'||s[i]=='!'))i++;span(out,start,i,6);continue;
        }
        if((kind==3 || kind==5) && i+2<=n && ((!memcmp(s+i,"{{",2))||(!memcmp(s+i,"}}",2))||(!memcmp(s+i,"{%",2))||(!memcmp(s+i,"%}",2)))){span(out,i,i+2,5);i+=2;continue;}
        if(isalpha((unsigned char)s[i]) || s[i]=='_' || (unsigned char)s[i]>=128) {
            i++;while(i<n && (isalnum((unsigned char)s[i])||s[i]=='_'||(unsigned char)s[i]>=128))i++;
            /* Off-screen lines need only the lexical state. Looking up every
               identifier in both word lists cannot affect that state. */
            if(!out)continue;
            int style=word_face(b,s+start,i-start);
            if(declaration){style=declaration;declaration=0;}
            else if(kind==1){
                if(i-start==3 && !memcmp(s+start,"def",3))declaration=CP_FACE_FUNCTION;
                else if(i-start==5 && !memcmp(s+start,"class",5))declaration=CP_FACE_TYPE;
                if((i-start==4 && (!memcmp(s+start,"True",4)||!memcmp(s+start,"None",4))) || (i-start==5 && !memcmp(s+start,"False",5)))style=CP_FACE_CONSTANT;
            }
            size_t after=i;while(after<n && (s[after]==' '||s[after]=='\t'))after++;
            if(kind!=1 && !style && after<n && s[after]=='(')style=CP_FACE_FUNCTION;
            if(style)span(out,start,i,style);continue;
        }
        if(kind==1 && s[i]=='@') {i++;while(i<n && (isalnum((unsigned char)s[i])||s[i]=='_'||s[i]=='.'))i++;span(out,start,i,3);continue;}
        i++;
    }
    if(state==SINGLE || state==DOUBLE) {
        size_t slashes=0;while(slashes<n && s[n-slashes-1]=='\\')slashes++;
        if(!(slashes&1))state=NORMAL;
    }
    return state;
}
void editor_lex_invalidate(Buffer *b,size_t at) {
    editor_indent_invalidate(b,at);
    if(at<b->column_cache.point)b->column_cache.valid=false;
    if(at<b->seek_cache.point)b->seek_cache.valid=false;
    if(!b->lex_valid)return;
    size_t row=text_line_of(&b->text,at);
    if(b->lex_valid>row+1)b->lex_valid=row+1;
}
static unsigned state_at(Buffer *b,size_t row) {
    if(row+2>b->lex_capacity){size_t cap=b->lex_capacity?b->lex_capacity:256;while(cap<row+2)cap*=2;b->lex_states=xrealloc(b->lex_states,cap);b->lex_capacity=cap;}
    if(!b->lex_valid){b->lex_states[0]=NORMAL;b->lex_valid=1;}
    if(b->lex_valid>row)return b->lex_states[row];
    size_t at=text_line_start(&b->text,b->lex_valid-1),size=text_size(&b->text);
    char chunk[32769];
    while(b->lex_valid<=row) {
        size_t n=size-at;if(n>=sizeof chunk)n=sizeof chunk-1;
        text_copy(&b->text,at,n,chunk);chunk[n]=0;size_t offset=0;
        while(b->lex_valid<=row && offset<n) {
            size_t length=strcspn(chunk+offset,"\r\n"),end=offset+length;
            /* A chunk may end inside a line or between CR and LF. Keep that
               tail for the next block instead of inventing a line break. */
            if(end==n || (chunk[end]=='\r' && end+1==n && at+n<size))break;
            size_t line=b->lex_valid-1;
            b->lex_states[b->lex_valid++]=(unsigned char)scan(b,chunk+offset,length,b->lex_states[line],NULL);
            offset=end+1+(size_t)(chunk[end]=='\r' && chunk[end+1]=='\n');
        }
        at+=offset;
        if(!offset && b->lex_valid<=row) {
            /* Exceptional long/last lines still use one bounded-by-line copy;
               ordinary code needs one tree traversal per 32 KiB block. */
            size_t line=b->lex_valid-1,end=text_line_end(&b->text,line);
            char *s=text_slice(&b->text,at,end-at);
            b->lex_states[b->lex_valid++]=(unsigned char)scan(b,s,end-at,b->lex_states[line],NULL);free(s);
            at=text_line_start(&b->text,line+1);
        }
    }
    return b->lex_states[row];
}
static json_object *line_spans(Buffer *b,size_t row,const char *line,size_t n,
                               size_t first,size_t columns) {
    if(!b->syntax.kind)return json_object_new_array();
    unsigned state=state_at(b,row),end;json_object *a;
    CachedLine *cached=NULL;
    if(n<=LEX_CACHE_LINE_BYTES){
        cached=&lex_cache(b)->line[row%LEX_CACHE_LINES];
    }
    char *owned=NULL;
    bool same=cached && cached->spans && cached->row==row && cached->state==state && cached->length==n;
    /* A viewport refresh at the same revision needs neither a new line copy
       nor a memcmp. After edits, compare bytes to reuse unaffected lines. */
    if(!line && !(same && cached->revision==b->revision))
        line=owned=text_slice(&b->text,text_line_start(&b->text,row),n);
    if(same && (cached->revision==b->revision || !memcmp(cached->text,line,n))){
        a=json_object_get(cached->spans);end=cached->end;
    }else{
        a=json_object_new_array();
        SpanWindow window={a,0,n};
        if(!cached && columns<n){
            /* Cached rows need all spans for later horizontal moves. On a
               long uncached row, create JSON only for potential visibility.
               Each ASCII byte consumes at least one cell, even a tab or a
               control. Allow any number of non-ASCII bytes, including marks
               following the last visible glyph. Keep entire tokens so a
               viewport starting inside a string or identifier is correct. */
            window.first=first;
            for(size_t i=first;i<n;i++)if((unsigned char)line[i]<128){
                if(!columns){window.limit=i;break;}
                columns--;
            }
        }
        end=scan(b,line,n,state,&window);
        if(cached){
            free(cached->text);if(cached->spans)json_object_put(cached->spans);
            cached->text=xmalloc(n+1);memcpy(cached->text,line,n);cached->text[n]=0;
            cached->row=row;cached->length=n;cached->state=state;cached->end=end;cached->spans=json_object_get(a);
        }
    }
    if(cached)cached->revision=b->revision;
    free(owned);
    if(row+1<text_lines(&b->text) && row+1==b->lex_valid) {b->lex_states[row+1]=(unsigned char)end;b->lex_valid++;}
    return a;
}
json_object *editor_line_spans(Buffer *b,size_t row,const char *line,size_t n) {
    return line_spans(b,row,line,n,0,n);
}
json_object *editor_visible_spans(Buffer *b,size_t row,size_t n,size_t first,size_t columns) {
    return line_spans(b,row,NULL,n,first,columns);
}
