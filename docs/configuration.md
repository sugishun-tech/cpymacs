# Configuration and keys

## Python setup

cpymacs loads the built-in language modes, Python formatter commands,
[Dired](dired.md) and cpydiff before running your configuration. It reads
`$XDG_CONFIG_HOME/cpymacs/init.py` or, if `XDG_CONFIG_HOME` is unset,
`~/.config/cpymacs/init.py`. Your settings can override default bindings.
Installation leaves this file alone.

Only load trusted code. Use `-q` to skip the default user file and keep
the bundled commands. Use `--no-python` to disable Python configuration
and plugins. Try a separate configuration with
`cpymacs -q --config /path/to/init.py file.py`.
The configuration already has `api` in scope. An explicit
`from cpymacs import api` works too.

```python
# ~/.config/cpymacs/init.py
api.configure_mode("python-mode", indent_width=4, indent_tabs_mode=False)
api.configure_mode("cython-mode", indent_width=4, indent_tabs_mode=False)
api.configure_mode("js2-mode", indent_width=2, indent_tabs_mode=False)
api.configure_mode("go-mode", indent_width=4, tab_width=4, indent_tabs_mode=True)
```

Settings apply on opening a file, running `M-x normal-mode` or choosing a mode
such as `M-x python-mode`. A matching current buffer updates immediately.
Reapply the mode in other open buffers to pick up the changes. Configuration
leaves existing text and pasted bytes alone.

| Option | Meaning | Default |
|---|---|---|
| `indent_width` | Indent step in columns, 1–64 | 4 |
| `indent_tabs_mode` | True for tabs, False for spaces | False |
| `tab_width` | Display width of a tab, 1–64 | 4 |
| `auto_indent` | Carry indentation forward on Return | True in Python and Cython, False elsewhere |

Later calls update only supplied values. Omitted options and `None` leave the
setting alone. `python-ts-mode` shares `python-mode` settings. Other manually
selected names such as `html-mode`, `mhtml-mode`, `js-mode`, `js-ts-mode`,
`css-ts-mode`, `typescript-ts-mode` and `tsx-ts-mode` can be configured separately.
Use the detected mode name for files selected automatically.

| Common extensions | Detected mode |
|---|---|
| `.tsv` | `tsv-mode` |
| `.py`, `.pyw`, `.pyi` | `python-mode` |
| `.pyx`, `.pxd`, `.pxi` | `cython-mode` |
| `.html`, `.htm`, `.jsx`, `.tsx`, `.vue`, `.svelte`, `.twig`, PHP templates | `web-mode` |
| `.css` | `css-mode` |
| `.scss`, `.less` | `web-mode` |
| `.js`, `.mjs`, `.cjs` | `js2-mode` |
| `.ts` | `typescript-mode` |
| `.php` | `php-mode` |
| `.j2`, `.jinja`, `.jinja2` | `jinja2-mode` |
| `.c`, `.h`, `.cpp`, `.cc` | `c-mode` |
| `.json` | `json-mode` |
| `.rs` | `rust-mode` |
| `.go` | `go-mode` |
| `.sh`, `.bash` | `sh-mode` |
| `.yaml`, `.yml` | `yaml-mode` |
| Unrecognized | `fundamental-mode` |

## Python and Cython formatting

Use `C-c C-r` or `M-x python-format-buffer` to format the current buffer.
The command runs `isort` followed by `autopep8`, skipping tools unavailable
on `PATH`. Both tools are optional. Formatting runs only when requested.
See [formatter dependencies](plugins.html#formatter) for flags and limits.

## Optional dotemacs profile

```python
from cpymacs_plugins import dotemacs

dotemacs.install(api)
api.configure_mode("web-mode", indent_width=4, indent_tabs_mode=False)
api.configure_mode("js2-mode", indent_width=2, indent_tabs_mode=False)
api.configure_mode("python-mode", indent_width=4, indent_tabs_mode=False)
```

Explicit mode options take precedence even if set before installing the profile.
The profile defaults to two spaces in web modes and four elsewhere. Its web Tab
binding inserts one step regardless of a numeric argument. For a temporary change
to the current buffer only, use `api.set_option("indent_width", 2)`.

## Tab and Return

In the `C-x C-f` minibuffer, Tab completes file and directory names.
Return on a directory opens [Dired](dired.md). In a TSV buffer, Tab
inserts a literal tab by default.

In Python and Cython, Tab adjusts the leading whitespace even when point is
inside the line. The first press chooses the likely structural level. Repeat
to visit the next greater candidate column and wrap to the leftmost. Moving
or editing resets the cycle. For example, after a statement inside an `if`
inside a function, Tab might visit 8, 0, 4 and 8. A preceding `return` favors
an outer level. Each change is undoable.

Candidates come from enclosing blocks, branches, continuations and alignment
with opening delimiters or successive elements. A new `if` or `def` favors
the first body level. `elif`, `else`, `except`, `finally` and `case` look for
their matching structures. Colons in comments, strings, slices and dictionaries
do not start blocks. Tab avoids reindenting multiline string content. The
lexical analysis tolerates incomplete programs and reuses parser state between
consecutive presses. It cannot validate arbitrary Python or Cython syntax.

Indentation uses display columns. In tab mode, complete tab stops become
literal tabs and remaining alignment columns use spaces. For one tab per step
choose equal widths.

```python
api.configure_mode("python-mode", indent_tabs_mode=True,
                   indent_width=8, tab_width=8)
```

Other modes insert `indent_width` spaces or one tab at point. When Return
inherits indentation it retains the leading bytes. [Terminal paste](usage.md)
and keyboard yank bypass indentation and candidate selection.

## Save and quit

The prompts follow GNU Emacs 30.1 terminal defaults with `use-short-answers`
disabled. `C-x C-c` asks about each modified buffer.

```text
Save file /path/to/file.py? (y, n, !, ., q, C-r, C-f, d or C-h)
```

| Key | Action |
|---|---|
| `y`, Space | Save this buffer and continue |
| `n`, Backspace or DEL | Skip this buffer |
| `!` | Save all remaining buffers |
| `.` | Save this buffer and stop asking |
| `q`, Enter | Stop asking |
| `C-r` | Preview this buffer |
| `C-f` | Visit this buffer and cancel exit |
| `d` | Compare with disk |
| `C-h`, `?` | Show help |
| `C-g` | Cancel exit |

Preview, diff and help keep the question active so you can immediately answer
`y` or `n`. Modified unnamed buffers also prompt with `Save buffer NAME? ...`
and ask for a filename if saving. If any unsaved changes remain, cpymacs asks
for a final decision.

```text
Modified buffers exist; exit anyway? (yes or no)
```

Type the full `yes` and press Enter to discard. Type `no` and press Enter,
or use `C-g`, to continue editing. Save failure stops exit.
`C-x s` asks the per-buffer questions without quitting.

## Kill a buffer

After `C-x k` and the buffer name, a modified buffer prompts separately.

```text
Buffer NAME modified; kill anyway? (yes/no/save and then kill)
```

Enter `yes` to discard, `no` to cancel or `save and then kill` to save first.
Tab completes, `C-g` cancels and Enter confirms. Here `y`, `n` and `s` also
work. Empty Enter saves first. An unnamed buffer needs a filename before saving.

## Windows and terminal size

`C-x 2` splits the selected pane vertically into top and bottom. `C-x 3` puts
two panes side by side. Extra cells go to the original pane. Splits can nest.
`C-x o` cycles through the layout. `C-x 0` removes the selected pane and moves
focus and space to its previous sibling, or the next if there is no previous
one. `C-x 1` keeps only the selected pane. Buffers and unsaved edits survive
window deletion. Focus after deletion can differ from Emacs's recent-use order.

Vertical separators belong to the UI. Paging and `C-l` use the pane's text
height. Up to eight editing panes fit, each normally at least 12 columns by three rows.
The [completion window](usage.md#the-completions-window) has a separate slot.
An impossible split leaves the layout intact. Shrinking the terminal can show
only the selected pane until the layout fits again. One terminal row shows the
minibuffer alone and two rows add one text row. The renderer uses the upper-left
200 rows by 500 columns at most. Supported Ctrl encodings include CSI-u and
xterm modifyOtherKeys. Key releases leave a pending `C-x` intact. The editor
does not force these extended modes on the terminal.

See [window reference comparisons](review-0.2.7.md), [safety mode](safety.md)
and the [Python API](api.html).
