#define _POSIX_C_SOURCE 200809L
/* A flat vector of Unicode symbols with full-copy history. No piece table,
 * production movement/width functions or byte-based relocation in the oracle. */
#include "editor.h"
#include <locale.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { LIMIT=512, STEPS=512 };
static const char *const alphabet[]={"a","Z"," ","\t","日","😀","e","\xcc\x81","\r","\n",
                                     "\xe2\x80\x8b","\x1b","é","0","/","👩","\xe2\x80\x8d"};
typedef struct {
    unsigned char symbols[LIMIT];
    size_t count,point,mark;
    bool marked,active;
} Model;
static Model before[STEPS],after[STEPS];
static uint32_t seed=0x71b3925;
static size_t step,operation;
static size_t types[14],writes,edits,undos,redos,selected;
#define CHECK(x) do { if(!(x)){fprintf(stderr,"step=%zu op=%zu seed=%08x line=%d: %s\n", \
    step,operation,seed,__LINE__,#x);exit(1);} } while(0)
static size_t roll(size_t limit) {
    seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;
    return seed%limit;
}
static size_t encode(const Model *m,char *out,size_t *offset) {
    size_t n=0;offset[0]=0;
    for(size_t i=0;i<m->count;i++) {
        const char *s=alphabet[m->symbols[i]];size_t k=strlen(s);
        memcpy(out+n,s,k);n+=k;offset[i+1]=n;
    }
    out[n]=0;return n;
}
static void verify(const Model *m,Buffer *b) {
    size_t offset[LIMIT+1];char raw[4*LIMIT+1],actual[sizeof raw];
    size_t n=encode(m,raw,offset);
    CHECK(text_size(&b->text)==n && text_chars(&b->text)==m->count);
    text_copy(&b->text,0,n,actual);
    CHECK(!memcmp(actual,raw,n));
    CHECK(b->point==offset[m->point] && b->mark==offset[m->mark]);
    CHECK(b->has_mark==m->marked && b->mark_active==m->active);
    CHECK(text_byte_to_char(&b->text,b->point)==m->point);
    CHECK(text_char_to_byte(&b->text,m->mark)==b->mark);
    if(m->active) {
        size_t a=offset[m->mark<m->point?m->mark:m->point];
        size_t z=offset[m->mark>m->point?m->mark:m->point];
        char *s=text_slice(&b->text,a,z-a);
        CHECK(strlen(s)==z-a && !memcmp(s,raw+a,z-a));free(s);selected++;
    }
    size_t lines=1,row=0;
    for(size_t i=0;i<m->count;i++) {
        if(m->symbols[i]!=8 && m->symbols[i]!=9)continue;
        if(m->symbols[i]==8 && i+1<m->count && m->symbols[i+1]==9)i++;
        lines++;if(i<m->point)row++;
    }
    CHECK(text_lines(&b->text)==lines && text_line_of(&b->text,b->point)==row);
    CHECK(text_check(&b->text));
}
static size_t follow(size_t p,size_t a,size_t z,size_t n,bool right) {
    if(p<a || (p==a && !right))return p;
    return a+n+(p>z?p-z:0);
}
static void run(Editor *e,size_t total,const char *path) {
    Model m={0};
    Buffer *b=editor_buffer(e);
    size_t position=0,used=0;
    for(size_t i=0;i<STEPS && step<total;i++,step++) {
        size_t offset[LIMIT+1],part[8];char raw[4*LIMIT+1],patch[32];
        encode(&m,raw,offset);
        size_t a=roll(m.count+1),z=a+roll(m.count-a+1);
        operation=roll(14);
        if(m.count>LIMIT-8){operation=2;a=0;z=m.count;}
        types[operation]++;
        if(operation<=7) {
            Model add={.count=1+roll(5)};
            for(size_t k=0;k<add.count;k++)add.symbols[k]=(unsigned char)roll(sizeof alphabet/sizeof *alphabet);
            bool paste=operation==5;
            if(operation<=1)z=a;
            if(operation==2)add.count=0;
            if(paste){
                a=z=m.point;
                if(m.active){if(m.mark<a)a=m.mark;else z=m.mark;}
            }
            if(operation==6 || operation==7) {
                a=z=m.point;add.count=0;
                if(operation==6 && z<m.count) {
                    if(m.symbols[z++]==8 && z<m.count && m.symbols[z]==9)z++;
                }else if(operation==7 && a) {
                    if(m.symbols[--a]==9 && a && m.symbols[a-1]==8)a--;
                }
            }
            size_t len=encode(&add,patch,part);
            if(operation==6 || operation==7)CHECK(editor_key(e,operation==6?"C-d":"DEL"));
            else {
                e->group++;
                if(paste)CHECK(editor_paste(e,patch));
                else CHECK(editor_replace(e,offset[a],offset[z]-offset[a],patch,len));
            }
            if(a!=z || add.count) {
                before[position]=m;
                memmove(m.symbols+a+add.count,m.symbols+z,m.count-z);
                memcpy(m.symbols+a,add.symbols,add.count);
                m.count=m.count-(z-a)+add.count;
                m.point=follow(m.point,a,z,add.count,true);
                m.mark=follow(m.mark,a,z,add.count,false);m.active=false;
                after[position++]=m;used=position;edits++;
            }
        } else if(operation==8 || operation==9) {
            bool redo=operation==9,possible=redo?position<used:position>0;
            CHECK(editor_key(e,redo?"C-?":"C-/")==possible);
            if(possible){
                if(redo){m=after[position++];redos++;}
                else{m=before[--position];undos++;}
                m.active=false; /* Emacs keyboard mark is deactivated. */
            }
        } else if(operation==10) {
            CHECK(editor_key(e,"C-SPC"));
            if(m.active)m.active=false;
            else {m.mark=m.point;m.marked=m.active=true;}
        } else if(operation==11) {
            CHECK(editor_command(e,"exchange-point-and-mark",NULL,1,false)==m.marked);
            if(m.marked){size_t p=m.point;m.point=m.mark;m.mark=p;m.active=true;}
        } else {
            char index[32];snprintf(index,sizeof index,"%zu",a+1);
            CHECK(editor_command(e,"goto-char",index,1,false));m.point=a;
        }
        verify(&m,b);
        CHECK(b->history_pos==position && b->history_len==used);
        if((i==STEPS-1 || step+1==total) && path) {
            CHECK(editor_save(e,path,false));CHECK(b->state==b->saved_state);
            FILE *file=fopen(path,"rb");CHECK(file);
            size_t n=encode(&m,raw,offset);char disk[sizeof raw];
            CHECK(fread(disk,1,sizeof disk,file)==n && !ferror(file));
            CHECK(!memcmp(disk,raw,n));CHECK(!fclose(file));writes++;
        }
    }
}
int main(int argc,char **argv) {
    size_t total=argc>1?(size_t)strtoul(argv[1],NULL,10):1000000;
    if(argc>2)seed=(uint32_t)strtoul(argv[2],NULL,0);
    printf("seed=0x%x\n",seed);setlocale(LC_ALL,"C.UTF-8");
    char directory[]="/tmp/cpymacs-model-XXXXXX";CHECK(mkdtemp(directory));
    char path[128];snprintf(path,sizeof path,"%s/file",directory);
    while(step<total) {
        Editor e;editor_init(&e);run(&e,total,path);editor_destroy(&e);
        CHECK(!unlink(path));
    }
    CHECK(!rmdir(directory));
    printf("operations=%zu edits=%zu undo=%zu redo=%zu active_selection_checks=%zu verified_files=%zu\n",
           step,edits,undos,redos,selected,writes);
    printf("op_counts");for(size_t i=0;i<14;i++)printf(" %zu",types[i]);puts("");
    return 0;
}
