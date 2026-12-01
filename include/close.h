#ifndef CPYMACS_CLOSE_H
#define CPYMACS_CLOSE_H
#include "editor.h"

/* Terminal prompts follow GNU Emacs 30's default long-answer policy. */
bool editor_save_query(Editor *e,bool quit_after,bool save_all);
bool editor_kill_query(Editor *e,Buffer *target);
bool editor_close_key(Editor *e,const char *key,bool *handled);
void editor_close_cancel(Editor *e);
bool editor_close_blocks_paste(const Editor *e);

#endif
