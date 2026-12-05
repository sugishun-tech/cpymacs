#include "term_style.h"
#include <math.h>
#include <string.h>

/* The first 16 slots are user-configurable ANSI colours. Never select them. */
uint32_t term_index_rgb(unsigned index) {
    static const unsigned levels[] = {0, 95, 135, 175, 215, 255};
    if (index >= 232 && index <= 255) {
        unsigned c = 8 + 10 * (index - 232);
        return (c << 16) | (c << 8) | c;
    }
    if (index < 16 || index > 231) return 0;
    unsigned n = index - 16;
    return (levels[n / 36] << 16) | (levels[(n / 6) % 6] << 8) | levels[n % 6];
}
static double linear(unsigned component) {
    double s = (double)component / 255.0;
    return s <= 0.04045 ? s / 12.92 : pow((s + 0.055) / 1.055, 2.4);
}
static double luminance(uint32_t rgb) {
    return 0.2126 * linear((rgb >> 16) & 255) +
           0.7152 * linear((rgb >> 8) & 255) + 0.0722 * linear(rgb & 255);
}
double term_contrast(uint32_t a, uint32_t b) {
    double x = luminance(a), y = luminance(b);
    return x >= y ? (x + 0.05) / (y + 0.05) : (y + 0.05) / (x + 0.05);
}
static unsigned distance(uint32_t a, uint32_t b) {
    unsigned result = 0;
    for (unsigned shift = 0; shift <= 16; shift += 8) {
        int d = (int)((a >> shift) & 255) - (int)((b >> shift) & 255);
        result += (unsigned)(d * d);
    }
    return result;
}
static unsigned quantize(uint32_t rgb) {
    unsigned best = 16, cost = ~0u;
    for (unsigned i = 16; i <= 255; ++i) {
        unsigned d = distance(rgb, term_index_rgb(i));
        if (d < cost) { best = i; cost = d; }
    }
    return best;
}
bool term_colors_parse(const char *name, TermColors *mode) {
    if (!name || !strcmp(name, "auto")) *mode = TERM_COLORS_AUTO;
    else if (!strcmp(name, "truecolor")) *mode = TERM_COLORS_RGB;
    else if (!strcmp(name, "256")) *mode = TERM_COLORS_256;
    else if (!strcmp(name, "mono")) *mode = TERM_COLORS_MONO;
    else return false;
    return true;
}
TermColors term_colors_resolve(TermColors requested, const char *term, const char *colorterm) {
    if (requested != TERM_COLORS_AUTO) return requested;
    (void)colorterm;
    if (!term) term = "";
    if (!strcmp(term, "dumb") || !strcmp(term, "linux")) return TERM_COLORS_MONO;
    /* A remote TERM or COLORTERM value is not a capability negotiation.
       In particular, pre-0.71 PuTTY parses unsupported semicolon RGB operands
       as separate SGR attributes (21 = underline, 31 = red). Never send both
       colour grammars as a fallback. AUTO chooses indexed colour only, even
       when COLORTERM claims truecolor; RGB is an explicit user opt-in. */
    static const char *const names[] = {
        "xterm", "putty", "screen", "tmux", "rxvt", "foot", "kitty",
        "wezterm", "alacritty", "st-", "konsole", "256color", "direct"
    };
    for (unsigned i = 0; i < sizeof names / sizeof *names; ++i)
        if (strstr(term, names[i])) return TERM_COLORS_256;
    return TERM_COLORS_MONO;
}
void term_palette_update(TermPalette *palette, const uint32_t source[CP_COLOR_COUNT]) {
    if (palette->initialized && !memcmp(palette->source, source, sizeof palette->source)) return;
    memcpy(palette->source, source, sizeof palette->source);
    /* All faces use these same theme colours. Quantize each source once;
       selected faces and foreground/background reversals need no new search. */
    unsigned indexed[CP_COLOR_COUNT];
    for (int i = 0; i < CP_COLOR_COUNT; ++i) indexed[i] = quantize(source[i]);
    for (int i = 0; i < TERM_FACE_COUNT; ++i) {
        TermFace *f = &palette->face[i];
        bool mouse_selected = (i & CP_FACE_MOUSE_SELECTED) != 0;
        bool selected = (i & CP_FACE_SELECTION_MASK) != 0;
        int base = i & ~CP_FACE_SELECTION_MASK;
        if (base >= CP_COLOR_COUNT) base = 0;
        int bg = CP_FACE_BACKGROUND, fg = base == CP_FACE_BACKGROUND ? 0 : base;
        f->reverse = false;
        if (base == CP_FACE_REGION || base == CP_FACE_MOUSE_REGION || selected) {
            bg = mouse_selected || base == CP_FACE_MOUSE_REGION ? CP_FACE_MOUSE_REGION : CP_FACE_REGION;
            if (base == CP_FACE_REGION || base == CP_FACE_MOUSE_REGION) fg = 0;
            f->reverse = true;
        } else if (base == CP_FACE_MODELINE) {
            bg = CP_FACE_MODELINE; fg = CP_COLOR_MODELINE_FG; f->reverse = true;
        } else if (base == CP_FACE_MODELINE_INACTIVE) {
            bg = CP_FACE_MODELINE_INACTIVE; fg = CP_COLOR_MODELINE_INACTIVE_FG; f->reverse = true;
        } else if (base == CP_FACE_CURSOR) {
            fg = CP_FACE_BACKGROUND; bg = CP_FACE_CURSOR; f->reverse = true;
        } else if (base == CP_FACE_SEARCH || base == CP_FACE_SEARCH_OTHER) {
            bg = base;
            fg = base == CP_FACE_SEARCH ? CP_FACE_BACKGROUND : CP_FACE_DEFAULT;
            f->reverse = true;
        }
        /* Theme fidelity: exact RGB, nearest indexed value, no contrast rewrite. */
        f->bg = source[bg]; f->fg = source[fg];
        f->bg256 = indexed[bg]; f->fg256 = indexed[fg];
        /* Compile once per theme change. Cursor movement reuses these exact
           escape bytes instead of formatting six decimal channels per face. */
        const char *reset = f->reverse ? "\033[0;7m" : "\033[0m";
        uint32_t foreground = f->reverse ? f->bg : f->fg, background = f->reverse ? f->fg : f->bg;
        snprintf(f->rgb_escape, sizeof f->rgb_escape,
                 "%s\033[38;2;%u;%u;%um\033[48;2;%u;%u;%um", reset,
                 (foreground >> 16) & 255, (foreground >> 8) & 255, foreground & 255,
                 (background >> 16) & 255, (background >> 8) & 255, background & 255);
        snprintf(f->indexed_escape, sizeof f->indexed_escape,
                 "%s\033[38;5;%um\033[48;5;%um", reset,
                 f->reverse ? f->bg256 : f->fg256,
                 f->reverse ? f->fg256 : f->bg256);
    }
    palette->initialized = true;
}
void term_face_write(FILE *out, const TermPalette *palette, TermColors mode, int face) {
    if (face < 0 || face >= TERM_FACE_COUNT) face = 0;
    const TermFace *f = &palette->face[face];
    /* A caller that has not resolved AUTO must also get the safe behaviour. */
    if (mode == TERM_COLORS_AUTO) mode = TERM_COLORS_256;
    if (mode == TERM_COLORS_MONO) {
        /* Ordinary text stays plain. Do not underline syntax, blank cells,
           selections or the cursor; do not request bold/dim/blink either. */
        fputs(f->reverse ? "\033[0;7m" : "\033[0m", out);
        return;
    }
    /* Every cached sequence resets underline/bold/blink, uses one colour
       grammar, and retains the indexed palette's exclusion of slots 0-15. */
    fputs(mode == TERM_COLORS_RGB ? f->rgb_escape : f->indexed_escape, out);
}
