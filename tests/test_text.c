#include "text.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL: %s at line %d\n",#x,__LINE__);exit(1);} } while(0)
static uint32_t seed=0x41cb64a3;
static uint32_t rnd(void){seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;return seed;}
/* Independent reference parser: CRLF is one separator; bare CR and LF each
   end a line. A byte position between CR and LF stays on the old line. */
static size_t reference_lines(const char *s,size_t n,size_t at,size_t *start,size_t *end) {
    size_t row=0,line_start=0;
    for(size_t i=0;i<n;) {
        size_t width=s[i]=='\r'?(i+1<n && s[i+1]=='\n'?2:1):s[i]=='\n'?1:0;
        if(!width){i++;continue;}
        if(i+width>at){if(start)*start=line_start;if(end)*end=i;return row;}
        row++;i+=width;line_start=i;
    }
    if(start)*start=line_start;if(end)*end=n;return row;
}
static void check_line_map(const Text *t,const char *s,size_t n) {
    size_t line_count=reference_lines(s,n,n,NULL,NULL)+1;CHECK(text_lines(t)==line_count);
    for(size_t at=0;at<=n;at++) {
        size_t start,end,row=reference_lines(s,n,at,&start,&end);
        CHECK(text_line_of(t,at)==row);CHECK(text_line_start(t,row)==start);CHECK(text_line_end(t,row)==end);
    }
}
static void check_write(const Text *t,bool crlf,const char *expected,size_t length) {
    FILE *f=tmpfile();CHECK(f);CHECK(text_write(t,f,crlf));CHECK(fflush(f)==0);CHECK(fseek(f,0,SEEK_SET)==0);
    char *actual=malloc(length+1);CHECK(fread(actual,1,length+1,f)==length);CHECK(!memcmp(actual,expected,length));free(actual);CHECK(fclose(f)==0);
}
/* Keep a substantial original buffer alive throughout local edits. The short
   random test below repeatedly shrinks to almost empty and cannot exercise this. */
static void large_mixed_edits(void) {
    static const char pattern[]="abc\r\n日\t\xce\xbb\nXYZ\r\xf0\x9f\x98\x80";
    const size_t repeats=4096,unit=sizeof pattern-1;
    size_t n=repeats*unit,capacity=n+65536;
    char *reference=malloc(capacity);CHECK(reference);
    for(size_t i=0;i<repeats;i++)memcpy(reference+i*unit,pattern,unit);
    reference[n]=0;Text t;text_init(&t,reference,n);
    for(size_t step=0;step<6000;step++) {
        size_t at=rnd()%(n+1);while(at && at<n && ((unsigned char)reference[at]&0xc0)==0x80)at--;
        if(step%3) {
            size_t amount=1+rnd()%unit;
            while(amount<unit && ((unsigned char)pattern[amount]&0xc0)==0x80)amount++;
            if(n+amount+1>capacity){capacity*=2;reference=realloc(reference,capacity);CHECK(reference);}
            CHECK(text_insert(&t,at,pattern,amount));
            memmove(reference+at+amount,reference+at,n-at+1);memcpy(reference+at,pattern,amount);n+=amount;
        } else {
            size_t amount=rnd()%32;if(amount>n-at)amount=n-at;
            while(amount && at+amount<n && ((unsigned char)reference[at+amount]&0xc0)==0x80)amount--;
            CHECK(text_delete(&t,at,amount));memmove(reference+at,reference+at+amount,n-at-amount+1);n-=amount;
        }
        size_t probe=rnd()%(n+1),start,end,row=reference_lines(reference,n,probe,&start,&end);
        CHECK(text_line_of(&t,probe)==row);CHECK(text_line_start(&t,row)==start);CHECK(text_line_end(&t,row)==end);
        if(step%64==0) {
            CHECK(text_check(&t));CHECK(text_size(&t)==n);
            char *actual=text_slice(&t,0,n);CHECK(!memcmp(actual,reference,n+1));free(actual);
        }
    }
    CHECK(text_check(&t));char *actual=text_slice(&t,0,n);CHECK(!memcmp(actual,reference,n+1));free(actual);
    check_write(&t,false,reference,n);text_free(&t);free(reference);
}
static void dense_fragmentation(void) {
    const size_t n=1024*1024,at=107*4096;char *input=malloc(n);CHECK(input);memset(input,'a',n);
    Text t;text_init(&t,input,n);
    for(size_t i=4095;i>0;i--)CHECK(text_insert(&t,at+i,"x",1));
    CHECK(text_check(&t));CHECK(text_size(&t)==n+4095);
    for(size_t i=0;i<8191;i++)CHECK(text_byte(&t,at+i)==(i%2?'x':'a'));
    for(size_t i=4095;i>0;i--)CHECK(text_delete(&t,at+2*i-1,1));
    CHECK(text_size(&t)==n);CHECK(text_check(&t));
    char *actual=text_slice(&t,0,n);CHECK(!memcmp(input,actual,n));free(actual);text_free(&t);free(input);
}
static void validator_boundaries(void) {
    char text[80];const char *invalid[]={"\xff","\xc0\x80","\xed\xa0\x80","\xf4\x90\x80\x80","\xe3\x81","\x80"};
    for(size_t start=0;start<24;start++) {
        memset(text,'a',sizeof text);text[start]=0;CHECK(!utf8_valid(text,sizeof text));
        for(size_t i=0;i<sizeof invalid/sizeof invalid[0];i++) {
            memset(text,'a',sizeof text);size_t n=strlen(invalid[i]);memcpy(text+start,invalid[i],n);
            CHECK(!utf8_valid(text,start+n));CHECK(!utf8_valid(text,sizeof text));
        }
        memset(text,'a',sizeof text);memcpy(text+start,"日\xf0\x9f\x98\x80",7);CHECK(utf8_valid(text,sizeof text));
    }
}
static size_t reference_find(const char *s,size_t n,const char *needle,size_t start,bool backward) {
    size_t m=strlen(needle);if(start>n)start=n;if(!m)return start;
    if(m>(backward?start:n-start))return SIZE_MAX;
    if(backward){for(size_t i=start-m+1;i;)if(!memcmp(s+--i,needle,m))return i;}
    else {const char *at=strstr(s+start,needle);if(at)return (size_t)(at-s);}
    return SIZE_MAX;
}
static void search_piece_boundaries(void) {
    const size_t capacity=20000;char *reference=malloc(capacity);CHECK(reference);
    static const char unit[]="abacaba aaaaab 日\r\n\t日本語 xyz ";
    size_t n=0;while(n+sizeof unit<capacity/2){memcpy(reference+n,unit,sizeof unit-1);n+=sizeof unit-1;}reference[n]=0;
    Text t;text_init(&t,reference,n);
    /* Retained inserts keep realistic non-contiguous original/add pieces. */
    for(size_t step=0;step<1200;step++) {
        size_t at=rnd()%(n+1);while(at && at<n && ((unsigned char)reference[at]&0xc0)==0x80)at--;
        const char *s=step%3?"ab":"日";size_t count=strlen(s);
        if(n+count+1>capacity)break;
        CHECK(text_insert(&t,at,s,count));memmove(reference+at+count,reference+at,n-at+1);memcpy(reference+at,s,count);n+=count;
    }
    const char *needles[]={"","a","b","z","\r","\n","abacaba","aaaaab","not present","日本","日\r\n","\tab","ababababababac"};
    for(size_t step=0;step<12000;step++) {
        size_t start=rnd()%(n+40);const char *needle=needles[rnd()%(sizeof needles/sizeof needles[0])];
        for(int backward=0;backward<2;backward++)
            CHECK(text_find(&t,needle,start,backward!=0)==reference_find(reference,n,needle,start,backward!=0));
    }
    /* A long needle forces heap prefix storage and spans multiple pieces. */
    char long_needle[5000];memcpy(long_needle,reference+3993,sizeof long_needle-1);long_needle[sizeof long_needle-1]=0;
    for(size_t start=0;start<=n;start+=127)for(int backward=0;backward<2;backward++)
        CHECK(text_find(&t,long_needle,start,backward!=0)==reference_find(reference,n,long_needle,start,backward!=0));
    CHECK(text_check(&t));text_free(&t);free(reference);
    /* Worst-case repeated prefix and overlapping matches. */
    text_init(&t,"aaaaaaaabaaaaaaaab",18);
    CHECK(text_find(&t,"aaaaab",0,false)==3);CHECK(text_find(&t,"aaaaab",18,true)==12);
    CHECK(text_find(&t,"aaa",4,true)==1);CHECK(text_find(&t,"aaa",1,false)==1);
    CHECK(text_find(&t,"aaaac",0,false)==SIZE_MAX);CHECK(text_find(&t,"caaaa",18,true)==SIZE_MAX);
    text_free(&t);
}
static void search_skipped_piece_tails(void) {
    /* A piece without the byte that finishes a search can still supply the
       prefix of a match finishing in the next piece, in either direction. */
    const size_t size=16387,lengths[]={2,3,7,255,256,257,4095,4096,4097};
    const size_t positions[]={4094,4095,4096,4097,8190,8191,8192,8193};
    char *raw=xmalloc(size+1);char needle[4098];
    for(size_t p=0;p<sizeof positions/sizeof positions[0];p++) {
        memset(raw,'a',size);raw[positions[p]]='z';raw[size]=0;
        Text t;text_init(&t,raw,size);
        for(size_t i=0;i<sizeof lengths/sizeof lengths[0];i++) {
            size_t n=lengths[i];memset(needle,'a',n);needle[n]=0;
            needle[n-1]='z';
            CHECK(text_find(&t,needle,0,false)==reference_find(raw,size,needle,0,false));
            needle[n-1]='a';needle[0]='z';
            CHECK(text_find(&t,needle,size,true)==reference_find(raw,size,needle,size,true));
        }
        text_free(&t);
    }
    /* Ownership transfer retains the supplied allocation and supports edits. */
    memcpy(raw,"日\r\n",5);Text t;text_init_take(&t,raw,5);
    CHECK(t.original==raw);CHECK(text_lines(&t)==2);CHECK(text_chars(&t)==3);
    CHECK(text_insert(&t,3,"x",1));CHECK(text_check(&t));text_free(&t);
}
/* Exercise the dense/sparse counting paths and CRLF offsets on both sides of
   the immutable 4 KiB boundaries. Keep the independent scalar parser as the
   oracle rather than checking one tree lookup against another. */
static void dense_line_maps(void) {
    const size_t widths[]={1,2,7,8,15,16,17,63,64,65,80,1024,4096};
    const size_t n=3*4096+67;
    char *reference=malloc(n+2);CHECK(reference);
    for(size_t w=0;w<sizeof widths/sizeof widths[0];w++)for(unsigned mode=0;mode<3;mode++) {
        memset(reference,'x',n);size_t width=widths[w];if(mode==1 && width==1)width=2;
        for(size_t at=width-1;at<n;at+=width) {
            reference[at]=mode==2?'\r':'\n';if(mode==1)reference[at-1]='\r';
        }
        /* Create a CRLF whose halves are in different original pieces. */
        for(size_t seam=4096;seam<n;seam+=4096){reference[seam-1]='\r';reference[seam]='\n';}
        reference[n]=0;Text t;text_init(&t,reference,n);
        for(size_t seam=4096;seam<n;seam+=4096) {
            CHECK(text_insert(&t,seam,"!",1));CHECK(text_delete(&t,seam,1));
        }
        CHECK(text_lines(&t)==reference_lines(reference,n,n,NULL,NULL)+1);CHECK(text_check(&t));
        for(size_t probe=0;probe<160;probe++) {
            size_t at=probe<20?4092+probe:probe<40?8188+probe-20:probe==40?0:probe==41?n:rnd()%(n+1);
            size_t start,end,row=reference_lines(reference,n,at,&start,&end);
            CHECK(text_line_of(&t,at)==row);CHECK(text_line_start(&t,row)==start);CHECK(text_line_end(&t,row)==end);
        }
        check_write(&t,false,reference,n);text_free(&t);
    }
    free(reference);
}
static void insert_owned_slice(void) {
    /* Self-copy is valid even when growing added moves its allocation. The
       source must be rebased before copying or updating node statistics. */
    const size_t length=4095;char *source=xmalloc(length+1);
    for(size_t at=0;at<length;at+=5)memcpy(source+at,"日\r\n",5);
    source[length]=0;
    for(unsigned mode=0;mode<3;mode++) {
        Text t;
        if(mode==0)text_init(&t,source,length);
        else {text_init(&t,"",0);CHECK(text_insert(&t,0,source,length));}
        size_t at=mode==2?2030:length,offset=10,amount=100;
        const char *slice=mode==0?t.original+offset:t.added+offset;
        char *expected=xmalloc(length+amount+1);
        memcpy(expected,source,at);memcpy(expected+at,source+offset,amount);
        memcpy(expected+at+amount,source+at,length-at+1);
        CHECK(text_insert(&t,at,slice,amount));CHECK(text_check(&t));
        char *actual=text_slice(&t,0,text_size(&t));CHECK(!memcmp(actual,expected,length+amount+1));
        CHECK(text_lines(&t)==reference_lines(expected,length+amount,length+amount,NULL,NULL)+1);
        free(actual);free(expected);text_free(&t);
    }
    free(source);
}
int main(void) {
    Text t;text_init(&t,"",0);char *reference=malloc(1);reference[0]=0;size_t n=0;
    const char *samples[]={"a","\n"," ","123","\xce\xbb","\xe6\x97\xa5","\xf0\x9f\x98\x80","\t","\xe3\x81\x82\nxyz","\r","\r\n"};
    size_t checks=0;
    for(int step=0;step<60000;step++) {
        size_t at=n?rnd()%(n+1):0;while(at && at<n && ((unsigned char)reference[at]&0xc0)==0x80)at--;
        if(n<15000 && (rnd()%3 || !n)) {
            const char *s=samples[rnd()%(sizeof samples/sizeof samples[0])];size_t len=strlen(s);
            CHECK(text_insert(&t,at,s,len));reference=realloc(reference,n+len+1);memmove(reference+at+len,reference+at,n-at+1);memcpy(reference+at,s,len);n+=len;
        }else{
            size_t z=at+(n>at?rnd()%(n-at+1):0);while(z>at && z<n && ((unsigned char)reference[z]&0xc0)==0x80)z--;
            CHECK(text_delete(&t,at,z-at));memmove(reference+at,reference+z,n-z+1);n-=z-at;
        }
        CHECK(text_size(&t)==n);CHECK(text_check(&t));char *actual=text_slice(&t,0,n);CHECK(!memcmp(actual,reference,n+1));free(actual);
        size_t chars=0,lines=reference_lines(reference,n,n,NULL,NULL)+1;
        for(size_t i=0;i<n;i++)chars+=((unsigned char)reference[i]&0xc0)!=0x80;
        CHECK(text_chars(&t)==chars);CHECK(text_lines(&t)==lines);
        size_t index=chars?rnd()%(chars+1):0,byte=0,ch=0;
        while(byte<n && ch<index){byte++;while(byte<n && ((unsigned char)reference[byte]&0xc0)==0x80)byte++;ch++;}
        CHECK(text_char_to_byte(&t,index)==byte);CHECK(text_byte_to_char(&t,byte)==index);CHECK(text_boundary(&t,byte));
        size_t start,end,row=reference_lines(reference,n,byte,&start,&end);CHECK(text_line_of(&t,byte)==row);
        CHECK(text_line_start(&t,row)==start);CHECK(text_line_end(&t,row)==end);checks+=11;
    }
    CHECK(!text_insert(&t,0,"\xff",1));CHECK(!text_insert(&t,0,"\0",1));
    CHECK(!utf8_valid("\xc0\x80",2));CHECK(!utf8_valid("\xed\xa0\x80",3));CHECK(!utf8_valid("\xf4\x90\x80\x80",4));
    text_free(&t);free(reference);
    /* Contiguous typing should coalesce, yet remain valid after arbitrary splits. */
    text_init(&t,"",0);for(int i=0;i<50000;i++)CHECK(text_insert(&t,text_size(&t),"x",1));CHECK(text_size(&t)==50000);CHECK(text_check(&t));text_free(&t);
    /* A preexisting CRLF is never changed to CRCRLF, even across piece seams;
       lone CR, trailing whitespace and absence of final LF remain literal. */
    const char raw[]="a\rX\nb\nc\rd \t";
    text_init(&t,raw,sizeof raw-1);CHECK(text_delete(&t,2,1));
    const char literal[]="a\r\nb\nc\rd \t",dos[]="a\r\nb\r\nc\rd \t";
    check_write(&t,false,literal,sizeof literal-1);check_write(&t,true,dos,sizeof dos-1);text_free(&t);
    char *boundary=malloc(8200);memset(boundary,'x',8200);boundary[4095]='\r';boundary[4096]='\n';
    text_init(&t,boundary,8200);check_write(&t,true,boundary,8200);
    CHECK(text_lines(&t)==2);CHECK(text_line_start(&t,1)==4097);CHECK(text_line_end(&t,0)==4095);
    CHECK(text_line_of(&t,4096)==0);CHECK(text_line_of(&t,4097)==1);
    CHECK(text_insert(&t,4096,"x",1));CHECK(text_lines(&t)==3);CHECK(text_line_start(&t,1)==4096);CHECK(text_line_start(&t,2)==4098);CHECK(text_check(&t));
    CHECK(text_delete(&t,4096,1));CHECK(text_lines(&t)==2);CHECK(text_line_start(&t,1)==4097);CHECK(text_check(&t));
    text_free(&t);free(boundary);
    text_init(&t,"",0);check_write(&t,true,"",0);CHECK(text_delete(&t,0,0));text_free(&t);
    /* Split, create and remove CRLF at original/add-buffer boundaries. */
    const char *endings[]={"\r\n","\r\r\n","a\rb\r","a\r\nb\nc\rd","\n\r","a\r\nb\r\n"};
    for(size_t i=0;i<sizeof endings/sizeof endings[0];i++) {
        const char *s=endings[i];size_t length=strlen(s);text_init(&t,s,length);check_line_map(&t,s,length);
        for(size_t at=0;at<=length;at++) {
            char changed[64];memcpy(changed,s,at);changed[at]='x';memcpy(changed+at+1,s+at,length-at+1);
            CHECK(text_insert(&t,at,"x",1));check_line_map(&t,changed,length+1);CHECK(text_check(&t));
            CHECK(text_delete(&t,at,1));check_line_map(&t,s,length);CHECK(text_check(&t));
        }
        text_free(&t);
    }
    text_init(&t,"A\rX\nB",5);CHECK(text_delete(&t,2,1));check_line_map(&t,"A\r\nB",4);text_free(&t);
    large_mixed_edits();dense_fragmentation();validator_boundaries();search_piece_boundaries();search_skipped_piece_tails();dense_line_maps();insert_owned_slice();
    printf("PASS: 60000 randomized UTF-8/CR/LF edits, %zu property checks, 6000 large-buffer edits, 50000 contiguous inserts, dense fragmentation, 39 dense/sparse EOL maps, raw EOL/seam/UTF-8 checks, aliased inserts across allocation growth\n",checks);return 0;
}
