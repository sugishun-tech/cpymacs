#define _GNU_SOURCE
#include "text.h"
#include <stdlib.h>
#include <string.h>
#include <limits.h>

/* An implicit randomized treap over immutable pieces. All stored offsets are
 * independent of realloc; no node holds a pointer into the append-only store. */
struct Piece {
    Piece *left, *right;
    size_t offset, length, newlines, chars, bytes_sum, lines_sum, chars_sum;
    uint32_t priority;
    unsigned source;
    bool begins_lf, ends_cr, first_lf, last_cr, has_cr;
};
void *xmalloc(size_t n) {
    void *p = malloc(n ? n : 1);
    if (!p) { fputs("cpymacs: out of memory\n", stderr); abort(); }
    return p;
}
void *xrealloc(void *p, size_t n) {
    void *q = realloc(p, n ? n : 1);
    if (!q) { fputs("cpymacs: out of memory\n", stderr); abort(); }
    return q;
}
char *xstrdup(const char *s) { size_t n=strlen(s)+1; char *r=xmalloc(n); memcpy(r,s,n); return r; }
static size_t nb(const Piece *p) { return p ? p->bytes_sum : 0; }
static size_t nl(const Piece *p) { return p ? p->lines_sum : 0; }
static size_t nc(const Piece *p) { return p ? p->chars_sum : 0; }
static const char *data(const Text *t, const Piece *p) { return (p->source ? t->added : t->original) + p->offset; }
/* Pieces are at most 4096 bytes, so a narrow count can be vectorized without
   widening every input byte to size_t. */
static unsigned count_lf(const char *s,size_t n) {
    unsigned count=0;
    for(size_t i=0;i<n;i++)count+=s[i]=='\n';
    return count;
}
static unsigned count_separators(const char *s,size_t n,bool previous_cr) {
    unsigned count=n && (s[0]=='\r' || (s[0]=='\n' && !previous_cr));
    for(size_t i=1;i<n;i++)count+=(unsigned)(s[i]=='\r')+(unsigned)((s[i]=='\n') & (s[i-1]!='\r'));
    return count;
}
static void update(Piece *p) {
    if (p) {
        p->bytes_sum=nb(p->left)+p->length+nb(p->right);
        p->lines_sum=nl(p->left)+p->newlines+nl(p->right)
            -(size_t)(p->left && p->left->last_cr && p->begins_lf)
            -(size_t)(p->right && p->ends_cr && p->right->first_lf);
        p->chars_sum=nc(p->left)+p->chars+nc(p->right);
        p->first_lf=p->left?p->left->first_lf:p->begins_lf;
        p->last_cr=p->right?p->right->last_cr:p->ends_cr;
    }
}
static uint32_t random_next(Text *t) {
    uint32_t x=t->random; x^=x<<13; x^=x>>17; x^=x<<5; return t->random=x;
}
static Piece *node(Text *t, unsigned source, size_t off, size_t n) {
    Piece *p=xmalloc(sizeof(*p)); memset(p,0,sizeof(*p));
    p->source=source; p->offset=off; p->length=n; p->priority=random_next(t);
    const char *s=data(t,p);
    p->begins_lf=s[0]=='\n';p->ends_cr=s[n-1]=='\r';
    /* Pieces never exceed 4096 bytes. Narrow reductions let the compiler
       count more bytes per SIMD lane without widening every byte to size_t. */
    unsigned chars=0,lines=0;
    /* Independent reductions vectorize and remain linear for newline-dense
       documents; repeated memchr calls would cost one function call per LF. */
    for(size_t i=0;i<n;i++) {
        chars+=((unsigned char)s[i]&0xc0)!=0x80;lines+=s[i]=='\n';
    }
    p->chars=chars;p->has_cr=memchr(s,'\r',n)!=NULL;
    if(p->has_cr) {
        unsigned bare_cr=s[n-1]=='\r';
        for(size_t i=0;i+1<n;i++)bare_cr+=s[i]=='\r' && s[i+1]!='\n';
        lines+=bare_cr;
    }
    p->newlines=lines;
    update(p); return p;
}
static Piece *merge(Piece *a, Piece *b) {
    if(!a) return b;
    if(!b) return a;
    if(a->priority>b->priority) { a->right=merge(a->right,b); update(a); return a; }
    b->left=merge(a,b->left); update(b); return b;
}
static void split(Text *t, Piece *p, size_t at, Piece **a, Piece **b) {
    if(!p) { *a=*b=NULL; return; }
    size_t left=nb(p->left);
    if(at<left) {
        split(t,p->left,at,a,&p->left);
        if(p->left && p->left->priority>p->priority) {
            Piece *middle=p->left;p->left=NULL;update(p);*b=merge(middle,p);
        } else {update(p);*b=p;}
    }
    else if(at>left+p->length) {
        split(t,p->right,at-left-p->length,&p->right,b);
        if(p->right && p->right->priority>p->priority) {
            Piece *middle=p->right;p->right=NULL;update(p);*a=merge(p,middle);
        } else {update(p);*a=p;}
    }
    else if(at==left) { *a=p->left; p->left=NULL; update(p); *b=p; }
    else if(at==left+p->length) { *b=p->right; p->right=NULL; update(p); *a=p; }
    else {
        size_t k=at-left;
        const char *s=data(t,p);bool crlf=s[k-1]=='\r' && s[k]=='\n';
        /* Count only the shorter side and reuse the other node. Each new
           fragment needs its own random priority: copying the old priority
           creates long chains after repeated edits in one original piece.
           Ancestors restore heap order when the new fragment rises above them. */
        if(k<=p->length/2) {
            Piece *x=node(t,p->source,p->offset,k);
            p->offset+=k;p->length-=k;p->newlines=p->newlines-x->newlines+(size_t)crlf;p->chars-=x->chars;
            p->begins_lf=data(t,p)[0]=='\n';
            if(x->has_cr)p->has_cr=memchr(data(t,p),'\r',p->length)!=NULL;
            *a=merge(p->left,x);p->left=NULL;update(p);*b=p;
        } else {
            Piece *y=node(t,p->source,p->offset+k,p->length-k);
            p->length=k;p->newlines=p->newlines-y->newlines+(size_t)crlf;p->chars-=y->chars;
            p->ends_cr=s[k-1]=='\r';
            if(y->has_cr)p->has_cr=memchr(data(t,p),'\r',p->length)!=NULL;
            *b=merge(y,p->right);p->right=NULL;update(p);*a=p;
        }
    }
}
/* Removing a temporary insertion should restore the adjacent immutable piece,
 * not leave tiny fragments behind forever. */
static Piece *take_right(Piece **root) {
    Piece *p=*root;
    if(p->right) { Piece *last=take_right(&p->right); update(p); return last; }
    *root=p->left;p->left=NULL;update(p);return p;
}
static Piece *take_left(Piece **root) {
    Piece *p=*root;
    if(p->left) { Piece *first=take_left(&p->left); update(p); return first; }
    *root=p->right;p->right=NULL;update(p);return p;
}
static Piece *join(Piece *a,Piece *b) {
    if(!a)return b;if(!b)return a;
    Piece *last=a,*first=b;
    while(last->right)last=last->right;
    while(first->left)first=first->left;
    if(last->source!=first->source || last->offset+last->length!=first->offset ||
       last->length+first->length>4096)return merge(a,b);
    last=take_right(&a);first=take_left(&b);
    last->newlines+=first->newlines-(size_t)(last->ends_cr && first->begins_lf);
    last->length+=first->length;last->chars+=first->chars;
    last->ends_cr=first->ends_cr;last->has_cr|=first->has_cr;
    if(first->priority>last->priority)last->priority=first->priority;
    free(first);update(last);return merge(merge(a,last),b);
}
static void destroy(Piece *p) { if(p) { destroy(p->left); destroy(p->right); free(p); } }
static Piece *pieces(Text *t,unsigned src,size_t off,size_t n) {
    Piece *r=NULL;
    while(n) {
        size_t m=n>4096 ? 4096 : n;
        const char *s=(src ? t->added : t->original)+off;
        if(m<n) while(m && ((unsigned char)s[m]&0xc0)==0x80) m--;
        r=merge(r,node(t,src,off,m)); off+=m; n-=m;
    }
    return r;
}
void text_init_take(Text *t,char *s,size_t n) {
    memset(t,0,sizeof(*t));t->random=0x9e3779b9u;t->original=s;
    s[n]=0;t->original_len=n;t->root=pieces(t,0,0,n);
}
void text_init(Text *t,const char *s,size_t n) {
    char *owned=xmalloc(n+1);if(n)memcpy(owned,s,n);
    text_init_take(t,owned,n);
}
void text_free(Text *t) { destroy(t->root); free(t->original); free(t->added); memset(t,0,sizeof(*t)); }
size_t text_size(const Text *t) { return nb(t->root); }
size_t text_lines(const Text *t) { return nl(t->root)+1; }
size_t text_chars(const Text *t) { return nc(t->root); }
bool text_boundary(const Text *t,size_t at) { return at<=text_size(t) && (at==text_size(t) || (text_byte(t,at)&0xc0)!=0x80); }
static bool append_at(Piece *p,size_t at,size_t offset,const char *s,size_t n) {
    if(!p)return false;
    size_t left=nb(p->left);
    if(at<=left) { bool ok=append_at(p->left,at,offset,s,n);if(ok)update(p);return ok; }
    if(at>left+p->length) { bool ok=append_at(p->right,at-left-p->length,offset,s,n);if(ok)update(p);return ok; }
    if(at!=left+p->length || !p->source || p->offset+p->length!=offset || p->length+n>4096)return false;
    p->length+=n;
    for(size_t i=0;i<n;i++) {
        p->newlines+=s[i]=='\r' || (s[i]=='\n' && (i?s[i-1]!='\r':!p->ends_cr));
        p->has_cr|=s[i]=='\r';p->chars+=((unsigned char)s[i]&0xc0)!=0x80;
    }
    p->ends_cr=s[n-1]=='\r';update(p);return true;
}
bool text_insert(Text *t,size_t at,const char *s,size_t n) {
    if(!text_boundary(t,at) || !utf8_valid(s,n) || n>SIZE_MAX-t->added_len-1) return false;
    if(!n) return true;
    size_t end=t->added_len+n;
    if(end+1>t->added_cap) {
        /* Callers may insert a slice of the existing append store. Retain its
           offset before realloc invalidates the old source pointer. */
        uintptr_t address=(uintptr_t)s,base=(uintptr_t)t->added;
        bool aliases=t->added && address>=base && address-base<t->added_len;
        size_t source_offset=aliases?(size_t)(address-base):0;
        size_t cap=t->added_cap ? t->added_cap : 4096;
        while(cap<end+1) { if(cap>SIZE_MAX/2) { cap=end+1; break; } cap*=2; }
        t->added=xrealloc(t->added,cap); t->added_cap=cap;
        if(aliases)s=t->added+source_offset;
    }
    memmove(t->added+t->added_len,s,n); t->added[end]=0;
    Piece *a,*b;size_t offset=t->added_len;t->added_len=end;
    if(!append_at(t->root,at,offset,t->added+offset,n)) {
        split(t,t->root,at,&a,&b);
        t->root=merge(merge(a,pieces(t,1,offset,n)),b);
    }
    return true;
}
void text_discard(Piece *inactive) { destroy(inactive); }
void text_exchange(Text *t,size_t at,size_t n,Piece **inactive) {
    Piece *a,*b,*c;
    split(t,t->root,at,&a,&b);
    if(n)split(t,b,n,&b,&c);
    else {c=b;b=NULL;}
    t->root=join(join(a,*inactive),c);
    *inactive=b;
}
bool text_delete(Text *t,size_t at,size_t n) {
    if(at>text_size(t) || n>text_size(t)-at || !text_boundary(t,at) || !text_boundary(t,at+n)) return false;
    if(!n)return true;
    Piece *cut=NULL;text_exchange(t,at,n,&cut);destroy(cut);return true;
}
static void copy_range(const Text *t,const Piece *p,size_t at,size_t n,char **out) {
    if(!p || !n) return;
    size_t l=nb(p->left);
    if(at<l) { size_t m=l-at<n ? l-at : n; copy_range(t,p->left,at,m,out); n-=m; at+=m; }
    if(n && at<l+p->length) {
        size_t k=at>l ? at-l : 0, m=p->length-k<n ? p->length-k : n;
        memcpy(*out,data(t,p)+k,m); *out+=m; n-=m; at+=m;
    }
    if(n) copy_range(t,p->right,at-l-p->length,n,out);
}
void text_copy(const Text *t,size_t at,size_t n,char *out) { if(at<=text_size(t)) { if(n>text_size(t)-at) n=text_size(t)-at; copy_range(t,t->root,at,n,&out); } }
char *text_slice(const Text *t,size_t at,size_t n) {
    if(at>text_size(t)) at=text_size(t);
    if(n>text_size(t)-at) n=text_size(t)-at;
    char *out=xmalloc(n+1); text_copy(t,at,n,out); out[n]=0; return out;
}
unsigned char text_byte(const Text *t,size_t at) {
    const Piece *p=t->root;
    while(p) { size_t l=nb(p->left); if(at<l) p=p->left; else if(at<l+p->length) return (unsigned char)data(t,p)[at-l]; else { at-=l+p->length; p=p->right; } }
    return 0;
}
size_t text_next(const Text *t,size_t at) { size_t n=text_size(t); if(at>=n) return n; do { at++; } while(at<n && (text_byte(t,at)&0xc0)==0x80); return at; }
size_t text_prev(const Text *t,size_t at) { if(at>text_size(t)) at=text_size(t); if(!at) return 0; do { at--; } while(at && (text_byte(t,at)&0xc0)==0x80); return at; }
size_t text_line_start(const Text *t,size_t line) {
    if(!line) return 0;
    if(line>=text_lines(t)) return text_size(t);
    const Piece *p=t->root; size_t off=0;bool previous_cr=false;
    while(p) {
        size_t l=nl(p->left)-(size_t)(p->left && previous_cr && p->left->first_lf);
        if(line<=l) p=p->left;
        else {
            line-=l; off+=nb(p->left);
            if(p->left)previous_cr=p->left->last_cr;
            size_t own=p->newlines-(size_t)(previous_cr && p->begins_lf);
            if(line<=own) {
                const char *s=data(t,p);
                if(!p->has_cr) {
                    const char *end=s+p->length,*next=s+(previous_cr && p->begins_lf?1:0);
                    /* memchr is excellent for ordinary lines, but calling it
                       once for every empty/short line makes dense line maps
                       needlessly slow. Skip blocks using vectorizable counts. */
                    if(p->newlines>p->length/16) {
                        while((size_t)(end-next)>=64) {
                            unsigned count=count_lf(next,64);
                            if(line<=count)break;
                            line-=count;next+=64;
                        }
                    }
                    while(line--)next=(const char *)memchr(next,'\n',(size_t)(end-next))+1;
                    return off+(size_t)(next-s);
                }
                size_t i=0;
                while(p->length-i>=64) {
                    unsigned count=count_separators(s+i,64,previous_cr);
                    if(line<=count)break;
                    line-=count;previous_cr=s[i+63]=='\r';i+=64;
                }
                for(;i<p->length;i++) {
                    if((s[i]=='\r' || (s[i]=='\n' && !previous_cr)) && --line==0) {
                        size_t at=off+i+1;
                        return at+(size_t)(s[i]=='\r' && text_byte(t,at)=='\n');
                    }
                    previous_cr=s[i]=='\r';
                }
            }
            line-=own;off+=p->length;previous_cr=p->ends_cr;p=p->right;
        }
    }
    return text_size(t);
}
size_t text_line_end(const Text *t,size_t line) {
    size_t start=text_line_start(t,line),end=text_line_start(t,line+1);
    if(end<=start)return start;
    unsigned char last=text_byte(t,end-1);
    if(last=='\r')return end-1;
    if(last=='\n') {
        end--;if(end>start && text_byte(t,end-1)=='\r')end--;
    }
    return end;
}
static size_t prefix_chars(const Text *t,size_t at) {
    const Piece *p=t->root; size_t result=0;
    while(p) {
        size_t l=nb(p->left);
        if(at<l) p=p->left;
        else {
            result+=nc(p->left); at-=l;
            if(at<=p->length) {
                if(at==p->length)return result+p->chars;
                if(p->chars==p->length)return result+at;
                const char *s=data(t,p);
                for(size_t i=0;i<at;i++)result+=((unsigned char)s[i]&0xc0)!=0x80;
                return result;
            }
            result+=p->chars; at-=p->length; p=p->right;
        }
    }
    return result;
}
static size_t prefix_lines(const Text *t,size_t at) {
    const Piece *p=t->root;size_t result=0;bool previous_cr=false,following_lf=false;
    while(p) {
        size_t l=nb(p->left);
        if(at<l){following_lf=p->begins_lf;p=p->left;continue;}
        if(p->left) {
            result+=nl(p->left)-(size_t)(previous_cr && p->left->first_lf);
            previous_cr=p->left->last_cr;
        }
        at-=l;
        if(at>=p->length)result+=p->newlines-(size_t)(previous_cr && p->begins_lf);
        else {
            if(!p->newlines)return result;
            const char *s=data(t,p);
            bool between_crlf=s[at]=='\n' && (at?s[at-1]=='\r':previous_cr);
            if(!p->has_cr) {
                /* Each piece is bounded by 4096 bytes. A narrow reduction
                   vectorizes and avoids one memchr call per empty line. */
                if(p->newlines<8) {
                    const char *end=s+at,*next;
                    if(at && previous_cr && p->begins_lf)s++;
                    while((next=memchr(s,'\n',(size_t)(end-s)))!=NULL){result++;s=next+1;}
                } else result+=count_lf(s,at)-(size_t)(at && previous_cr && p->begins_lf);
            } else {
                result+=count_separators(s,at,previous_cr);
            }
            /* A position between CR and LF belongs to the preceding line.
               Check it while this piece and its predecessor are in hand,
               without performing extra root-to-leaf byte lookups. */
            if(between_crlf)result--;
            return result;
        }
        if(at==p->length)return result-(size_t)(p->ends_cr && (p->right?p->right->first_lf:following_lf));
        at-=p->length;previous_cr=p->ends_cr;p=p->right;
    }
    return result;
}
size_t text_line_of(const Text *t,size_t at) {
    if(at>text_size(t))at=text_size(t);
    return prefix_lines(t,at);
}
size_t text_byte_to_char(const Text *t,size_t at) { return prefix_chars(t,at); }
size_t text_char_to_byte(const Text *t,size_t ch) {
    const Piece *p=t->root; size_t off=0;
    while(p) {
        size_t l=nc(p->left);
        if(ch<l) p=p->left;
        else {
            ch-=l; off+=nb(p->left);
            if(ch<=p->chars) {
                if(p->chars==p->length)return off+ch;
                const char *s=data(t,p);
                for(size_t i=0;i<p->length;i++) if(((unsigned char)s[i]&0xc0)!=0x80) { if(!ch) return off+i; ch--; }
                return off+p->length;
            }
            ch-=p->chars; off+=p->length; p=p->right;
        }
    }
    return off;
}
/* Scan the immutable pieces directly. KMP carries a partial match across
 * arbitrary piece seams; first-byte skipping makes long misses inexpensive
 * without sacrificing its linear worst-case bound on repetitive input. */
typedef struct {
    const char *needle;
    size_t length, matched, *prefix;
    bool backward;
} TextSearch;
static const char *last_byte(const char *s,size_t n,unsigned char c) {
    return memrchr(s,c,n);
}
static size_t search_bytes(const char *s,size_t n,size_t base,TextSearch *search) {
    size_t m=search->length,j=search->matched;
    const char *needle=search->needle;
    if(m==1) {
        const char *at=search->backward?last_byte(s,n,(unsigned char)needle[0]):memchr(s,(unsigned char)needle[0],n);
        return at?base+(size_t)(at-s):SIZE_MAX;
    }
    /* A match can finish only on its final byte (its first byte in reverse).
       If a whole piece lacks that byte, no incoming partial match can finish
       here. Only the last m-1 scanned bytes can influence the next piece.
       This avoids walking repetitive prefixes byte by byte without changing
       KMP's worst-case linear bound or allocating a flattened text copy. */
    if(n>=m && !memchr(s,(unsigned char)needle[search->backward?0:m-1],n)) {
        if(!search->backward){size_t skip=n-(m-1);s+=skip;base+=skip;}
        n=m-1;j=0;
    }
    if(search->backward) {
        size_t i=n;
        while(i) {
            if(!j){const char *at=last_byte(s,i,(unsigned char)needle[m-1]);if(!at)break;i=(size_t)(at-s)+1;}
            char c=s[--i];while(j && c!=needle[m-1-j])j=search->prefix[j-1];
            if(c==needle[m-1-j])j++;
            if(j==m)return base+i;
        }
    } else {
        size_t i=0;
        while(i<n) {
            if(!j){const char *at=memchr(s+i,(unsigned char)needle[0],n-i);if(!at)break;i=(size_t)(at-s);}
            char c=s[i++];while(j && c!=needle[j])j=search->prefix[j-1];
            if(c==needle[j])j++;
            if(j==m)return base+i-m;
        }
    }
    search->matched=j;return SIZE_MAX;
}
static size_t search_range(const Text *t,const Piece *p,size_t base,size_t start,size_t end,TextSearch *search) {
    if(!p || base>=end || base+nb(p)<=start)return SIZE_MAX;
    size_t own=base+nb(p->left),right=own+p->length,result;
    if(search->backward)result=search_range(t,p->right,right,start,end,search);
    else result=search_range(t,p->left,base,start,end,search);
    if(result!=SIZE_MAX)return result;
    size_t a=start>own?start:own,z=end<right?end:right;
    if(a<z){result=search_bytes(data(t,p)+a-own,z-a,a,search);if(result!=SIZE_MAX)return result;}
    if(search->backward)return search_range(t,p->left,base,start,end,search);
    return search_range(t,p->right,right,start,end,search);
}
size_t text_find(const Text *t,const char *needle,size_t start,bool backward) {
    size_t m=strlen(needle),size=text_size(t);if(start>size)start=size;
    if(!m)return start;
    if(m>(backward?start:size-start))return SIZE_MAX;
    TextSearch search={.needle=needle,.length=m,.backward=backward};
    size_t small_prefix[256];
    if(m>1) {
        if(m>SIZE_MAX/sizeof(size_t))return SIZE_MAX;
        search.prefix=m<=sizeof small_prefix/sizeof small_prefix[0]?small_prefix:xmalloc(m*sizeof(size_t));
        search.prefix[0]=0;
        for(size_t i=1,j=0;i<m;i++) {
            char c=needle[backward?m-1-i:i];
            while(j && c!=needle[backward?m-1-j:j])j=search.prefix[j-1];
            if(c==needle[backward?m-1-j:j])j++;search.prefix[i]=j;
        }
    }
    size_t result=search_range(t,t->root,0,backward?0:start,backward?start:size,&search);
    if(search.prefix && search.prefix!=small_prefix)free(search.prefix);
    return result;
}
typedef struct {
    FILE *file;
    bool crlf,previous_cr;
    char converted[16384];
    size_t used;
} TextWriter;
static bool flush_writer(TextWriter *writer) {
    if(writer->used && fwrite(writer->converted,1,writer->used,writer->file)!=writer->used)return false;
    writer->used=0;return true;
}
static bool write_piece(const Text *t,const Piece *p,TextWriter *writer) {
    if(!p) return true;
    if(!write_piece(t,p->left,writer)) return false;
    const char *s=data(t,p);
    if(!writer->crlf) {
        /* Retained edits can leave tens of thousands of tiny pieces. Pack
           those writes while streaming full-size original blocks directly. */
        if(p->length>=4096) {
            if(!flush_writer(writer) || fwrite(s,1,p->length,writer->file)!=p->length)return false;
        } else {
            if(writer->used+p->length>sizeof writer->converted && !flush_writer(writer))return false;
            memcpy(writer->converted+writer->used,s,p->length);writer->used+=p->length;
        }
    }
    else {
        /* Clipboard text may already contain CRLF, including a pair split
           between pieces. Convert only bare LF and stream in bounded chunks. */
        for(size_t i=0;i<p->length;i++) {
            if(writer->used+2>sizeof writer->converted) {
                if(!flush_writer(writer))return false;
            }
            if(s[i]=='\n' && !writer->previous_cr)writer->converted[writer->used++]='\r';
            writer->converted[writer->used++]=s[i];writer->previous_cr=s[i]=='\r';
        }
    }
    return write_piece(t,p->right,writer);
}
bool text_write(const Text *t,FILE *f,bool crlf) {
    TextWriter writer={.file=f,.crlf=crlf};
    return write_piece(t,t->root,&writer) && flush_writer(&writer);
}
uint32_t utf8_decode(const char *s,size_t n,size_t *used) {
    *used=1; if(!n) return 0;
    const unsigned char *p=(const unsigned char *)s; uint32_t c=p[0]; size_t k;
    if(c<0x80) return c;
    if(c>=0xc2 && c<=0xdf) { k=2; c&=31; }
    else if(c>=0xe0 && c<=0xef) { k=3; c&=15; }
    else if(c>=0xf0 && c<=0xf4) { k=4; c&=7; }
    else return 0xfffd;
    if(n<k) return 0xfffd;
    for(size_t i=1;i<k;i++) { if((p[i]&0xc0)!=0x80) return 0xfffd; c=(c<<6)|(p[i]&63); }
    if((k==3 && c<0x800)||(k==4 && c<0x10000)||c>0x10ffff||(c>=0xd800 && c<=0xdfff)) return 0xfffd;
    *used=k; return c;
}
size_t utf8_complete_prefix(const char *s,size_t n) {
    if(!n)return 0;
    size_t at=n-1;while(at && ((unsigned char)s[at]&0xc0)==0x80)at--;
    if((unsigned char)s[at]>=128){size_t used;utf8_decode(s+at,n-at,&used);if(used==1)return at;}
    return n;
}
bool utf8_valid(const char *s,size_t n) {
    size_t i=0;
    while(i<n) {
        if((unsigned char)s[i]<128) {
            if(!s[i])return false;
            i++;
            /* Skip eight non-NUL ASCII bytes without unaligned loads or
               overreads. Enter only on ASCII, so multibyte text goes straight
               to the decoder rather than repeatedly failing this word test. */
            while(n-i>=sizeof(uint64_t)) {
                uint64_t word;memcpy(&word,s+i,sizeof word);
                const uint64_t high=UINT64_C(0x8080808080808080),ones=UINT64_C(0x0101010101010101);
                if((word&high) || ((word-ones)&~word&high))break;
                i+=sizeof word;
            }
        } else {
            size_t k;utf8_decode(s+i,n-i,&k);if(k==1)return false;i+=k;
        }
    }
    return true;
}
static int check_node(const Text *t,const Piece *p) {
    if(!p) return 1;
    size_t nn=0,cc=0; const char *s=data(t,p);
    for(size_t i=0;i<p->length;i++) { nn+=s[i]=='\r' || (s[i]=='\n' && (!i || s[i-1]!='\r')); cc+=((unsigned char)s[i]&0xc0)!=0x80; }
    size_t lines=nl(p->left)+nn+nl(p->right)
        -(size_t)(p->left && p->left->last_cr && s[0]=='\n')
        -(size_t)(p->right && s[p->length-1]=='\r' && p->right->first_lf);
    return (!p->left || p->left->priority<=p->priority) && (!p->right || p->right->priority<=p->priority)
        && nn==p->newlines && cc==p->chars && p->bytes_sum==nb(p->left)+p->length+nb(p->right)
        && p->lines_sum==lines && p->chars_sum==nc(p->left)+cc+nc(p->right)
        && p->begins_lf==(s[0]=='\n') && p->ends_cr==(s[p->length-1]=='\r')
        && p->has_cr==(memchr(s,'\r',p->length)!=NULL)
        && p->first_lf==(p->left?p->left->first_lf:p->begins_lf)
        && p->last_cr==(p->right?p->right->last_cr:p->ends_cr)
        && check_node(t,p->left) && check_node(t,p->right);
}
int text_check(const Text *t) { return check_node(t,t->root); }
