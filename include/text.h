#ifndef CPYMACS_TEXT_H
#define CPYMACS_TEXT_H
#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
typedef struct Piece Piece;
typedef struct {
    Piece *root;
    char *original, *added;
    size_t original_len, added_len, added_cap;
    uint32_t random;
} Text;
void *xmalloc(size_t n);
void *xrealloc(void *p, size_t n);
char *xstrdup(const char *s);
void text_init(Text *t, const char *s, size_t n);
/* Takes ownership of a malloc-compatible buffer with room for n+1 bytes. */
void text_init_take(Text *t, char *s, size_t n);
void text_free(Text *t);
size_t text_size(const Text *t);
size_t text_lines(const Text *t);
size_t text_chars(const Text *t);
/* s may reference a valid slice of original or added, including across growth. */
bool text_insert(Text *t, size_t at, const char *s, size_t n);
/* Swap a document range with an exclusively owned, detached piece tree.
 * Detached pieces share immutable byte storage with their original Text. */
void text_exchange(Text *t, size_t at, size_t n, Piece **inactive);
void text_discard(Piece *inactive);
bool text_delete(Text *t, size_t at, size_t n);
char *text_slice(const Text *t, size_t at, size_t n);
void text_copy(const Text *t, size_t at, size_t n, char *out);
unsigned char text_byte(const Text *t, size_t at);
size_t text_next(const Text *t, size_t at);
size_t text_prev(const Text *t, size_t at);
size_t text_line_start(const Text *t, size_t line);
/* Content end before LF, bare CR or CRLF. All stored byte offsets stay raw. */
size_t text_line_end(const Text *t, size_t line);
size_t text_line_of(const Text *t, size_t at);
size_t text_char_to_byte(const Text *t, size_t ch);
size_t text_byte_to_char(const Text *t, size_t at);
/* Return the first/previous complete byte-string match, or SIZE_MAX. Backward
 * matches end at or before start. The piece table is never flattened. */
size_t text_find(const Text *t, const char *needle, size_t start, bool backward);
bool text_write(const Text *t, FILE *f, bool crlf);
bool utf8_valid(const char *s, size_t n);
uint32_t utf8_decode(const char *s, size_t n, size_t *used);
/* Trim a possibly cut-off final code point from an otherwise valid UTF-8 prefix. */
size_t utf8_complete_prefix(const char *s, size_t n);
bool text_boundary(const Text *t, size_t at);
int text_check(const Text *t);
#endif
