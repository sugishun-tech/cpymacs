#include "safety.h"
#include <openssl/evp.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <limits.h>

typedef struct {
    unsigned char digest[32];
    size_t start,end,line,first,count;
    uint32_t codepoint;
    bool fresh;
} RiskLine;
typedef struct {
    RiskLine *lines;
    size_t length,capacity,issues,new_issues;
    unsigned eols;
    bool ok,mixed_new;
} Scan;
typedef struct {
    unsigned char *baseline;
    size_t baseline_length;
    unsigned baseline_eols;
    Scan scan;
    uint64_t revision,approved_revision,reviewed_revision;
    bool cached,approved,reviewed,baseline_known;
} Safety;
typedef struct { uint32_t first,last; } CodepointRange;
/* Generated from the pinned Unicode 17.0 UCD, shared with the independent
 * staged-file checker. This is an inspection policy, not a Unicode ban. */
#include "safety_ranges.h"

bool editor_safety_codepoint(uint32_t c) {
    if(c<128)return c<32?(c!=9 && c!=10 && c!=13):c==127;
    size_t a=0,z=sizeof safety_ranges/sizeof safety_ranges[0];
    while(a<z){size_t m=a+(z-a)/2;if(c<safety_ranges[m].first)z=m;else if(c>safety_ranges[m].last)a=m+1;else return true;}
    return false;
}
const char *editor_safety_reason(uint32_t c) {
    switch(c) {
    case 0x1b:return "ESCAPE / terminal control";
    case 0xa0:return "NO-BREAK SPACE";
    case 0xad:return "SOFT HYPHEN";
    case 0x200b:return "ZERO WIDTH SPACE";
    case 0x200c:return "ZERO WIDTH NON-JOINER";
    case 0x200d:return "ZERO WIDTH JOINER";
    case 0x2028:return "LINE SEPARATOR";
    case 0x2029:return "PARAGRAPH SEPARATOR";
    case 0x2060:return "WORD JOINER";
    case 0xfeff:return "embedded BOM / ZERO WIDTH NO-BREAK SPACE";
    case 0xfffd:return "REPLACEMENT CHARACTER";
    }
    if(c<32 || (c>=0x7f && c<=0x9f))return "control character";
    if(c==0x61c || c==0x200e || c==0x200f || (c>=0x202a && c<=0x202e) || (c>=0x2066 && c<=0x2069))return "bidirectional format control";
    if((c>=0xfe00 && c<=0xfe0f) || (c>=0xe0100 && c<=0xe01ef))return "variation selector";
    if((c>=0xfdd0 && c<=0xfdef) || (c&0xffff)>=0xfffe)return "Unicode noncharacter";
    return "invisible, format or non-ASCII whitespace";
}
typedef struct {const Text *text;size_t start,end;char bytes[32768];} Reader;
static const char *read_at(Reader *r,size_t at,size_t size) {
    size_t need=size-at;if(need>4)need=4;
    if(at<r->start || at+need>r->end) {
        size_t n=size-at;if(n>sizeof r->bytes)n=sizeof r->bytes;
        text_copy(r->text,at,n,r->bytes);r->start=at;r->end=at+n;
    }
    return r->bytes+at-r->start;
}
static bool line_digest(const Text *text,size_t start,size_t end,unsigned char out[32]) {
    EVP_MD_CTX *ctx=EVP_MD_CTX_new();if(!ctx)return false;
    bool ok=EVP_DigestInit_ex(ctx,EVP_sha256(),NULL)==1;char bytes[32768];
    while(ok && start<end) {
        size_t n=end-start;if(n>sizeof bytes)n=sizeof bytes;
        text_copy(text,start,n,bytes);ok=EVP_DigestUpdate(ctx,bytes,n)==1;start+=n;
    }
    unsigned n=0;if(ok)ok=EVP_DigestFinal_ex(ctx,out,&n)==1 && n==32;
    EVP_MD_CTX_free(ctx);return ok;
}
static bool push_line(Scan *scan,const Text *text,RiskLine line) {
    if(!line.count)return true;
    if(scan->length==scan->capacity) {
        size_t cap=scan->capacity?scan->capacity*2:16;
        if(cap<scan->capacity || cap>SIZE_MAX/sizeof(RiskLine))return false;
        RiskLine *p=realloc(scan->lines,cap*sizeof(*p));if(!p)return false;
        scan->lines=p;scan->capacity=cap;
    }
    if(!line_digest(text,line.start,line.end,line.digest))return false;
    scan->lines[scan->length++]=line;scan->issues+=line.count;return true;
}
static int digest_compare(const void *a,const void *b){return memcmp(a,b,32);}
static int line_compare(const void *a,const void *b){return memcmp(((const RiskLine*)a)->digest,((const RiskLine*)b)->digest,32);}
static int position_compare(const void *a,const void *b){size_t x=((const RiskLine*)a)->start,y=((const RiskLine*)b)->start;return (x>y)-(x<y);}
static size_t allowed_lines(const Safety *s,const unsigned char digest[32]) {
    size_t a=0,z=s->baseline_length;
    while(a<z){size_t m=a+(z-a)/2;if(memcmp(s->baseline+32*m,digest,32)<0)a=m+1;else z=m;}
    size_t first=a;z=s->baseline_length;
    while(a<z){size_t m=a+(z-a)/2;if(memcmp(s->baseline+32*m,digest,32)<=0)a=m+1;else z=m;}
    return a-first;
}
static bool scan_text(Buffer *b,Safety *s) {
    Scan *scan=&s->scan;scan->length=scan->issues=scan->new_issues=0;scan->eols=0;scan->ok=false;scan->mixed_new=false;
    size_t size=text_size(&b->text);Reader r={.text=&b->text};RiskLine line={.line=1};
    for(size_t at=0;at<size;) {
        const char *p=read_at(&r,at,size);unsigned char c=(unsigned char)*p;
        if(c>=32 && c<127) {
            size_t n=r.end-at,i=1;while(i<n && (unsigned char)p[i]>=32 && (unsigned char)p[i]<127)i++;
            at+=i;continue;
        }
        if(c=='\r' || c=='\n') {
            size_t width=1;unsigned style=c=='\r'?4u:1u;
            if(c=='\r' && at+1<size && p[1]=='\n'){width=2;style=2;}
            scan->eols|=style;line.end=at;if(!push_line(scan,&b->text,line))return false;
            line=(RiskLine){.start=at+width,.line=line.line+1};at+=width;continue;
        }
        size_t width=1;uint32_t cp=c<128?c:utf8_decode(p,r.end-at,&width);
        if(editor_safety_codepoint(cp)) {
            if(!line.count){line.first=at;line.codepoint=cp;}line.count++;
        }
        at+=width;
    }
    line.end=size;if(!push_line(scan,&b->text,line))return false;
    if(scan->length>1)qsort(scan->lines,scan->length,sizeof(RiskLine),line_compare);
    for(size_t i=0;i<scan->length;) {
        size_t end=i+1;while(end<scan->length && !memcmp(scan->lines[i].digest,scan->lines[end].digest,32))end++;
        size_t allowed=allowed_lines(s,scan->lines[i].digest);
        for(size_t j=i;j<end;j++){scan->lines[j].fresh=j-i>=allowed;if(scan->lines[j].fresh)scan->new_issues+=scan->lines[j].count;}
        i=end;
    }
    if(scan->length>1)qsort(scan->lines,scan->length,sizeof(RiskLine),position_compare);
    bool mixed=(scan->eols&(scan->eols-1))!=0;
    scan->mixed_new=mixed && (scan->eols&~s->baseline_eols)!=0;
    scan->ok=true;return true;
}
static Safety *state(Buffer *b) {
    if(!b->safety)b->safety=calloc(1,sizeof(Safety));return b->safety;
}
static Safety *checked(Buffer *b) {
    Safety *s=state(b);if(!s)return NULL;
    if(!s->cached || s->revision!=b->revision) {
        s->revision=b->revision;s->cached=scan_text(b,s);
    }
    return s;
}
void editor_safety_destroy(Buffer *b) {
    Safety *s=b->safety;if(!s)return;free(s->baseline);free(s->scan.lines);free(s);b->safety=NULL;
}
void editor_safety_baseline(Buffer *b) {
    Safety *s=checked(b);b->safety_baseline_failed=true;
    if(!s || !s->scan.ok || s->scan.length>SIZE_MAX/32)return;
    unsigned char *baseline=NULL;
    if(s->scan.length) {
        baseline=malloc(s->scan.length*32);if(!baseline)return;
        for(size_t i=0;i<s->scan.length;i++)memcpy(baseline+i*32,s->scan.lines[i].digest,32);
        qsort(baseline,s->scan.length,32,digest_compare);
    }
    free(s->baseline);s->baseline=baseline;s->baseline_length=s->scan.length;s->baseline_eols=s->scan.eols;
    s->scan.new_issues=0;s->scan.mixed_new=false;
    for(size_t i=0;i<s->scan.length;i++)s->scan.lines[i].fresh=false;
    s->approved=s->reviewed=false;s->baseline_known=true;b->safety_baseline_failed=false;
}
static bool report_error(Editor *e,Buffer *b,Safety *s) {
    if(!s || !s->scan.ok || b->safety_baseline_failed) {
        editor_message(e,"Safety check could not complete (memory/hash error)");return true;
    }
    return false;
}
bool editor_safety_before_save(Editor *e,Buffer *b) {
    if(!e->safety_mode)return true;
    Safety *s=checked(b);if(report_error(e,b,s))return false;
    if(!s->scan.new_issues && !s->scan.mixed_new)return true;
    if(s->approved && s->approved_revision==b->revision)return true;
    for(size_t i=0;i<s->scan.length;i++)if(s->scan.lines[i].fresh) {
        RiskLine *line=&s->scan.lines[i];
        editor_message(e,"Save blocked: %zu unreviewed special character(s); U+%04X %s at line %zu, byte %zu. M-x safety-check / safety-next; if intended, safety-approve then save",s->scan.new_issues,(unsigned)line->codepoint,editor_safety_reason(line->codepoint),line->line,line->first);return false;
    }
    editor_message(e,"Save blocked: newly mixed LF/CRLF/CR line endings. M-x safety-check; use set-line-ending or safety-approve then save");return false;
}
bool editor_safety_check(Editor *e) {
    Buffer *b=editor_buffer(e);Safety *s=checked(b);if(report_error(e,b,s))return false;
    s->reviewed=true;s->reviewed_revision=b->revision;
    if(!s->baseline_known) {
        editor_message(e,"Safety inspection%s: no recorded baseline; all %zu special character(s) are unreviewed%s. %s",
            e->safety_mode?"":" in fast mode",s->scan.issues,
            s->scan.mixed_new?"; mixed line endings":"",
            e->safety_mode?"safety-next inspects; safety-approve accepts this revision":
                           "Automatic save checks are disabled; safety-next inspects");
        return true;
    }
    for(size_t i=0;i<s->scan.length;i++)if(s->scan.lines[i].fresh) {
        RiskLine *line=&s->scan.lines[i];
        editor_message(e,"Safety: %zu unreviewed / %zu total special character(s)%s; U+%04X %s at line %zu, byte %zu. safety-next inspects; safety-approve accepts this revision",s->scan.new_issues,s->scan.issues,s->scan.mixed_new?"; newly mixed EOLs":"",(unsigned)line->codepoint,editor_safety_reason(line->codepoint),line->line,line->first);return true;
    }
    editor_message(e,"Safety: %zu existing special character(s), %zu unreviewed; %s%s",s->scan.issues,s->scan.new_issues,s->scan.mixed_new?"newly mixed line endings":"no new suspicious lines",s->scan.mixed_new?"; set-line-ending or safety-approve":"");return true;
}
bool editor_safety_approve(Editor *e) {
    if(!e->safety_mode){editor_message(e,"Safety approval is unavailable in fast mode; restart with --safety to enforce save checks");return false;}
    if(plugins_in_hook()){editor_message(e,"Cannot approve safety warnings from an editor hook");return false;}
    Buffer *b=editor_buffer(e);Safety *s=checked(b);if(report_error(e,b,s))return false;
    if(!s->reviewed || s->reviewed_revision!=b->revision){editor_message(e,"Run M-x safety-check for this revision before safety-approve");return false;}
    s->approved=true;s->approved_revision=b->revision;
    editor_message(e,"Safety warnings approved for this exact revision; save now. Any further edit requires review again");return true;
}
bool editor_safety_next(Editor *e) {
    Buffer *b=editor_buffer(e);Safety *s=checked(b);if(report_error(e,b,s))return false;
    if(!s->scan.length){editor_message(e,"No special characters to inspect; use safety-check for line endings");return true;}
    /* Locate the current risky line logarithmically, then scan only the bytes
       after point. Repeated next-inspection on a long line must not rescan all
       earlier characters, which made walking N warnings quadratic. */
    size_t left=0,right=s->scan.length;
    while(left<right) {
        size_t middle=left+(right-left)/2;
        if(s->scan.lines[middle].end<=b->point)left=middle+1;else right=middle;
    }
    RiskLine *chosen=&s->scan.lines[0];size_t best=chosen->first;uint32_t codepoint=chosen->codepoint;
    if(left<s->scan.length) {
        RiskLine *line=&s->scan.lines[left];
        if(line->first>b->point){chosen=line;best=line->first;codepoint=line->codepoint;}
        else {
            Reader reader={.text=&b->text};size_t size=text_size(&b->text);
            bool found=false;
            for(size_t at=text_next(&b->text,b->point);at<line->end;) {
                const char *p=read_at(&reader,at,size);size_t used;
                uint32_t cp=utf8_decode(p,reader.end-at,&used);
                if(editor_safety_codepoint(cp)){chosen=line;best=at;codepoint=cp;found=true;break;}
                at+=used;
            }
            if(!found && left+1<s->scan.length) {
                chosen=&s->scan.lines[left+1];best=chosen->first;codepoint=chosen->codepoint;
            }
        }
    }
    b->point=best;b->mark_active=false;b->goal_valid=false;
    editor_message(e,"%s U+%04X %s at line %zu, byte %zu",
        !s->baseline_known?"UNREVIEWED (no baseline)":chosen->fresh?"UNREVIEWED":"Existing",
        (unsigned)codepoint,editor_safety_reason(codepoint),chosen->line,best);return true;
}
json_object *editor_safety_report(Buffer *b) {
    Safety *s=checked(b);json_object *out=json_object_new_object();
    bool ok=s && s->scan.ok && !b->safety_baseline_failed;
    json_object_object_add(out,"complete",json_object_new_boolean(ok));if(!ok)return out;
    json_object_object_add(out,"revision",json_object_new_int64((int64_t)b->revision));
    json_object_object_add(out,"baseline_known",json_object_new_boolean(s->baseline_known));
    json_object_object_add(out,"special_characters",json_object_new_int64((int64_t)s->scan.issues));
    json_object_object_add(out,"unreviewed_characters",json_object_new_int64((int64_t)s->scan.new_issues));
    json_object_object_add(out,"mixed_endings_new",json_object_new_boolean(s->scan.mixed_new));
    json_object_object_add(out,"eol_mask",json_object_new_int((int)s->scan.eols));
    json_object_object_add(out,"approved",json_object_new_boolean(s->approved && s->approved_revision==b->revision));
    json_object *lines=json_object_new_array();size_t limit=s->scan.length;if(limit>128)limit=128;
    for(size_t i=0;i<limit;i++) {
        RiskLine *line=&s->scan.lines[i];json_object *item=json_object_new_object();char codepoint[16];snprintf(codepoint,sizeof codepoint,"U+%04X",(unsigned)line->codepoint);
        json_object_object_add(item,"line",json_object_new_int64((int64_t)line->line));
        json_object_object_add(item,"byte",json_object_new_int64((int64_t)line->first));
        json_object_object_add(item,"codepoint",json_object_new_string(codepoint));
        json_object_object_add(item,"reason",json_object_new_string(editor_safety_reason(line->codepoint)));
        json_object_object_add(item,"count",json_object_new_int64((int64_t)line->count));
        json_object_object_add(item,"unreviewed",json_object_new_boolean(line->fresh));json_object_array_add(lines,item);
    }
    json_object_object_add(out,"lines",lines);json_object_object_add(out,"truncated",json_object_new_boolean(limit<s->scan.length));return out;
}
