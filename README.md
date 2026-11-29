# cpymacs

A native C editor with Python customization and independent terminal and X11 frontends.

[0.2.1 の修正内容・PuTTY 設定・検証結果（日本語）](FIXES-ja.md)

The editing engine, text storage, built-in commands, protocol server, terminal UI,
GUI and incremental lexical scanner are written in C11. Python is embedded in the
backend for configuration, commands, hooks, major-mode declarations and plugins.
There is no Python interpreter or editor engine inside the GUI process.

**Status: experimental, tested on GNU/Linux.** The listed Emacs key bindings and
commands are implemented, but this is **not a fully compatible GNU Emacs replacement**.
In particular, undo grouping, search case handling, window layout, advanced numeric
arguments and complete major-mode behavior differ. The exact boundary is documented
in [Compatibility](docs/compatibility.html). No speed advantage over GNU Emacs or the
original simplepypad is claimed without a like-for-like benchmark.

## Build on Debian or Ubuntu

```sh
sudo apt-get update
sudo apt-get install build-essential cmake ninja-build pkg-config \
    python3-dev libjson-c-dev libx11-dev xfonts-base

cmake -S . -B build -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
ctest --test-dir build --output-on-failure
```

Requirements: C11 compiler, CMake 3.18+, json-c 0.15+, and CPython 3.10+ development
files. Use the same Python installation for the interpreter and embedding library.
The GUI additionally uses Xlib. Tests use the Python standard library; install
`xvfb` to run the real GUI tests. Without Xvfb those tests are explicitly skipped.

For a build that does not discover, link or require X11:

```sh
cmake -S . -B build-nox -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCPYMACS_GUI=OFF \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build-nox -j
./build-nox/cpymacs --nox README.md
```

`--no-python` disables plugins at runtime, but the executable is still linked with
CPython. It is not a Python-free build option.

## Run

```sh
./build/cpymacs example.py             # GUI when DISPLAY is available; TUI otherwise
./build/cpymacs --nox example.py       # Terminal, even when DISPLAY is set
./build/cpymacs -nw example.py         # Emacs-style terminal alias
./build/cpymacs --batch                # JSON Lines backend, no UI
./build/cpymacs --no-python --nox      # Native editing with no plugin execution
```

Files must be valid UTF-8 without NUL bytes. UTF-8 BOM, LF/CRLF/CR, mixed line
endings, trailing whitespace and the presence/absence of a final newline are preserved.
CRLF is one logical line break. Buffer/API byte offsets retain raw newline bytes;
RET follows a uniformly detected file convention and paste never normalizes bytes. The default TAB inserts four ASCII spaces, not a tab character.
The X11 frontend also works through XWayland; it is not a native Wayland frontend.
Windows and macOS are not supported by this implementation.

## Use the supplied .emacs equivalent

```sh
./build/cpymacs --config examples/dotemacs.py example.py
./build/cpymacs --nox --config examples/dotemacs.py page.html.j2
```

The profile installs Python/Cython, web, JavaScript, TypeScript, PHP, CSS and Jinja2
mode policies; the upstream cyberpunk-theme 1.22 basic face palette; and `C-c C-r` Python
formatting. Mode detection and syntax highlighting are plugins, not GUI widgets.

Global defaults and Python/Cython use four spaces. The profile intentionally
changes **only web-related modes to two literal spaces**, matching the supplied
configuration. RET inserts a plain newline in these web modes; electric indentation
and reindent-on-yank are not enabled.

Formatting runs optional `isort --quiet`, then optional
`autopep8 --in-place --ignore=E501`, using a temporary file in the source directory
when writable. Missing executables are ignored. A failure, timeout, invalid UTF-8,
or oversized output leaves the buffer unchanged. Diagnostics go to
`*Python formatter*`, and temporary files are removed. Install the formatter
executables separately, for example with your distribution's packages or a virtual
environment on `PATH`. Startup never installs packages or contacts ELPA/MELPA.

These plugins recreate the configuration's editing policies. They implement basic cyberpunk face RGB values, while full web-mode, js2-mode,
CC Mode, tree-sitter, font shaping and every Emacs theme face remain outside this editor. See the [setting-by-setting migration map](docs/migration.html).

## Mouse, literal paste and PuTTY (0.2.1)

The X11 GUI has ordinary **Copy / Cut / Paste** on right-click. Copy keeps the
selection; a right-click inside it preserves it, while a right-click outside moves
the insertion point to that location. Cut and Paste are single Undo operations.
Mouse clipboard actions do not read or modify the Emacs kill ring. `C-y` / `M-y`
stay keyboard kill-ring commands; keyboard kills do not overwrite the OS clipboard.
Explicit OS clipboard shortcuts include Ctrl+Insert / Shift+Delete / Shift+Insert.

Mouse selection has the cyberpunk secondary-selection background **#5f5f5f**;
keyboard mark selection retains region background **#7f073f**. Mouse selection
highlights actual document characters, including real trailing spaces and tabs,
but not the UI padding beyond a line ending or on an empty line. Newline bytes
still copy correctly. Typing, Delete and Backspace replace/delete a mouse-selected
range; ordinary arrows collapse or clear it. Keyboard mark behavior is retained.

The GUI supports selected-text drag move / Ctrl-drag copy and incoming Xdnd
UTF-8 text / local-file drops. Cross-buffer drag moves are rejected; use copy/paste.
Middle-click pastes PRIMARY. Unicode clipboard conversion is lossless or rejected.
Large INCR transfers no longer acknowledge the initial property twice, avoiding a
race that could delete the first incoming chunk. Empty/unsupported clipboard data
never falls back to stale kill-ring content.

**The TUI defaults to `--tui-mouse=terminal`.** It does not capture the mouse, so
PuTTY's normal drag selection and right-click paste work with the Windows clipboard
without Shift. For a conventional right-click menu, select Windows under PuTTY's
Window / Selection / Action of mouse buttons. If desired, disable Auto-copy
selected text so Copy is explicit. PuTTY itself controls this native selection's
highlight, screen-padding behavior, copied screen text and mouse bindings; the
editor cannot apply its document-only selection painting to PuTTY's native overlay.

For application-controlled selection and text dragging, explicitly use
`--tui-mouse=editor`. Its Copy / Cut / Paste menu uses a separate **in-process editor
clipboard**, not the Windows clipboard and not the kill ring. The mouse/keyboard
background distinction and no-padding painting apply in this mode. To reach
PuTTY's OS clipboard while this mode captures the mouse, use its native Shift
mouse overrides or Shift+Insert. Standard PuTTY does not offer OSC 52 clipboard
access to the remote application. CPYMACS_TUI_MOUSE sets the default; CLI wins.

Paste preserves received text, tabs, whitespace and raw line endings, replaces an
active region in one undo group, and never automatically indents. Keep PuTTY
**Disable bracketed paste mode** unchecked. Transfers remain buffered until the
end marker even across long pauses. Without delimiters, paste and ordinary typed
commands cannot be reliably distinguished. PuTTY may itself convert OS newlines
to CR or filter controls before transmission; bytes already changed by the client
cannot be reconstructed by the editor.

Invalid UTF-8, NUL-containing and oversized transfers are rejected without partial
insertion. Selection/copy/drag transfer size is bounded to 2 MiB; GUI incoming paste
to 8 MiB; every serialized protocol frame must fit 16 MiB. Use UTF-8 under PuTTY
Window / Translation and permit ANSI/256 colors under Window / Colours.

```sh
./build/cpymacs --version
# cpymacs 0.2.1
./build/cpymacs --nox example.py

# Exact RGB on a known 24-bit-compatible client / multiplexer:
./build/cpymacs --nox --tui-colors=truecolor example.py
```

The default palette matches basic **n3mo/cyberpunk-theme.el 1.22** RGB values. GUI
and truecolor use those values directly; 256-color terminals approximate them.
Fonts, terminal cells and simplified syntax modes prevent a full pixel-identity
claim. `--tui-colors` accepts auto (default), 256, truecolor and mono. AUTO never
promotes COLORTERM hints to RGB. `--tui-cursor` accepts block or terminal.
Environment defaults are CPYMACS_TUI_COLORS / CPYMACS_TUI_CURSOR; CLI wins.
[Terminal colors](docs/terminal-colors.html) records the reference values and limits.

## Customize with Python

The default configuration location is `$XDG_CONFIG_HOME/cpymacs/init.py`, or
`~/.config/cpymacs/init.py`. `--config FILE` is repeatable and loads additional files
in order. `-q` / `--no-user-config` skips the default file, not bundled mode plugins.

```python
from cpymacs import api
from cpymacs_plugins import dotemacs

dotemacs.install(api)
api.set_option("line_numbers", True)

def insert_timestamp(editor):
    from datetime import datetime
    editor.insert(datetime.now().isoformat(timespec="seconds"))

api.add_command("insert-timestamp", insert_timestamp)
api.bind_key("<f5>", "insert-timestamp")
```

The [Python API](docs/api.html) is UI-independent. Text positions are zero-based
UTF-8 **byte** offsets; `goto_character()` uses zero-based Unicode code points.
The interactive `M-x goto-char` command follows Emacs's **one-based** convention.
Configuration and plugins are trusted code with your operating-system permissions.
Do not load code from untrusted repositories.

## Attach independent clients

```sh
# Terminal A: run a persistent, foreground backend.
./build/cpymacs --server "$XDG_RUNTIME_DIR/cpymacs.sock" \
    --config examples/dotemacs.py example.py

# Terminal B: attach the native terminal frontend.
./build/cpymacs --nox --connect "$XDG_RUNTIME_DIR/cpymacs.sock"

# Terminal C: attach the native GUI frontend to the same session.
./build/cpymacs-gui --connect "$XDG_RUNTIME_DIR/cpymacs.sock"
```

Use `M-x detach-client` to disconnect a frontend without discarding backend state.
Use `C-x C-c` to quit the shared editor, with a modified-buffer confirmation. The
server is a single shared session: clients share buffers, point, minibuffer and
window layout, not independent Emacs frames. Do not issue simultaneous editing
commands from multiple clients expecting collaboration or conflict-free merging.
Use a private directory such as `$XDG_RUNTIME_DIR`; create one if that variable is
unset. The socket has mode `0600` and Linux peer-UID checks. A preexisting socket
path is never overwritten automatically.

## Familiar editing keys

| Keys | Commands |
| --- | --- |
| `C-f C-b C-n C-p`, `C-a C-e`, `M-f M-b`, `M-< M->` | Character, line, word and buffer movement |
| `C-SPC`, `C-x h`, `C-x C-x` | Mark, whole-buffer selection, exchange point/mark |
| `C-k`, `C-w`, `M-w`, `M-d`, `M-DEL`, `C-y`, `M-y` | Kill, copy, kill words, yank, rotate kill ring |
| `C-/`, `C-_`, `C-x u`, `C-?` | Undo; explicit redo with `C-?` |
| `C-s`, `C-r`, `M-%` | Incremental literal search and query replace |
| `C-x C-f`, `C-x C-s`, `C-x C-w`, `C-x C-c` | Open, save, write, quit |
| `C-x b`, `C-x k`, `C-x C-b` | Switch, kill, list buffers |
| `C-x 2`, `C-x 3`, `C-x o`, `C-x 0`, `C-x 1` | Split, select, delete windows |
| `C-u`, `M-0` ... `M-9`, `M--` | Numeric arguments |
| `C-x (`, `C-x )`, `C-x e` | Record, end, replay keyboard macro |
| `M-x`, `M-g g`, `C-g`, `C-h b`, `C-h m` | Commands, goto line, cancel, help |

See [Commands](docs/commands.html) for behavior and exceptions. In the terminal,
Alt is represented by ESC-prefixed keys. Fragmented CSI/UTF-8 input is retained
across reads; a bare ESC has a short disambiguation timeout.
`C-h` is help; DEL is backward deletion. GUI clipboard integration supports X11
UTF8_STRING and INCR transfers. The terminal supports bracketed paste, not OSC 52
clipboard export.

## Documentation and GitHub Pages

Open `docs/index.html` directly in a browser. The site is static, English-only,
uses relative links, and needs no JavaScript, external fonts or documentation build.

For branch-based Pages publishing, choose your publishing branch and `/docs` under
**Settings > Pages**. No repository has been published automatically by this source distribution.

## Verification and performance

```sh
ctest --test-dir build --output-on-failure
./build/bench_text 64 20000

cmake -S . -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=Debug \
    -DCPYMACS_SANITIZERS=ON -DCPYMACS_LTO=OFF \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build-asan -j
ASAN_OPTIONS=detect_leaks=0 ctest --test-dir build-asan --output-on-failure
ASAN_OPTIONS=detect_leaks=1 ./build-asan/test_text
ASAN_OPTIONS=detect_leaks=1 ./build-asan/test_term_style
```

The property suite checks randomized UTF-8/CR/LF/CRLF editing against an independent
reference string, including CRLF pairs split across pieces. Backend, rendering, real PTY and production GUI-event/clipboard tests cover the
0.2.1 fixes. Headless GUI tests simulate Xlib boundaries while using the real backend. Unix-socket and
X11 event tests explicitly skip when the environment prohibits those sockets.
The supplied verification environment ran PTY and headless tests but could not
run real X11 windows or a Windows PuTTY executable. LeakSanitizer is also blocked
by ptrace there; ASan/UBSan checks use detect_leaks=0.
[Verification](docs/verification.html) lists executed checks and skips.

Historical 0.2.0 before/after benchmarks against the supplied 0.1.2 source are
reproducible. Their stored numbers were not remeasured for 0.2.1:

```sh
python bench/compare_core.py /path/to/0.1.2-build build
python bench/compare_tui.py /path/to/0.1.2-build/cpymacs build/cpymacs
```

Recorded JSON is in `bench/core-comparison.json`, `bench/tui-comparison.json` and
`bench/native-comparison.json`. The native record explicitly retains medians only
and includes the small loading/typing costs of CR-aware bookkeeping.
Long-line backward movement, backward search and terminal bursts improve markedly
in those specific workloads; [Performance](docs/performance.html) states the limits.

## Layout and installation

```text
src/                     Native text engine, commands, protocol, Python bridge, UIs
include/                 C interfaces
python/cpymacs.py         Public customization API
python/cpymacs_plugins/   Major modes, highlighting policies, theme, formatter
examples/                Python configuration examples
tests/                   Property, backend integration and real frontend tests
bench/                   Reproducible native and protocol benchmarks
docs/                    Static English documentation and verification report
```

```sh
cmake --install build --prefix "$HOME/.local"
```

The installed executable looks for plugins in `../share/cpymacs/python` relative to
its executable directory, then the configured source/installation directories.
`CPYMACS_PYTHON_DIR` explicitly overrides the plugin directory. Add `~/.local/bin` to
`PATH` when installing locally.

## Safety and known limits

Save uses a same-directory temporary file, file fsync, rename, and best-effort directory fsync.
External-change checks prevent a known stale buffer from silently overwriting a
changed file. Permission bits are copied when possible; hard-link identity, ACLs and extended
attributes are not. See [Safety](docs/safety.html) before editing valuable files.
There is no automatic crash recovery, autosave journal, backup generation, binary
editing, legacy-encoding conversion, LSP, debugger, terminal emulator or Lisp runtime.
Keep backups or version control. An out-of-memory condition terminates the process.

## License and origin

MIT, preserving the simplepypad copyright in [LICENSE](LICENSE). This is a native
architectural rewrite of the supplied Python/Tkinter/curses project, not an Emacs
fork. GNU Emacs Lisp packages cannot be loaded. Old simplepypad plugins that access
Tk widgets or curses windows must be rewritten against the UI-independent API.
