# Terminal editing and migration

Run `cpymacs file.py` in a UTF-8 terminal. The modeline identifies the backend
as `[FAST]` or `[SAFETY]`. Use `--safety` to add text review, content verification,
backups and recovery. See [saving and recovery](safety.md) and
[configuration](configuration.md) for the full controls.

## Find a file or directory

`C-x C-f` starts with the current file's directory, the directory shown in
Dired, or the working directory for a scratch buffer. Type `/` after a
trailing slash to start at the root, or `~/` to start at home.

Type part of a name and press `TAB` to extend the common prefix. If several
names still match, repeat `TAB` or press `?` to see `*Completions*`. More
presses of `TAB` page through the matches. A directory prompt such as
`C-x d` lists directories only. For more than 65,536 matches, narrow the
search by typing a longer prefix.

Press `M-v` to move to the list, `n` or `p` to move between names, and
`RET` to choose. Selecting a file submits the prompt. Choosing a directory
leaves its trailing `/` in the prompt. Continue typing a filename or press
`RET` again to browse the directory in [Dired](dired.md). Use `q` in the
list to resume typing or `C-g` to cancel the prompt.

To start in the shell's current directory, run `cpymacs .`. In an editing
buffer, `C-x C-j` opens the parent directory at the current file.
To compare files, run `M-x ediff` and supply two filenames.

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
