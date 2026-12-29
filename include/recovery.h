#ifndef CPYMACS_RECOVERY_H
#define CPYMACS_RECOVERY_H
#include "editor.h"

/* mkdirat(0700) with owner access preserved for private safety copies. */
int editor_private_mkdirat(int parent,const char *name);

/* Called only at request boundaries, idle timeouts and shutdown, never in a signal
 * handler. force bypasses the 30-second retry/write interval. Fast mode is a
 * no-op without allocation, environment reads or I/O; forced requests fail.
 * CPYMACS_RECOVERY is resolved once per Editor, after the safety-mode gate. */
bool editor_recovery_tick(Editor *e,bool force);
void editor_recovery_forget(Editor *e,Buffer *b);
void editor_recovery_finish(Editor *e,bool discard);
void editor_recovery_destroy(Editor *e);
#endif
