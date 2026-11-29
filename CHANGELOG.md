# Changelog

## 0.2.1 - 2026-11-29

- Separate mouse clipboard Copy/Cut/Paste from keyboard mark/kill-ring/yank; Copy retains its region and clipboard edits do not change kill-ring contents.
- Track mouse versus keyboard selection provenance. Mouse selections use the cyberpunk secondary-selection background and never paint UI padding beyond line endings; real whitespace and raw newline bytes remain copyable.
- Give mouse selections ordinary text-field typing/deletion and arrow behavior. Right-click inside a selection preserves it; outside places the insertion point.
- Restore C-y to keyboard yank and stop keyboard kills from overwriting the GUI OS clipboard.
- Fix an X11 INCR duplicate property-deletion race that could discard the first incoming clipboard chunk.
- Leave terminal mouse handling to PuTTY/the terminal by default. Optional --tui-mouse=editor uses an independent application clipboard, with no Yank menu.
- Add production GUI-event/clipboard-to-real-backend headless regressions, clipboard isolation tests, PTY mouse-policy and padding/color checks. Real X11 and Windows PuTTY still require external verification.

## 0.2.0 - 2026-11-29

- Preserve raw LF/CRLF/CR and mixed line endings; fix final-empty-line C-e/C-k, CRLF movement/deletion, seam metrics, and CRCRLF roundtrip.
- Paste exactly received text without indentation, atomically replacing active selection; reject invalid/oversized transfers without partial insertion.
- X11 right-click Copy/Cut/Paste, selected-text move/Ctrl-copy, incoming Xdnd text/local files, lossless clipboard conversions and stale-transfer cancellation.
- PuTTY-compatible buffered input, delayed bracketed paste, fragmented UTF-8/CSI, SGR/X10 mouse and internal context menu; native client clipboard remains client-controlled.
- Basic cyberpunk-theme 1.22 RGB faces; no contrast rewrite, syntax-preserving selection, mode-line/cursor/prompt colors and wide-character clipping fixes.
- Backward column checkpoints, reverse search, batched newline/key input, lexical span cache, linear frame scanning and metadata-only idle polling.
- Expanded regression suite and reproducible before/after benchmarks. Real X11/server tests are included but skipped in the verification environment because AF_UNIX listening sockets are forbidden.

## 0.1.2 - 2026-09-24

### Fix legacy PuTTY red text and unwanted underlines

- Remove the unsafe indexed-then-RGB sequence from automatic terminal mode.
  Recognized terminals now receive indexed colour only, including when a remote
  COLORTERM variable claims truecolor. RGB is explicit opt-in, not a fallback.
- Reset attributes for every face and remove intentional underline styling from
  syntax, padding, selections and the software cursor, in every colour mode.
- Use background colour and reverse video for selection/mode-line distinction.
  Keep the high-contrast adapter, fixed extended-colour indices and block cursor.
- Add a regression fixture captured from the actual 0.1.1 default-theme output.
  A model of the PuTTY 0.70 SGR switch reproduces its red, underlined rows; new
  output for both default and cyberpunk themes must pass without those defects.
- Test misleading environment variables, all colour modes, pre-existing underline
  state, both themes, hostile terminal palettes, and preserved syntax colours.
- Update English documentation and record new tests separately from old evidence.
  No Python plugin, backend editing behavior or X11 GUI code is changed.

The 0.1.1 test model consumed unknown RGB groups as a unit. That was an incorrect
assumption for old PuTTY and failed to exercise the reported bug. Its old results
are retained as historical records, not as proof of legacy-client compatibility.


## 0.1.1 - 2026-09-24

### Terminal readability

- Add a native terminal-only high-contrast palette adapter, without changing the
  backend theme, Python theme API, GUI, or user configuration.
- Set foreground and background together; emit an indexed fallback before RGB
  in automatic mode. Never use configurable ANSI colour slots 0 through 15.
- Enforce 7:1 computed sRGB contrast for text, comments, line numbers, selections,
  mode lines and the cursor, including indexed conversion and custom themes.
- Paint a software block cursor, independent of terminal cursor colours, with
  row-cache invalidation on movement. Preserve wide-character positioning and
  minibuffer/split-pane cursor rendering.
- Add `--tui-colors` and `--tui-cursor`, their environment defaults, validation,
  and support for attaching to an existing backend with local display settings.
- Add a no-colour mode using underlines and reverse video, without bold colours.
- Paint all padding explicitly instead of relying on terminal erase backgrounds.
- Add 11 PTY regressions, a 257-palette native test, actual XTerm render evidence,
  and English terminal-colour documentation.

Terminal refusals cannot be overridden. With both extended colour paths disabled,
readability depends on the terminal's own defaults. Windows PuTTY was not executed;
its documented acceptance switches were modeled and XTerm was rendered directly.

## 0.1.0 - 2026-09-24

Initial C11 editor, independent X11 and terminal frontends, Python customization,
Emacs-style command subset, bundled development profile and static documentation.
See `docs/verification-0.1.0.json` for the original release's recorded evidence.
