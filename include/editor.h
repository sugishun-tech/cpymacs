#ifndef CPYMACS_EDITOR_H
#define CPYMACS_EDITOR_H
#include "text.h"
#include "theme.h"
#include <json-c/json.h>
#include <sys/stat.h>

#define CP_MAX_BUFFERS 256
#define CP_KILL_RING 60
#define CP_EDIT_PANES 8
#define CP_MAX_PANES (CP_EDIT_PANES + 1) /* reserve one bottom window */
#define CP_MAX_WINDOW_NODES (2 * CP_EDIT_PANES - 1)
#define CP_PROMPT_MAX 4096

typedef struct {
    size_t at, removed_len, added_len, before_point, after_point;
    size_t before_mark, after_mark;
    Piece *inactive; /* Owns the portion currently outside the document. */
    size_t append_start;
    unsigned char before_selection, after_selection;
    uint64_t group, before_state, after_state;
    unsigned char before_eol, after_eol; /* 0=unchanged, 1=LF, 2=CRLF, 3=CR */
} Edit;
typedef struct {
    char *name, *keywords, *builtins;
    int kind; /* 0=text, 1=python, 2=C-family, 3=markup, 4=CSS, 5=Jinja */
} Syntax;
typedef struct {
    size_t point, column, line_start;
    bool valid;
} ColumnCache;
typedef enum {
    CP_SELECTION_KEYBOARD = 0,
    CP_SELECTION_MOUSE = 1
} SelectionOrigin;
typedef struct {
    size_t start, end; /* UTF-8 byte interval in the rendered buffer */
} CompletionRange;
typedef struct {
    int id;
    uint64_t last_selected;
    char *path, *name, *directory; /* Non-file listing's default directory. */
    Text text;
    size_t point, mark, goal;
    bool has_mark, mark_active, goal_valid, readonly, crlf, cr_only, bom;
    bool diagnostic;
    CompletionRange *completion_list;
    size_t completion_count, completion_columns;
    SelectionOrigin selection_origin;
    uint64_t revision, state, saved_state;
    Edit *history;
    size_t history_len, history_cap, history_pos;
    int tab_width, indent_width;
    bool indent_tabs_mode;
    void *indent_cache;
    bool auto_indent;
    char mode[80];
    Syntax syntax;
    unsigned char *lex_states;
    size_t lex_capacity, lex_valid;
    void *lex_cache;
    ColumnCache column_cache, seek_cache;
    struct stat disk_stat;
    bool disk_known;
    unsigned char disk_digest[32];
    bool disk_digest_known;
    void *safety;
    bool safety_baseline_failed;
} Buffer;
typedef struct {
    int buffer;
    size_t top, left, point;
    int previous_buffer;
} Pane;
/* Internal combination nodes have pane=-1; unused slots have pane=-2.
 * Children are in display/cyclic order. Weight is the child's cell extent
 * when its combination was last changed, so unrelated edges remain fixed. */
typedef struct {
    int pane, parent, first, next, weight;
    bool right;
} WindowNode;
typedef struct {
    WindowNode nodes[CP_MAX_WINDOW_NODES];
    int root;
} WindowLayout;
typedef struct {
    int x, y, width, height;
    bool visible;
} PaneRect;
typedef struct {
    char key[100], command[100], mode[80];
    size_t previous; /* one-based index in the same first-key bucket */
} Binding;
typedef enum { CP_NO_PREFIX, CP_NUMERIC_PREFIX, CP_UNIVERSAL_PREFIX } CommandPrefix;
typedef struct {
    Buffer *buffer;
    int origin;
    bool body, focused, only;
    int saved_count, saved_origin;
    WindowLayout saved_layout;
    Pane original[CP_EDIT_PANES];
} CompletionWindow;
enum { CP_COMPLETION_HEADER = 4 };
typedef struct Editor {
    Buffer *buffers[CP_MAX_BUFFERS];
    size_t buffer_count;
    int current, next_id, pending_buffer;
    uint64_t selection_serial;
    Pane panes[CP_MAX_PANES];
    int pane_count, active_pane;
    WindowLayout layout;
    Binding *bindings;
    size_t binding_count, binding_cap;
    size_t binding_heads[256];
    char *kill_ring[CP_KILL_RING];
    int kill_count, yank_index;
    uint64_t kill_generation;
    size_t yank_start, yank_end;
    int last_kind; /* 1=kill, 2=yank, 3=undo */
    char message[2048], last_command[100], key_prefix[100];
    char prompt[CP_PROMPT_MAX+256], prompt_command[100], input[CP_PROMPT_MAX];
    char prompt_directory[CP_PROMPT_MAX];
    /* Candidates retain their literal names even if the display escapes
       control characters. The side window follows the ordinary pane tree. */
    json_object *completions;
    CompletionWindow completion;
    size_t completion_from, completion_to;
    bool completion_tab, completion_cx, completion_quote;
    /* File history stays local to the live session. Index 0 is the draft. */
    char *file_history[64];
    size_t history_count, history_index;
    char history_draft[CP_PROMPT_MAX];
    size_t history_point;
    uint64_t completion_generation;
    /* Resumable save/close query: IDs survive filename prompts; Emacs-style
       previews keep the save question active and restore the window layout. */
    int close_mode, close_origin_buffer, close_origin_pane;
    Pane close_origin_views[CP_MAX_PANES];
    WindowLayout close_origin_layout;
    int close_origin_count, close_preview_pane;
    int close_ids[CP_MAX_BUFFERS];
    size_t close_count, close_index;
    bool close_all, close_stop;
    size_t input_point, search_origin;
    bool search_backward, search_failed, search_wrapped;
    size_t search_match_start, search_match_end, search_limit;
    bool search_has_match;
    int search_buffer;
    uint64_t search_revision;
    char search_good[CP_PROMPT_MAX];
    char last_search[CP_PROMPT_MAX], replace_from[CP_PROMPT_MAX], replace_to[CP_PROMPT_MAX];
    size_t replace_at, replace_count;
    bool prefix_set, prefix_digits, prefix_negative;
    long prefix_value;
    CommandPrefix argument_prefix, extended_prefix;
    long extended_count;
    uint64_t group, next_state;
    bool quit, detach, python_enabled, show_line_numbers;
    /* Startup policy; fast is the zero-initialized default. Correctness
       checks remain common, expensive integrity protections are opt-in. */
    bool safety_mode;
    unsigned char recovery_setting; /* 0=unread, 1=enabled, 2=disabled */
    int rows, cols;
    char theme[32];
    bool show_highlight;
    unsigned long colors[CP_COLOR_COUNT];
    void *python_commands, *python_hooks, *python_globals, *python_prompt;
    char *config_paths[32];
    int config_count;
    unsigned command_depth;
    char **macro_keys;
    size_t macro_len, macro_cap;
    bool macro_recording, macro_playing;
    void *recovery;
} Editor;
Buffer *editor_buffer(Editor *e);
Buffer *editor_new_buffer(Editor *e,const char *name);
Buffer *editor_by_id(Editor *e,int id);
void editor_drop_buffer(Editor *e,Buffer *b);
void editor_init(Editor *e);
void editor_destroy(Editor *e);
void editor_diagnostic(const char *message);
void editor_message(Editor *e,const char *fmt,...);
void editor_switch(Editor *e,Buffer *b);
Buffer *editor_other_buffer(Editor *e,const Buffer *skip);
bool editor_open(Editor *e,const char *path);
bool editor_save(Editor *e,const char *path,bool force);
void editor_clear_history(Buffer *b);
unsigned char editor_selection(const Buffer *b);
bool editor_replace(Editor *e,size_t at,size_t count,const char *text,size_t length);
/* Finalize command-specific cursor/history metadata before notifying hooks. */
bool editor_replace_deferred(Editor *e,size_t at,size_t count,const char *text,size_t length);
void editor_relocate_panes(Editor *e,Buffer *b,size_t at,size_t removed,size_t added);
bool editor_set_text(Editor *e,const char *text,size_t length);
/* Internal transaction helper: caller finalizes metadata, then emits exactly
 * one text_changed event when content actually changed. */
bool editor_set_text_deferred(Editor *e,const char *text,size_t length);
bool editor_command(Editor *e,const char *command,const char *arg,long count,bool explicit_count);
/* Keys use canonical names for controls; literal text belongs to insert/paste. */
bool editor_key_valid(const char *key,size_t length);
bool editor_key(Editor *e,const char *key);
void editor_show_completions(Editor *e,json_object *names);
void editor_completion_arrange(Editor *e,char key);
void editor_completion_select(Editor *e,int pane);
void editor_completion_edited(Editor *e);
void editor_completion_reveal(Pane *p,size_t row,size_t rows);
void editor_completion_scroll(Editor *e,bool backward,bool wrap);
bool editor_completion_move(Buffer *b,const char *key);
bool editor_buried_completion_key(Editor *e,const char *key);
void editor_completion_snapshot(Editor *e,json_object *out);
size_t editor_completion_at(const Buffer *b);
bool editor_prompt_buffer_key(Editor *e,const char *key);
void editor_clear_completions(Editor *e);
bool editor_completion_key(Editor *e,const char **key,bool file);
void editor_remember_file(Editor *e);
bool editor_directory_prompt(const char *cmd);
bool editor_filename_prompt(const char *cmd);
const char *editor_relative_base(const Editor *e);
bool editor_input_replace(Editor *e,size_t from,size_t to,const char *s,size_t n);
void editor_finish_search(Editor *e,bool cancel);
bool editor_insert(Editor *e,const char *s,size_t n);
void editor_copy(Editor *e,const char *s);
bool editor_external_yank(Editor *e,const char *s);
void editor_bind(Editor *e,const char *key,const char *command,const char *mode);
void editor_default_bindings(Editor *e);
json_object *editor_command_names(Editor *e);
json_object *editor_snapshot(Editor *e,int rows,int cols);
void editor_windows_init(Editor *e);
/* Split returns the new pane index, or -1 without altering the layout. */
int editor_split_window(Editor *e,bool right);
bool editor_delete_window(Editor *e);
void editor_only_window(Editor *e);
int editor_window_rects(const Editor *e,int rows,int cols,PaneRect rects[CP_MAX_PANES]);
uint64_t editor_state_id(const Editor *e,int rows,int cols);
json_object *editor_request(Editor *e,json_object *req);
size_t editor_column(Buffer *b,size_t point);
size_t editor_at_column(Buffer *b,size_t line,size_t column);
size_t editor_at_column_ex(Buffer *b,size_t line,size_t column,size_t *actual);
bool editor_paste(Editor *e,const char *s);
/* Terminal clipboard line endings are transport data: decode CR/LF/CRLF to
 * the destination's EOL convention without changing indentation or tabs. */
bool editor_terminal_paste(Editor *e,const char *s);
size_t editor_find(Buffer *b,const char *needle,size_t start,bool backward);
void editor_lex_invalidate(Buffer *b,size_t at);
void editor_lex_destroy(Buffer *b);
json_object *editor_line_spans(Buffer *b,size_t row,const char *line,size_t n);
/* Visible styles, with a line-relative byte offset and a display-cell width. */
json_object *editor_visible_spans(Buffer *b,size_t row,size_t n,size_t first,size_t columns);

void editor_prompt(Editor *e,const char *label,const char *cmd,const char *initial);
bool plugins_reply(Editor *e,const char *input);
void plugins_cancel_prompt(Editor *e);
bool plugins_init(Editor *e,const char *python_dir,bool user_config);
void plugins_shutdown(Editor *e);
bool plugins_load(Editor *e,const char *path);
bool plugins_command(Editor *e,const char *name,const char *argument,long count);
void plugins_event(Editor *e,const char *event);
bool plugins_before_save(Editor *e);
bool plugins_in_hook(void);
json_object *plugins_commands(Editor *e);

#endif
