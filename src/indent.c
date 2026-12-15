#include "indent.h"
#include <ctype.h>
#include <stdlib.h>
#include <string.h>

/* Indentation needs a tolerant lexical parser: the line being edited often is
 * not a complete Python program. Keep the parse state immediately before the
 * current physical line, so edits to that line and a run of TABs never rescan
 * the preceding file. No source text or AST is retained. */
typedef enum {
    ST_NONE,ST_IF,ST_ELIF,ST_ELSE,ST_LOOP,ST_TRY,ST_EXCEPT,ST_FINALLY,
    ST_DEF,ST_CLASS,ST_WITH,ST_MATCH,ST_CASE,ST_CYTHON,ST_STOP,
    ST_RETURN,ST_YIELD,ST_LOOP_STOP
} Statement;
typedef struct {
    size_t header,body;
    Statement kind,family;
    bool body_seen,inline_body;
    bool bare_except,star_except,irrefutable_case;
} Suite;
typedef struct {
    unsigned char opener;
    size_t column,line_indent,statement_indent,first;
} Bracket;
typedef struct {
    Suite *suites;
    size_t suites_len,suites_cap;
    Bracket *brackets;
    size_t brackets_len,brackets_cap,open_count[3];
    bool too_deep;
    unsigned char quote,last;
    bool triple,escape,statement,colon,inline_body,continued;
    Statement kind,family;
    size_t statement_indent,statement_start,previous_indent,continuation_indent;
    bool previous_stop,have_previous,have_continuation;
    bool bare_except,star_except,irrefutable_case;
} Parser;
typedef struct {
    Parser parser;
    size_t at;
    uint64_t revision;
    int indent_width,tab_width;
    bool tabs;
    char mode[80];
    size_t *levels,levels_len,levels_cap;
    size_t cycle_line,cycle_point,index;
    uint64_t cycle_revision,cycle_group;
    bool cycle_valid;
} IndentCache;
typedef struct {
    const Text *text;
    size_t size,start,end;
    unsigned char bytes[8192];
} Reader;

static unsigned char peek(Reader *r,size_t at) {
    if(at>=r->size)return 0;
    if(at<r->start || at>=r->end){
        r->start=at;size_t n=r->size-at;if(n>sizeof r->bytes)n=sizeof r->bytes;
        text_copy(r->text,at,n,(char *)r->bytes);r->end=at+n;
    }
    return r->bytes[at-r->start];
}
static bool identifier(unsigned char c) {
    return c=='_' || (c>='a' && c<='z') || (c>='A' && c<='Z') || (c>='0' && c<='9') || c>=128;
}
static size_t word(Reader *r,size_t at,size_t limit,char out[32]) {
    size_t n=0;
    while(at<limit && identifier(peek(r,at))){if(n<31)out[n++]=(char)peek(r,at);at++;}
    out[n]=0;return at;
}
static bool soft_keyword(Reader *r,size_t at,size_t limit) {
    size_t after_word=at;
    while(at<limit && (peek(r,at)==' ' || peek(r,at)=='\t'))at++;
    unsigned char c=peek(r,at);
    if(c=='=' || c==':' || c=='.' || c==',')return false;
    /* Soft keywords are ordinary identifiers in expressions and assignments.
       Accept a real header, an unfinished bracketed header, or the keyword
       alone; do not steal `case += 1`, `case[0] = 1`, or `case(...)`. */
    bool incomplete=at>after_word && (identifier(c) || c=='\'' || c=='"' || c=='(' || c=='[' || c=='{' || c=='-' || c=='+' || c=='~');
    size_t depth=0;unsigned char quote=0,last=0;bool escape=false,token=false,assignment=false;
    for(;at<limit;at++){
        c=peek(r,at);if(c=='\r' || c=='\n' || (!quote && c=='#'))break;
        if(quote){if(escape)escape=false;else if(c=='\\')escape=true;else if(c==quote)quote=0;continue;}
        if(c==' ' || c=='\t')continue;
        token=true;last=c;
        if(c=='\'' || c=='"'){quote=c;continue;}
        if(c=='(' || c=='[' || c=='{')depth++;
        else if(c==')' || c==']' || c=='}'){if(depth)depth--;}
        else if(c==':' && !depth)return !assignment;
        else if(c=='=' && !depth){
            unsigned char before=at?peek(r,at-1):0,after=at+1<limit?peek(r,at+1):0;
            if(after!='=' && before!='=' && before!='!' && before!='<' && before!='>')assignment=true;
        }
    }
    return !assignment && (!token || depth!=0 || last=='\\' || incomplete);
}
static size_t skip_space(Reader *r,size_t at,size_t limit) {
    while(at<limit && (peek(r,at)==' ' || peek(r,at)=='\t'))at++;
    return at;
}
static void header_details(Reader *r,size_t at,size_t limit,Statement kind,
                           bool *bare,bool *star,bool *irrefutable) {
    *bare=*star=*irrefutable=false;
    if(kind!=ST_EXCEPT && kind!=ST_CASE)return;
    char token[32];at=word(r,at,limit,token);at=skip_space(r,at,limit);
    if(kind==ST_EXCEPT){*bare=peek(r,at)==':';*star=peek(r,at)=='*';return;}
    if(!identifier(peek(r,at)) || isdigit(peek(r,at)))return;
    at=word(r,at,limit,token);
    if(!strcmp(token,"True") || !strcmp(token,"False") || !strcmp(token,"None"))return;
    at=skip_space(r,at,limit);
    if(peek(r,at)==':'){*irrefutable=true;return;}
    /* The common `_ as name` capture is also unconditional. Guards keep a
       wildcard case conditional, so any other following token is left alone. */
    if(strcmp(token,"_"))return;
    at=word(r,at,limit,token);if(strcmp(token,"as"))return;
    at=skip_space(r,at,limit);if(!identifier(peek(r,at)) || isdigit(peek(r,at)))return;
    at=word(r,at,limit,token);at=skip_space(r,at,limit);*irrefutable=peek(r,at)==':';
}
static Statement statement_kind(Reader *r,size_t at,size_t limit,bool cython) {
    char first[32];at=word(r,at,limit,first);
    if(!strcmp(first,"async")){
        while(at<limit && (peek(r,at)==' ' || peek(r,at)=='\t'))at++;
        at=word(r,at,limit,first);(void)at;
    }
    if(!strcmp(first,"if") || (cython && !strcmp(first,"IF")))return ST_IF;
    if(!strcmp(first,"elif") || (cython && !strcmp(first,"ELIF")))return ST_ELIF;
    if(!strcmp(first,"else") || (cython && !strcmp(first,"ELSE")))return ST_ELSE;
    if(!strcmp(first,"for") || !strcmp(first,"while"))return ST_LOOP;
    if(!strcmp(first,"try"))return ST_TRY;
    if(!strcmp(first,"except"))return ST_EXCEPT;
    if(!strcmp(first,"finally"))return ST_FINALLY;
    if(!strcmp(first,"def") || (cython && !strcmp(first,"cpdef")))return ST_DEF;
    if(!strcmp(first,"class"))return ST_CLASS;
    if(!strcmp(first,"with"))return ST_WITH;
    if(!strcmp(first,"match"))return soft_keyword(r,at,limit)?ST_MATCH:ST_NONE;
    if(!strcmp(first,"case"))return soft_keyword(r,at,limit)?ST_CASE:ST_NONE;
    if(!strcmp(first,"return"))return ST_RETURN;
    if(!strcmp(first,"yield"))return ST_YIELD;
    if(!strcmp(first,"break") || !strcmp(first,"continue"))return ST_LOOP_STOP;
    if(!strcmp(first,"raise") || !strcmp(first,"pass"))return ST_STOP;
    if(cython && (!strcmp(first,"cdef") || !strcmp(first,"ctypedef"))){
        while(at<limit && (peek(r,at)==' ' || peek(r,at)=='\t'))at++;
        word(r,at,limit,first);
        if(!strcmp(first,"class") || !strcmp(first,"struct") || !strcmp(first,"union") ||
           !strcmp(first,"enum") || !strcmp(first,"cppclass"))return ST_CLASS;
        return ST_CYTHON;
    }
    return ST_NONE;
}
static bool compound(Statement kind) {return kind>=ST_IF && kind<=ST_CYTHON;}
static bool stops(Statement kind) {return kind==ST_STOP || kind==ST_RETURN || kind==ST_LOOP_STOP;}
static void parser_reset(Parser *p) {
    Suite *s=p->suites;Bracket *b=p->brackets;size_t sc=p->suites_cap,bc=p->brackets_cap;
    memset(p,0,sizeof(*p));p->suites=s;p->suites_cap=sc;p->brackets=b;p->brackets_cap=bc;
}
static void parser_free(Parser *p) {free(p->suites);free(p->brackets);}
static void suite_push(Parser *p,Suite suite) {
    if(p->suites_len==p->suites_cap){p->suites_cap=p->suites_cap?p->suites_cap*2:16;p->suites=xrealloc(p->suites,p->suites_cap*sizeof(*p->suites));}
    p->suites[p->suites_len++]=suite;
}
static unsigned bracket_kind(unsigned char c) {
    return c=='('?0u:c=='['?1u:2u;
}
static void bracket_push(Parser *p,Bracket bracket) {
    p->open_count[bracket_kind(bracket.opener)]++;
    if(p->brackets_len==p->brackets_cap){p->brackets_cap=p->brackets_cap?p->brackets_cap*2:16;p->brackets=xrealloc(p->brackets,p->brackets_cap*sizeof(*p->brackets));}
    p->brackets[p->brackets_len++]=bracket;
}
static size_t advance_column(size_t column,unsigned char c,int tab_width) {
    if(c=='\t')return column+(size_t)tab_width-column%(size_t)tab_width;
    /* UTF-8 continuation bytes do not start another source column. The
       syntax anchors use code points; indentation itself is always ASCII. */
    return column+((c&0xc0)!=0x80);
}
static size_t leading(Reader *r,size_t at,size_t limit,int tab_width,size_t *column) {
    *column=0;
    while(at<limit){unsigned char c=peek(r,at);if(c!=' ' && c!='\t' && c!='\f')break;
        *column=c=='\f'?0:advance_column(*column,c,tab_width);at++;
    }
    return at;
}

/* Scan one physical line, or the fragment up to LIMIT. A fragment is useful
 * for Enter: colons in strings, comments and slices cannot open a suite. */
static size_t scan_line(Parser *p,Reader *r,size_t at,size_t limit,int indent_width,int tab_width,bool cython) {
    if(p->too_deep)return limit;
    size_t start=at,column=0,line_indent=0;
    size_t first=leading(r,at,limit,tab_width,&line_indent);
    unsigned char initial=first<limit?peek(r,first):0;
    bool nonempty=initial && initial!='\r' && initial!='\n' && initial!='#';
    bool continuation=p->quote || p->brackets_len || p->continued || p->statement;
    if(!continuation && nonempty){
        Statement kind=statement_kind(r,first,limit,cython),family=kind;
        for(size_t i=p->suites_len;i;i--)if(p->suites[i-1].header==line_indent){family=p->suites[i-1].family;break;}
        while(p->suites_len && line_indent<=p->suites[p->suites_len-1].header)p->suites_len--;
        if(p->suites_len){Suite *parent=&p->suites[p->suites_len-1];
            if(!parent->body_seen){parent->body=line_indent;parent->body_seen=true;}}
        p->statement=true;p->statement_indent=line_indent;p->statement_start=start;p->kind=kind;
        header_details(r,first,limit,kind,&p->bare_except,&p->star_except,&p->irrefutable_case);
        p->family=(kind==ST_ELIF || kind==ST_ELSE || kind==ST_EXCEPT || kind==ST_FINALLY)?family:kind;
        if(kind==ST_ELIF)p->family=ST_IF;
        if(kind==ST_EXCEPT || kind==ST_FINALLY)p->family=ST_TRY;
        p->last=0;p->colon=p->inline_body=false;p->have_continuation=false;
    } else if(continuation && nonempty && !p->quote) {
        p->continuation_indent=line_indent;p->have_continuation=true;
    }
    bool comment=false;
    for(;at<limit;at++){
        unsigned char c=peek(r,at);
        if(c=='\r' || c=='\n')break;
        if(comment){column=advance_column(column,c,tab_width);continue;}
        if(p->quote){
            if(p->escape){p->escape=false;column=advance_column(column,c,tab_width);continue;}
            if(c=='\\'){p->escape=true;column++;continue;}
            if(c==p->quote && (!p->triple || (at+2<limit && peek(r,at+1)==c && peek(r,at+2)==c))){
                if(p->triple){at+=2;column+=2;}p->quote=0;p->triple=false;p->last='s';
            }
            column=advance_column(column,c,tab_width);continue;
        }
        if(c=='#'){comment=true;column++;continue;}
        if(c==' ' || c=='\t' || c=='\f'){column=c=='\f'?0:advance_column(column,c,tab_width);continue;}
        if(p->brackets_len && c!=')' && c!=']' && c!='}' && c!=','){
            Bracket *open=&p->brackets[p->brackets_len-1];if(open->first==SIZE_MAX)open->first=column;
        }
        if(p->colon && !p->brackets_len)p->inline_body=true;
        if(c=='\'' || c=='"'){
            p->quote=c;p->triple=at+2<limit && peek(r,at+1)==c && peek(r,at+2)==c;
            p->escape=false;if(p->triple){at+=2;column+=2;}p->last='s';
        } else if(c=='(' || c=='[' || c=='{'){
            if(c=='(' && !p->brackets_len && p->kind==ST_CYTHON)p->kind=p->family=ST_DEF;
            if(p->brackets_len>=4096){p->too_deep=true;return limit;}
            bracket_push(p,(Bracket){c,column,line_indent,p->statement_indent,SIZE_MAX});p->last=c;
        } else if(c==')' || c==']' || c=='}'){
            unsigned char open=c==')'?'(':c==']'?'[':'{';
            /* Ignore missing openers in O(1). Discard mismatched inner
               openers as before. Each bracket is popped at most once. */
            if(p->open_count[bracket_kind(open)]) {
                unsigned char popped;
                do {
                    popped=p->brackets[--p->brackets_len].opener;
                    p->open_count[bracket_kind(popped)]--;
                } while(popped!=open);
            }
            p->last=c;
        } else {
            if(c==':' && !p->brackets_len && compound(p->kind)){p->colon=true;p->inline_body=false;}
            p->last=c;
        }
        column=advance_column(column,c,tab_width);
    }
    bool newline=at<limit && (peek(r,at)=='\r' || peek(r,at)=='\n');
    if(p->quote && !p->triple && newline){
        if(!p->escape)p->quote=0; /* recover after an unfinished short string */
        p->escape=false;
    } else if(p->quote && newline)p->escape=false;
    p->continued=!p->quote && !p->brackets_len && p->last=='\\' && !comment;
    if(p->statement && !p->quote && !p->brackets_len && !p->continued){
        p->previous_indent=p->statement_indent;p->previous_stop=stops(p->kind);p->have_previous=true;
        if(p->colon && compound(p->kind)){
            suite_push(p,(Suite){.header=p->statement_indent,.body=p->statement_indent+(size_t)indent_width,
                .kind=p->kind,.family=p->family,.body_seen=p->inline_body,.inline_body=p->inline_body,
                .bare_except=p->bare_except,.star_except=p->star_except,.irrefutable_case=p->irrefutable_case});
        }
        p->statement=false;p->have_continuation=false;
    }
    if(newline){unsigned char ending=peek(r,at++);if(ending=='\r' && at<limit && peek(r,at)=='\n')at++;}
    return at>start?at:limit;
}

bool editor_indent_python(const Buffer *b) {
    return !strcmp(b->mode,"python-mode") || !strcmp(b->mode,"python-ts-mode") || !strcmp(b->mode,"cython-mode");
}
void editor_indent_destroy(Buffer *b) {
    IndentCache *cache=b->indent_cache;if(!cache)return;
    parser_free(&cache->parser);free(cache->levels);free(cache);b->indent_cache=NULL;
}
void editor_indent_invalidate(Buffer *b,size_t at) {
    IndentCache *cache=b->indent_cache;if(!cache)return;
    if(at<cache->at){parser_reset(&cache->parser);cache->at=0;}
    cache->revision=b->revision+1;cache->cycle_valid=false;
}
static IndentCache *checkpoint(Buffer *b,size_t line) {
    IndentCache *cache=b->indent_cache;
    if(!cache){cache=xmalloc(sizeof(*cache));memset(cache,0,sizeof(*cache));b->indent_cache=cache;}
    if(cache->revision!=b->revision || cache->indent_width!=b->indent_width || cache->tab_width!=b->tab_width ||
       cache->tabs!=b->indent_tabs_mode || strcmp(cache->mode,b->mode) || line<cache->at){
        parser_reset(&cache->parser);cache->at=0;cache->cycle_valid=false;
    }
    cache->revision=b->revision;cache->indent_width=b->indent_width;cache->tab_width=b->tab_width;
    cache->tabs=b->indent_tabs_mode;snprintf(cache->mode,sizeof cache->mode,"%s",b->mode);
    Reader reader={.text=&b->text,.size=text_size(&b->text)};
    while(cache->at<line)cache->at=scan_line(&cache->parser,&reader,cache->at,line,
        b->indent_width,b->tab_width,!strcmp(b->mode,"cython-mode"));
    return cache;
}
static void add_level(IndentCache *cache,size_t column) {
    for(size_t i=0;i<cache->levels_len;i++)if(cache->levels[i]==column)return;
    if(cache->levels_len==cache->levels_cap){cache->levels_cap=cache->levels_cap?cache->levels_cap*2:16;cache->levels=xrealloc(cache->levels,cache->levels_cap*sizeof(*cache->levels));}
    size_t i=cache->levels_len++;
    while(i && cache->levels[i-1]>column){cache->levels[i]=cache->levels[i-1];i--;}
    cache->levels[i]=column;
}
static bool branch_matches(Statement kind,bool star,const Suite *suite) {
    if(kind==ST_ELIF)return suite->kind==ST_IF || suite->kind==ST_ELIF;
    if(kind==ST_ELSE)return suite->kind==ST_IF || suite->kind==ST_ELIF || suite->kind==ST_LOOP || suite->kind==ST_EXCEPT;
    if(kind==ST_EXCEPT)return suite->kind==ST_TRY ||
        (suite->kind==ST_EXCEPT && !suite->bare_except && suite->star_except==star);
    if(kind==ST_FINALLY)return suite->kind==ST_TRY || suite->kind==ST_EXCEPT || (suite->kind==ST_ELSE && suite->family==ST_TRY);
    return false;
}
static bool branch_blocked(const Parser *p,size_t index) {
    for(size_t i=index+1;i<p->suites_len;i++)if(p->suites[i].kind==ST_TRY)return true;
    return false;
}
static bool match_exhausted(const Parser *p,size_t index) {
    for(size_t i=index+1;i<p->suites_len;i++)if(p->suites[i].kind==ST_CASE &&
        p->suites[i].header==p->suites[index].body && p->suites[i].irrefutable_case)return true;
    return false;
}
static bool valid_scope(const Parser *p,Statement kind,size_t column) {
    if(kind!=ST_RETURN && kind!=ST_YIELD && kind!=ST_LOOP_STOP)return true;
    for(size_t i=p->suites_len;i;i--){
        const Suite *suite=&p->suites[i-1];if(column<=suite->header)continue;
        if(suite->kind==ST_CLASS)return false;
        if(suite->kind==ST_DEF)return kind!=ST_LOOP_STOP;
        if(suite->kind==ST_LOOP && kind==ST_LOOP_STOP)return true;
        if(suite->kind==ST_EXCEPT && suite->star_except && kind!=ST_YIELD)return false;
    }
    return false;
}
static size_t candidates(Buffer *b,IndentCache *cache,size_t line,size_t current_indent) {
    Parser *p=&cache->parser;cache->levels_len=0;
    Reader reader={.text=&b->text,.size=text_size(&b->text)};size_t ignored;
    size_t first=leading(&reader,line,reader.size,b->tab_width,&ignored);
    unsigned char initial=peek(&reader,first);
    if(p->quote){add_level(cache,current_indent);return current_indent;}
    if(p->brackets_len){
        Bracket *open=&p->brackets[p->brackets_len-1];
        bool closing=(initial==')' && open->opener=='(') || (initial==']' && open->opener=='[') || (initial=='}' && open->opener=='{');
        if(closing){add_level(cache,open->line_indent);add_level(cache,open->column);return open->line_indent;}
        size_t hanging=open->statement_indent+(size_t)b->indent_width;
        add_level(cache,hanging);add_level(cache,open->first==SIZE_MAX?open->column+1:open->first);
        if(p->have_continuation && p->continuation_indent>open->statement_indent)add_level(cache,p->continuation_indent);
        return open->first==SIZE_MAX?hanging:open->first;
    }
    if(p->continued || p->statement){
        size_t hanging=p->statement_indent+(size_t)b->indent_width;add_level(cache,hanging);
        if(p->have_continuation && p->continuation_indent>p->statement_indent){add_level(cache,p->continuation_indent);return p->continuation_indent;}
        return hanging;
    }
    Statement kind=statement_kind(&reader,first,reader.size,!strcmp(b->mode,"cython-mode"));
    if(kind==ST_ELIF || kind==ST_ELSE || kind==ST_EXCEPT || kind==ST_FINALLY || kind==ST_CASE){
        bool bare,star,irrefutable;header_details(&reader,first,reader.size,kind,&bare,&star,&irrefutable);
        size_t best=0;
        for(size_t i=0;i<p->suites_len;i++){
            Suite *suite=&p->suites[i];
            if(branch_blocked(p,i))continue;
            if(kind==ST_CASE?(suite->kind==ST_MATCH && !match_exhausted(p,i)):branch_matches(kind,star,suite)){
                best=kind==ST_CASE?suite->body:suite->header;add_level(cache,best);
            }
        }
        if(cache->levels_len)return best;
        if(kind!=ST_CASE){add_level(cache,current_indent);return current_indent;}
    }
    /* A newly opened suite needs a first statement; dedenting immediately
       would leave invalid Python. An unresolved try also needs a handler. */
    if(p->suites_len && !p->suites[p->suites_len-1].body_seen){
        size_t required=p->suites[p->suites_len-1].body;
        if(!valid_scope(p,kind,required))required=current_indent;
        add_level(cache,required);return required;
    }
    size_t floor=0;
    for(size_t i=0;i<p->suites_len;i++)if(p->suites[i].kind==ST_TRY)floor=p->suites[i].body;
    if(!floor && valid_scope(p,kind,0))add_level(cache,0);
    bool blank=!initial || initial=='\r' || initial=='\n' || initial=='#';
    for(size_t i=0;i<p->suites_len;i++){
        Suite *suite=&p->suites[i];
        if(!suite->inline_body && suite->body>=floor && (suite->kind!=ST_MATCH || (blank && !match_exhausted(p,i))) &&
           valid_scope(p,kind,suite->body))add_level(cache,suite->body);
    }
    if(!cache->levels_len)add_level(cache,current_indent);
    size_t best=p->have_previous?p->previous_indent:0;
    if(p->previous_stop){
        size_t lower=0;for(size_t i=0;i<cache->levels_len;i++)if(cache->levels[i]<best)lower=cache->levels[i];
        best=lower;
    }
    /* In malformed or partially pasted source, choose the nearest legal
       enclosing level instead of inventing deeper indentation. */
    size_t selected=cache->levels[0];
    for(size_t i=0;i<cache->levels_len;i++){if(cache->levels[i]>best)break;selected=cache->levels[i];}
    return selected;
}
static char *indentation(const Buffer *b,size_t column,size_t *length) {
    size_t tabs=b->indent_tabs_mode?column/(size_t)b->tab_width:0;
    size_t spaces=column-tabs*(size_t)b->tab_width;*length=tabs+spaces;
    char *out=xmalloc(*length+1);memset(out,'\t',tabs);memset(out+tabs,' ',spaces);out[*length]=0;return out;
}
bool editor_indent_tab(Editor *e,long count) {
    Buffer *b=editor_buffer(e);
    if(count<0 || count>100000){editor_message(e,"Invalid indentation count");return false;}
    if(!count)return true;
    if(!editor_indent_python(b)){
        size_t n=(b->indent_tabs_mode?1:(size_t)b->indent_width)*(size_t)count;
        char *out=xmalloc(n);memset(out,b->indent_tabs_mode?'\t':' ',n);
        bool ok=editor_insert(e,out,n);free(out);return ok;
    }
    if(b->readonly){editor_message(e,"Buffer is read-only");return false;}
    size_t line=text_line_start(&b->text,text_line_of(&b->text,b->point));
    Reader reader={.text=&b->text,.size=text_size(&b->text)};size_t column;
    size_t first=leading(&reader,line,reader.size,b->tab_width,&column),old_length=first-line;
    IndentCache *cache=checkpoint(b,line);
    /* Whitespace at the start of a continued string belongs to its value. */
    if(cache->parser.too_deep) {
        editor_message(e,"Python indentation nesting exceeds 4096");return false;
    }
    if(cache->parser.quote){cache->cycle_valid=false;return true;}
    bool cycle=cache->cycle_valid && cache->cycle_line==line && cache->cycle_point==b->point &&
        cache->cycle_revision==b->revision && cache->cycle_group+1==e->group &&
        !strcmp(e->last_command,"indent-for-tab-command");
    size_t index=0;
    if(cycle)index=(cache->index+(size_t)count)%cache->levels_len;
    else {
        size_t best=candidates(b,cache,line,column);
        while(index+1<cache->levels_len && cache->levels[index]!=best)index++;
        index=(index+(size_t)count-1)%cache->levels_len;
    }
    size_t length;char *out=indentation(b,cache->levels[index],&length);
    bool same=length==old_length;
    for(size_t i=0;same && i<length;i++)if(peek(&reader,line+i)!=(unsigned char)out[i])same=false;
    uint64_t revision=b->revision;bool ok=true;
    if(!same)ok=editor_replace(e,line,old_length,out,length);
    else if(b->point<=first)b->point=line+length;
    free(out);
    /* User text_changed hooks may edit, undo, or change modes. Never retain
       candidates computed for the pre-hook text in that case. */
    if(ok && b->revision==revision+(same?0:1) && b->indent_cache==cache &&
       cache->indent_width==b->indent_width && cache->tab_width==b->tab_width &&
       cache->tabs==b->indent_tabs_mode && !strcmp(cache->mode,b->mode)){
        cache->cycle_line=line;cache->cycle_point=b->point;cache->cycle_revision=b->revision;
        cache->cycle_group=e->group;cache->cycle_valid=true;cache->index=index;
    } else if(b->indent_cache==cache)cache->cycle_valid=false;
    return ok;
}
bool editor_indent_opens_suite(Buffer *b,size_t point,size_t *header_start) {
    if(!editor_indent_python(b))return false;
    size_t line=text_line_start(&b->text,text_line_of(&b->text,point));
    IndentCache *cache=checkpoint(b,line);Parser copy=cache->parser;
    if(!copy.statement)copy.colon=copy.inline_body=false;
    /* Scanning a fragment must not change the reusable prefix checkpoint. */
    copy.suites=NULL;copy.brackets=NULL;copy.suites_cap=copy.suites_len;copy.brackets_cap=copy.brackets_len;
    if(copy.suites_len){copy.suites=xmalloc(copy.suites_len*sizeof(*copy.suites));memcpy(copy.suites,cache->parser.suites,copy.suites_len*sizeof(*copy.suites));}
    if(copy.brackets_len){copy.brackets=xmalloc(copy.brackets_len*sizeof(*copy.brackets));memcpy(copy.brackets,cache->parser.brackets,copy.brackets_len*sizeof(*copy.brackets));}
    Reader reader={.text=&b->text,.size=text_size(&b->text)};
    scan_line(&copy,&reader,line,point,b->indent_width,b->tab_width,!strcmp(b->mode,"cython-mode"));
    bool opens=!copy.too_deep && copy.suites_len && !copy.quote && !copy.brackets_len &&
        !copy.suites[copy.suites_len-1].body_seen && copy.colon && !copy.inline_body;
    if(opens && header_start)*header_start=copy.statement_start;
    parser_free(&copy);return opens;
}
