#define _GNU_SOURCE
#include "term_style.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); exit(1); } } while (0)
static const uint32_t cyberpunk[CP_COLOR_COUNT] = CP_CYBERPUNK_COLORS;
static uint32_t random32(void) {
    static uint32_t state = 0x134892;
    state ^= state << 13; state ^= state >> 17; state ^= state << 5;
    return state;
}
static double check_palette(const uint32_t source[CP_COLOR_COUNT]) {
    TermPalette palette = {0};
    term_palette_update(&palette, source);
    CHECK(palette.initialized);
    CHECK(!memcmp(palette.source, source, sizeof palette.source));
    double minimum = 21.0;
    for (int i=0; i<TERM_FACE_COUNT; ++i) {
        TermFace *f = &palette.face[i];
        double rgb = term_contrast(f->fg, f->bg);
        double indexed = term_contrast(term_index_rgb(f->fg256), term_index_rgb(f->bg256));
        int base = i & ~CP_FACE_SELECTION_MASK;
        if (base >= CP_COLOR_COUNT) base = 0;
        if (base == CP_FACE_COMMENT) CHECK(f->fg == source[CP_FACE_COMMENT]);
        if (i == CP_FACE_DEFAULT) { CHECK(f->fg == source[0]); CHECK(f->bg == source[1]); }
        if (i == CP_FACE_CURSOR) { CHECK(f->bg == source[10]); CHECK(f->fg == source[1]); }
        if (i == CP_FACE_MODELINE) { CHECK(f->fg == source[17]); CHECK(f->bg == source[9]); }
        if (i == CP_FACE_MODELINE_INACTIVE) { CHECK(f->fg == source[16]); CHECK(f->bg == source[15]); }
        if (i == CP_FACE_SELECTED + CP_FACE_KEYWORD) { CHECK(f->fg == source[5]); CHECK(f->bg == source[8]); }
        if (i == CP_FACE_MOUSE_SELECTED + CP_FACE_KEYWORD) { CHECK(f->fg == source[5]); CHECK(f->bg == source[20]); }
        if (i == CP_FACE_SEARCH) { CHECK(f->fg == source[1]); CHECK(f->bg == source[CP_FACE_SEARCH]); CHECK(f->reverse); }
        if (i == CP_FACE_SEARCH_OTHER) { CHECK(f->fg == source[0]); CHECK(f->bg == source[CP_FACE_SEARCH_OTHER]); CHECK(f->reverse); }
        if (i == CP_FACE_ERROR) { CHECK(f->fg == source[CP_FACE_ERROR]); CHECK(f->bg == source[1]); CHECK(!f->reverse); }
        CHECK(f->fg256 >= 16 && f->fg256 <= 255);
        CHECK(f->bg256 >= 16 && f->bg256 <= 255);
        if (rgb < minimum) minimum = rgb;
        if (indexed < minimum) minimum = indexed;
        for (int m=TERM_COLORS_AUTO; m<=TERM_COLORS_MONO; ++m) {
            char *text=NULL; size_t length=0; FILE *stream=open_memstream(&text,&length);
            CHECK(stream); term_face_write(stream,&palette,(TermColors)m,i); CHECK(!fclose(stream));
            CHECK(!strstr(text,"\033]")); /* No OSC writes, including global palette/cursor. */
            CHECK(!strstr(text,"\033[1m")); CHECK(!strstr(text,"\033[2m"));
            CHECK((strstr(text,"38;2;") != NULL) == (m==TERM_COLORS_RGB));
            CHECK((strstr(text,"38;5;") != NULL) == (m==TERM_COLORS_AUTO || m==TERM_COLORS_256));
            CHECK(!strstr(text,"\033[4m")); CHECK(!strstr(text,"\033[0;4m"));
            CHECK(!strstr(text,"\033[21m")); CHECK(!strstr(text,"\033[0;21m"));
            CHECK(!strstr(text,"\033[0;7;4m"));
            CHECK(!strncmp(text,"\033[0m",4) || !strncmp(text,"\033[0;7m",6));
            free(text);
        }
    }
    TermPalette before=palette;
    term_palette_update(&palette,source);
    CHECK(!memcmp(&before,&palette,sizeof palette));
    return minimum;
}
int main(void) {
    TermColors mode;
    CHECK(term_colors_parse(NULL,&mode) && mode==TERM_COLORS_AUTO);
    CHECK(term_colors_parse("auto",&mode) && mode==TERM_COLORS_AUTO);
    CHECK(term_colors_parse("truecolor",&mode) && mode==TERM_COLORS_RGB);
    CHECK(term_colors_parse("256",&mode) && mode==TERM_COLORS_256);
    CHECK(term_colors_parse("mono",&mode) && mode==TERM_COLORS_MONO);
    CHECK(!term_colors_parse("typo",&mode)); CHECK(!term_colors_parse("",&mode));
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"xterm",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"putty",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"screen-256color",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"tmux-256color",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"vt100",NULL)==TERM_COLORS_MONO);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"dumb","truecolor")==TERM_COLORS_MONO);
    CHECK(term_colors_resolve(TERM_COLORS_256,"vt100",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,NULL,NULL)==TERM_COLORS_MONO);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"xterm","truecolor")==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"putty","24bit")==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"xterm-direct",NULL)==TERM_COLORS_256);
    CHECK(term_colors_resolve(TERM_COLORS_RGB,"putty",NULL)==TERM_COLORS_RGB);
    CHECK(term_colors_resolve(TERM_COLORS_AUTO,"vt100","truecolor")==TERM_COLORS_MONO);
    double minimum=check_palette(cyberpunk);
    for (unsigned n=0;n<256;++n) {
        uint32_t colors[CP_COLOR_COUNT];
        for (int i=0;i<CP_COLOR_COUNT;++i) colors[i]=n<32?0x777777:random32()&0xffffff;
        check_palette(colors);
    }
    printf("PASS: 257 palettes; exact RGB theme faces; no ANSI slots 0-15; cached palette; exclusive colour modes; no underline\n");
    printf("Unmodified Cyberpunk minimum foreground/background contrast (RGB and 256-colour): %.4f:1\n",minimum);
    return 0;
}
