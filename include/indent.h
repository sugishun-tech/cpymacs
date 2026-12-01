#ifndef CPYMACS_INDENT_H
#define CPYMACS_INDENT_H
#include "editor.h"

bool editor_indent_python(const Buffer *b);
bool editor_indent_tab(Editor *e,long count);
bool editor_indent_opens_suite(Buffer *b,size_t point,size_t *header_start);
void editor_indent_invalidate(Buffer *b,size_t at);
void editor_indent_destroy(Buffer *b);

#endif
