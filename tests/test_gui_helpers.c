#define main cpymacs_gui_main_for_helpers
#include "../src/gui_x11.c"
#undef main
#include <assert.h>

/* These exercise production clipboard/URI/column helpers without an X server.
 * Real selection, menu and drag protocol tests remain in test_frontends.py. */
int main(void) {
    assert(setlocale(LC_ALL,"C.UTF-8"));
    unsigned char bytes[256];for(size_t i=0;i<256;i++)bytes[i]=(unsigned char)i;
    size_t n=0,m=0;char *utf=latin1_to_utf8(bytes,sizeof bytes,&n);assert(utf&&n==384);
    char *latin=utf8_to_latin1(utf,n,&m);assert(latin&&m==sizeof bytes&&!memcmp(latin,bytes,m));free(latin);free(utf);
    assert(!utf8_to_latin1("日本語",strlen("日本語"),&n));
    assert(!utf8_to_latin1("\xc3",1,&n));
    assert(valid_utf8_text("\t\r\n日本語e\xcc\x81",strlen("\t\r\n日本語e\xcc\x81")));
    assert(!valid_utf8_text("\xc0\x80",2));assert(!valid_utf8_text("\xed\xa0\x80",3));
    assert(!valid_utf8_text("\xf4\x90\x80\x80",4));assert(!valid_utf8_text("a\0b",3));
    assert(valid_utf8_text("",0));assert(valid_utf8_text("\xf4\x8f\xbf\xbf",4));
    const char *uri="file:///tmp/a%20b%23%25-%E6%97%A5.py";
    char *path=decode_file_uri(uri,strlen(uri));assert(path&&!strcmp(path,"/tmp/a b#%-日.py"));free(path);
    uri="file://localhost/tmp/local.py";path=decode_file_uri(uri,strlen(uri));assert(path&&!strcmp(path,"/tmp/local.py"));free(path);
    const char *invalid[]={"file://remote/tmp/a","https://example.org/a","file:///tmp/a%00b","file:///tmp/%FF","file:///tmp/%","file:///tmp/%XY","file://",NULL};
    for(size_t i=0;invalid[i];i++)assert(!decode_file_uri(invalid[i],strlen(invalid[i])));
    int width;const char *s="a日本e\xcc\x81z";const char *glyph=glyph_at(s,1,&n,&width);assert(width==2&&n==3&&!memcmp(glyph,"日",n));
    glyph=glyph_at(s,2,&n,&width);assert(width==2&&n==3&&!memcmp(glyph,"日",n));
    glyph=glyph_at(s,5,&n,&width);assert(width==1&&n==3&&!memcmp(glyph,"e\xcc\x81",n));
    glyph=glyph_at(s,7,&n,&width);assert(width==1&&n==1&&*glyph==' ');
    assert(text_columns(s,strlen(s))==7);
    char *view=text_viewport("0123456789abcdefghij",12,8);assert(view&&!strcmp(view,"cdefghij"));free(view);
    view=text_viewport("a日本e\xcc\x81z",2,4);assert(view&&!strcmp(view," 本e\xcc\x81"));assert(text_columns(view,strlen(view))==4);free(view);
    view=text_viewport("a日本e\xcc\x81z",0,2);assert(view&&!strcmp(view,"a "));free(view);
    view=text_viewport("a日本e\xcc\x81z",5,1);assert(view&&!strcmp(view,"e\xcc\x81"));free(view);
    view=text_viewport("\xcc\x81" "abc",0,2);assert(view&&!strcmp(view,"ab"));free(view);
    view=text_viewport("path",0,0);assert(view&&!*view);free(view);
    puts("GUI clipboard encoding, URI validation and display-cell helpers: passed");return 0;
}
