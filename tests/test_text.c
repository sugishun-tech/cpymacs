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
    printf("PASS: 60000 randomized UTF-8/CR/LF edits, %zu property checks, 50000 contiguous inserts, raw EOL/seam checks\n",checks);return 0;
}
