#ifndef CPYMACS_RECOVERY_H
#define CPYMACS_RECOVERY_H
#include "editor.h"

/* Called only at request boundaries / normal shutdown, never in a signal
 * handler. force bypasses the 30-second retry/write interval. */
bool editor_recovery_tick(Editor *e,bool force);
void editor_recovery_forget(Editor *e,Buffer *b);
void editor_recovery_finish(Editor *e,bool discard);
void editor_recovery_destroy(Editor *e);
#endif
