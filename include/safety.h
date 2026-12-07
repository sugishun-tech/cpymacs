#ifndef CPYMACS_SAFETY_H
#define CPYMACS_SAFETY_H
#include "editor.h"

/* An immutable baseline of reviewed lines. Ordinary typing does not scan the
 * document; checks are cached by revision and run only on explicit check/save.
 * Automatic baselines/guards belong to safety mode. Explicit fast-mode checks
 * may have no baseline: every risky line remains unreviewed in that case. */
void editor_safety_baseline(Buffer *b);
void editor_safety_destroy(Buffer *b);
bool editor_safety_before_save(Editor *e,Buffer *b);
bool editor_safety_check(Editor *e);
bool editor_safety_approve(Editor *e);
bool editor_safety_next(Editor *e);
json_object *editor_safety_report(Buffer *b);
bool editor_safety_codepoint(uint32_t c);
const char *editor_safety_reason(uint32_t c);
#endif
