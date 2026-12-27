# Terminal editing and migration

Run `cpymacs file.py` in a UTF-8 terminal. The modeline identifies the backend
as `[FAST]` or `[SAFETY]`. Use `--safety` to add text review, content verification,
backups and recovery. See [saving and recovery](safety.md) and
[configuration](configuration.md) for the full controls.

## Find a file or directory

`C-x C-f` starts in the current file's directory, the listing's directory
or the working directory for a scratch buffer. Type another `/` after a
trailing slash to start at the root, or type `~/` for home. Use `C-a C-k`
to clear the initial text. Relative names still use the original directory.

For example, with `src/main.c` and `src/model.c`, type `sr TAB` to get
`src/` when it is the only match. The next `TAB` extends the common prefix
to `src/m`. Press `TAB` again to list both names. If the names have no
common prefix, that second `TAB` already shows the list.

| In the minibuffer | Result |
|---|---|
| `TAB` | Extend the common prefix or add `/` for a directory. If the input is already a valid but ambiguous name, repeat `TAB` to see the alternatives. |
| `?`, `M-v` | Show matches immediately, or show them and move into the list. |
| `M-Down`, `M-Up` | Preview successive candidates in the input. `M-RET` accepts the preview. Use `M-v` if the terminal intercepts Alt+arrow. |
| `M-p`, `M-n` or Up, Down | Browse the last 64 submitted paths in this session. Moving forward past the newest restores the draft and its cursor position. |
| `M-b`, `M-f`, `M-DEL`, `M-d` | Move or kill a word backward or forward. `C-y` yanks the last kill. |
| `C-q ?` | Insert a literal question mark. |
| `RET`, `C-g` | Submit the input or cancel the prompt. |

### The completions window

Try this in a directory containing `apple`, `apricot`, `archive/` and
`azalea/`. At `Find file:`, type `a TAB`. The four matches appear in a
read-only `*Completions*` buffer below the editing windows. The cursor
stays in the minibuffer. Further typing keeps the current list visible.
Press `TAB` to complete the edited input or `?` to refresh the list.

- `M-v n RET` opens `apricot`. `M-v` jumps to the first candidate on a new
  list or resumes at the saved position.
- `C-x o` visits each editing window in display order, then the completion
  window, then the minibuffer. Starting with one editing window, press
  `C-x o C-x o` to land on the help text. Press `TAB` for the first match.
- With the minibuffer selected, consecutive `TAB` commands page forward
  through a long list. Shift+Tab pages backward. The pages overlap by two
  lines on normal-sized terminals and wrap around.
- `M-Down` and `M-Up` replace the current input with successive matches.
  `M-RET` accepts the candidate at point. Plain `RET` in the minibuffer
  submits the actual input.

| In the completion window | Action |
|---|---|
| `n`, `TAB`, Right / `p`, Shift+Tab, Left | Next / previous candidate, wrapping at the ends |
| Down / Up | Move within a column, skipping missing cells |
| `C-f`, `C-b`, `C-n`, `C-p` | Move by character or text line, including the help text |
| `M-<`, `M->`, `C-v`, `M-v` | Go to the beginning or end of the buffer, or page forward or back |
| `RET`, `M-RET` | Choose the candidate under the cursor |
| `q`, `C-g` | Close the window and return to the input. Another `C-g` cancels the prompt. |
| `z` | Kill the list buffer and return to the editing area with the prompt still pending |
| `C-x 0`, `C-x 1` | Close the list window or temporarily expand it to fill the editing area |

Choosing `archive/` in the list leaves the prompt open with the trailing
slash. Continue completing inside it, or press `RET` again to browse it in
[Dired](dired.md). `C-x d` accepts a directory, a single file or a pattern
like `*.py`. `C-x C-j` jumps to the current file in its parent directory.

After dismissal, `C-x b *Completions* RET` revisits the buffer and its
saved position. Browse with `n` and `p` and return with `q`. There is no
live recipient for a choice once the prompt ends. If a user file already
has the same name, cpymacs gives the generated buffer a numbered suffix.

The completion window spans existing splits. A very short terminal may
temporarily show just one editing window above the list. The minibuffer
scrolls horizontally on one row. Long lines in the list use horizontal
scrolling as in other cpymacs buffers. Refresh with `?` to recalculate the
columns at a new width. While a prompt is suspended, editing windows
support motion and basic editing. Pending plugin and save queries restrict
editing. The list window itself cannot be subdivided.

Literal prefixes have priority. If none match, try `f-b` for `foo-bar`,
`p_n` for `project_name`, `m.c` for `main.c` or `*.txt`. A missing parent
component can expand when it matches exactly one directory. Build products
and backups such as `.pyc` and `~` have lower priority but still appear with
`?`. Matching is case-sensitive. Narrow the prefix for more than 65,536
matches. Completion works on local UTF-8 paths. The editor supports a subset
of Emacs completion styles and has no remote filename handlers.

Buffer prompts support substring matching when no prefix matches. In
`M-x`, the first ambiguous `TAB` can show a short hint. Repeat it or use
`M-v` for the selectable list. `C-x b RET` prefers a recent buffer outside
the visible windows. `C-x k RET` defaults to the current buffer.

## Compare files

Use `M-x ediff RET` and complete files A and B in the minibuffer, or mark
two files with `m` in Dired and press `=`. The comparison reads open buffers,
including unsaved changes. To compare named drafts use `M-x ediff-buffers`.
`M-x ediff-directories` compares directory trees.

| Keys | Effect in a two-file comparison |
|---|---|
| `SPC` or `n`, `DEL` or `p`, `j` number `RET` | Visit the next, previous or numbered difference. |
| `a`, `b` | Copy A to B or B to A. The region stays selected. Advance with `n`. |
| `r a`, `r b` | Restore this region on A or B from the last comparison. |
| `u`, `U` | Undo or redo a session edit. |
| `w a`, `w b` | Save the entire chosen buffer, including any earlier changes. |
| `!`, `# #` | Recompute from live buffers, or toggle ignoring spaces and tabs. Both reset the restore baseline. |
| `~`, `\|`, `C-l` | Swap sides, change split direction, recenter. |
| `?`, `q` | Help or quit. Unsaved edits remain in their buffers. |

**Migration from 0.2.13.** The single keys `r` and `w` now start two-key
commands. Use `!` to refresh and `# #` to change whitespace handling.
For consecutive copies use `a n a`.

Only one comparison can run at a time. Use `M-x ediff-quit` if the layout
changed. In `M-x ediff-merge`, enter ancestor, A and B in that order.
Choose `a`, `b` or `o` for each conflict. **The merge target is B.**
Press `m` to apply the result to B in memory, review it and save explicitly.
The source tree includes a longer guide in `plugins/cpydiff/README.md`.

## Select and paste

By default the terminal handles mouse selection and system clipboard actions.
In PuTTY leave **Terminal / Features / Disable bracketed paste mode** unchecked.
Right-click paste uses the terminal's current button mapping.

A bracketed paste inserts one edit. If the terminal supplies no delimiters,
press `F8`, paste, then press `F8` again. Until then the buffer stays unchanged.
`C-g` cancels manual capture. A change to the destination state, including a
resize during manual capture, can cancel it. A standalone bracketed paste
tolerates a layout resize. F8 and C-g act as controls outside the inner
bracketed payload. Input without brackets or F8 is ordinary typing, including
Return and its mode-specific indentation.

Both paste paths preserve spaces, tabs, blank lines, trailing whitespace and
the presence or absence of a final newline. Neither applies automatic indentation.
Invalid UTF-8, NUL or a payload over the limit rejects the whole paste.

| Terminal paste policy | Received LF, CRLF and CR |
|---|---|
| `CPYMACS_PASTE_EOL=target` (default) | Use the destination's uniform CRLF or CR setting, otherwise LF, including in new and mixed files. Existing text stays unchanged. |
| `CPYMACS_PASTE_EOL=literal` | Keep every received line ending. A newly introduced mixture can trigger a safety-mode review. |

```sh
CPYMACS_PASTE_EOL=literal cpymacs file.py
cpymacs --tui-mouse=editor file.py
```

Native selection copies the screen. It can expand tabs, include a line-number
gutter and omit clipped text. Bytes the terminal changed before transmission
cannot be recovered. To copy document bytes, use `C-SPC`, move, then `M-w`
and `C-y`. `C-w` cuts and `M-y` cycles the kill ring after a yank.

With `--tui-mouse=editor`, drag to select text. Right-click for Copy, Cut and
Paste, or navigate the menu with the arrow keys and Enter. Middle-click pastes
at a document position only. The editor mouse clipboard, keyboard kill ring and
OS clipboard are independent. Mouse highlighting ends at the text and uses a
different background from a keyboard selection.

## Convert existing line endings

Run `M-x set-line-ending`, press Enter, enter `lf`, `crlf` or `cr`, and press
Enter again. Inspect the result and save with `C-x C-s`. One undo restores the
old bytes and preference for Return and target-mode paste. Redo reapplies both.
Conversion preserves whitespace, BOM and final-newline presence. Recover lost
tabs or indentation from the original text.

## Search

Start or repeat forward search with `C-s` or backward search with `C-r`.
Changing direction first keeps the current match. Repeating in the new
direction moves to the next occurrence. The current match is yellow, other visible matches purple and a failed query
red. Enter accepts. `C-g` returns from failure to the last successful query.
Press it again to return to the original position.

## Troubleshooting

- **Startup or backend disconnect.** Capture diagnostics with
  `cpymacs -q file.py 2>cpymacs-stderr.log` in a private directory.
  Check `cpymacs --version`, `ldd "$(command -v cpymacs)"` and the Python
  interpreter used by CMake. A build from another distribution may require
  a different libc or libpython. Rebuild on the target system when needed.
  Check the installed `share/cpymacs/python/cpymacs.py` and any
  `CPYMACS_PYTHON_DIR` override. Try `--no-python` to isolate initialization.
  Even this option needs the linked Python library. For shared sessions check
  the server's stderr, socket path and owner. The standalone terminal detects
  backend loss while idle and reports a failed child's exit status or signal.
  In the same shell, run a minimal request with configuration skipped and
  inspect the JSON reply separately from the diagnostic log.

  ```sh
  ldd "$(command -v cpymacs)"
  printf '%s\n' '{"op":"hello","no_snapshot":true}' | cpymacs -q --batch 2>cpymacs-batch.log
  printf '%s\n' '{"op":"hello","no_snapshot":true}' | cpymacs --no-python --batch
  ```

  Expect `"ok":true` and the selected execution mode. If only the
  `--no-python` request works, check Python startup and module paths.
  If both work, compare a normal launch and a launch with `-q`. Keep protocol
  streams separate from diagnostics. Use [`api.prompt`](api.html) for interactive
  plugin input. See [the protocol](protocol.html).
- **Missed escape sequences.** A lone Escape waits 250 ms by default.
  Set `CPYMACS_ESC_TIMEOUT_MS` to an integer from 25 to 2000 if a slow
  connection splits key sequences. See [terminal settings](terminal-colors.html).
- **Save stopped.** Read the error before retrying. Check other writers,
  permissions, hard links and available space. Use `C-x C-w` to preserve a
  separate copy. For a text warning follow the [review procedure](safety.md).
- **Edited files after a disconnect.** Check [recovery copies](safety.md#recovery)
  if safety mode was active. Fast mode does not create them.

## Migrating from the GUI

The old X11 build and frontend selection are gone. `DISPLAY` and
`WAYLAND_DISPLAY` have no effect. Drop `--nox`, `-nox` and `-nw` from launchers.
A bare `nox` is a filename. Set fonts and sizes in the terminal. Remove
`set_font()`, `font`, `font_size`, `text-scale-increase`, `text-scale-decrease`,
`C-x +` and `C-x -` from old settings. After upgrading a local prefix, remove
the obsolete binary only if it belongs to that old installation.

```sh
rm -f "$HOME/.local/bin/cpymacs-gui"
```
