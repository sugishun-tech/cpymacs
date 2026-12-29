# Changelog

## 0.2.16 - 2026-12-30

- Protect saved files and unrelated replacements during checkpoint refresh and cleanup. Keep private recovery, backup and extracted files readable by their owner under restrictive umasks. Bound long recovery labels and report damaged metadata without hiding other checkpoints.
- Recheck file destinations when a previously missing parent directory appears. Dired carries the confirmed file identities through batch preflight and handles oversized regexp repeat counts.
- Preserve UTF-8 cursor positions through completion window changes, line-ending conversions, undo, redo and save hooks. Respect dangling symlinks and literal tilde entries during filename completion.
- Keep Write File, replacement and line-ending answers tied to their original buffer. Check the source buffer ID on terminal drags. Preserve clipboard state on rejected or empty external drops, clear pending prefixes on successful paste and expire yank-pop across direct saves. Echo explicit null request IDs.
- Bundle cpydiff 0.2.1. Resolve relative Ediff arguments from the starting buffer and compare live drafts even when the file has yet to be created or its disk contents have grown.

## 0.2.15 - 2026-12-27

- Show `*Completions*` as a read-only buffer in a bottom window. Keep the minibuffer live while moving between editing windows and the list. Revisit a dismissed list with `C-x b`.
- Match the horizontal grid, help lines, paging and separate cursor positions observed in GNU Emacs 30.1 in a terminal. Preserve the list when editing the input. Restore the initiating pane before accepting a file, a directory or a plugin reply.
- Test split layouts, narrow terminals, literal filenames, repeated completion, cancelled saves, Dired and cpydiff prompts. Add an [optional live comparison](docs/README.md#development).

## 0.2.14 - 2026-12-27

- Match more GNU Emacs 30.1 terminal completion sequences. Repeating TAB after completing a directory or an exact prefix can now show alternatives immediately. Add a horizontal list, M-v, Alt+arrow previews, path history, word editing and partial completion. Keep the current window layout and the rest of the path intact.
- Complete files and directories in C-x d. Browse one file or a basename pattern, refresh selected lines, hide rows, navigate marks, flag by regexp and make relative symlinks. Honor explicit counts even for M-1. Recheck sources during batch operations.
- Bundle cpydiff 0.2.0 with native minibuffer prompts. In two-way comparisons a/b keep the selected difference in place. Use r a/r b to restore, w a/w b to save, ! to recompute and # # for whitespace. See the [migration notes](docs/usage.md#compare-files).
- Restore the previous buffer when closing a file, preserve separate Dired cursor positions and identify default buffers by ID even when their names are clipped. Resolve relative Write File names against the displayed directory.
- Extend the [Python API](docs/api.html) with buffer prompts, prefix information, buffer metadata and per-line cursor mapping. Run the cpydiff suite from CTest alongside Dired, protocol and terminal regressions.

## 0.2.13 - 2026-12-22

- Add [Dired](docs/dired.md) in Python. Visit a directory from the command line, C-x d or C-x C-f. Jump to the current entry with C-x C-j. Browse, mark, copy, rename, link and flag entries for confirmed deletion.
- Start Find File in the active file's directory or the current listing. Tab completes a common prefix and adds a slash to directory names. Browse ambiguous matches in *Completions* with Tab, M-v and Return.
- Install and activate Dired and cpydiff in source builds, CMake installs and Debian packages before user configuration. Register the Python/Cython formatter commands by default. No init.py changes are required. The dotemacs profile remains optional.
- Extend the Python API with minibuffer callbacks, listing directories, buffer enumeration and copying to the kill ring. Test both command and terminal input, filesystem changes and relocation.

## 0.2.12 - 2026-12-21

- Open .tsv files in tsv-mode regardless of extension case. TAB inserts a literal tab by default, so consecutive tabs preserve empty fields.

## 0.2.11 - 2026-12-19

- Fix the CI transport test. Its launcher passed the backend-only option `-q` to `--connect`, so the frontend rejected its arguments before reaching the test server. Pass `-q` only when starting a local backend.
- Exercise connection argument handling even on hosts that deny Unix listeners. Report startup errors directly and read the complete snapshot request before simulating a truncated reply.
- The 0.2.10 tag already exists. Use 0.2.11 for the corrected package. Editor behavior and cpydiff 0.1.1 are unchanged.

## 0.2.10 - 2026-12-19

- Recognize both CSI encodings of F8 and bracketed paste throughout manual capture. A malformed mouse report can no longer hide NUL or swallow cancellation. Reject truncated UTF-8 before a raw C1 end marker without losing the next key. Keep target-EOL conversion, literal mode and terminal mouse ownership unchanged.
- In safety mode, check that the verified backup is still reachable before and after replacement. Recheck the destination after readback. If replacement may have happened, leave the draft dirty and state whether the backup location is confirmed. Repair missing or changed recovery copies even without another edit. These checks add metadata lookups.
- Report edits made by after-save hooks as unsaved in both modes. Preserve undo, redo and retry after a short write.
- Keep plugin and subprocess I/O out of the JSON stream. On stdio backends their standard input now reads EOF and standard output goes to standard error. Pass explicit input and output streams to tools that require them. Avoid root-owned Python bytecode caches on privileged launches.
- Notice backend death while the terminal is idle and report child exit status or signal. Restore the terminal on interrupted startup. Allow safety recovery to finish when a pending large reply is blocked and the backend receives a termination signal.
- Record the key that exits incremental search once in a keyboard macro. Restore the search anchor when reversing a failed search. Index bindings by the first key while retaining mode-local precedence. Generate fewer offscreen syntax spans on long token-dense rows.
- Update optional cpydiff from 0.1.0 to 0.1.1. Finish a three-way merge even when the result already matches B, preserving B's undo history. Warn about edits made after a save. Reinstall the optional module and restart to update it.
- Add a numeric-tag Debian stable amd64 release workflow and a checked source manifest. Consolidate the English manual under [docs](docs/README.md). Installed HTML moves into the docs subdirectory with a redirect at the previous index. No config or file-format migration is required. See the [measurements and limits](docs/verification-0.2.10.md).

## 0.2.9 - 2026-12-07

- The 2026-12-15 updates retained this version. They added an independent editing model, terminal stream and audit tests, file-size limit handling, and the separately versioned cpydiff 0.1.0 plugin.
- Revise 0.2.9 with fast mode as the default, opt-in `--safety`, explicit `--fast`, `CPYMACS_MODE` precedence, visible mode labels, and backend-owned policy on connect.
- Skip automatic scans, SHA-256/readback, backups and recovery in fast mode while retaining UTF-8 validation, atomic replacement, stat conflict checks, metadata and fsync error handling.
- Use one json-c decode after strict grammar validation for both ASCII and Unicode; avoid the throwaway parse and unnecessary UTF-8 copies. Reject non-finite decoded numbers before they can corrupt JSON responses.
- Optimize saved-state saves and special-character navigation; remove redundant post-save SHA-256 computation without removing safety-mode byte comparison. Verify saved file length in both modes.
- Accept a trailing slash in recovery directory settings; add startup-mode, independent JSON-oracle and mode-specific storage regressions.

- Fix silent replacement of valid supplementary Unicode scalars during strict JSON transport. Verify raw and escaped JSON round-trips for every non-NUL Unicode scalar.
- Reject malformed UTF-16 escapes, NUL keys/values and overflowing JSON integer values before dispatch; keep the ASCII command path to one parse.
- Consume raw C1 terminal control sequences without leaking their payload into document text; preserve UTF-8 continuation bytes and fragmented paste framing.
- Add revision-bound special-character review and mixed-EOL save guards, with Unicode 17.0 policy, unchanged-line baselines and `safety-check`, `safety-next`, `safety-approve` commands.
- Verify external file contents, backup bytes and written bytes; keep three private previous versions, preserve metadata, fail on durability errors, protect hardlinks and changed symlink/directory paths, and avoid rewriting unchanged files.
- Add separate throttled recovery checkpoints and verified extraction to a new file; normal save/discard cleans the corresponding checkpoint.
- Fix Python callback reference lifetimes, option conversion reentry, and query-replace coordinates after modifying hooks.
- Add an independent Git-index text-safety checker, optional non-executing Python syntax checks, a pre-commit example, pinned-data generator and Release/sanitizer CI workflow.
- Extend regression, property/reference-model, pseudo-terminal, save fault-injection and recovery tests. See `docs/review-0.2.9.md` for measured scope and limits.

## 0.2.8 - 2026-12-05

- Prevent recognized OSC/DCS/APC and CSI terminal responses from becoming document text or cancelling pending C-x prefixes. Preserve fragmented replies, literal bracketed paste, manual F8 capture and unrelated Meta bindings.
- Stop busy polling after a lone ESC becomes a fragmented CSI/SS3/Meta UTF-8 sequence. Keep Ctrl-0/Ctrl-1/Ctrl-9 modifiers; reject accidental C0/C1 key-token bytes before a key batch can partly execute.
- Render nonprintable Unicode safely as one-cell placeholders instead of generating terminal controls. Stream through long combining-character runs so later visible text remains visible, with a bounded display-only zero-width budget and original byte offsets preserved.
- Fix append-store source aliases across allocation growth and retain owned replacement input. Add randomized/property and sanitizer regression coverage.
- Finalize kill/yank/open-line/transpose/case-conversion/drag cursor and history state before text_changed hooks. Preserve hook edits and disable stale yank-pop ranges. Protect user-edited diagnostic buffers from refresh overwrites.
- Include ctime in external-file conflict detection, preventing same-size edits with restored mtime from being silently overwritten.
- Skip irrelevant key-binding scans without changing custom bindings or prefixes, avoid temporary single-key copies, batch small fragmented writes, and reuse theme color quantization. Record workload-specific alternating measurements against 0.2.7.
- Verify all 21 CTest groups in Release and ASan/UBSan builds: 356 Python cases (353 pass, three environment-dependent skips), native properties and lexical checks. Add installation/relocation validation and reproducible benchmark harnesses; see docs/review-0.2.8.md.

## 0.2.7 - 2026-12-01

- Replace the uniform single-orientation layout with a fixed-capacity window tree. Split only the selected window in half, preserve odd-cell rounding and display-order cycling, and delete locally into an adjacent sibling. Compare 46 geometry stages against an actual GNU Emacs 30.1 run.
- Preserve nested layouts across terminal shrink/grow cycles, safely handle 1x1 terminals, reserve visible side separators, reject impossible splits, and base page movement/recentering on the selected window's text height.
- Decode common CSI-u and xterm modifyOtherKeys input. Ignore release and standalone-modifier reports so they cannot cancel C-x; discard overlong escape tails. Preserve legacy raw input, ordered key batches and paste semantics.
- Restore saved window trees, points and viewports after close previews. Keep same-buffer preview scrolling from moving another window's point; relocate parked points through save-hook edits and safely reject previews that cannot fit a single tiny window.
- Reduce cold lexical-state scanning of offscreen lines. Verify equivalence with 101,592 comparisons across eight dialects and all lexical states; include alternating same-harness measurements against 0.2.6.
- Add window-tree, actual-terminal key, resize, separator, save-preview and lexical-state regressions. See docs/review-0.2.7.md for measured scope and limitations.

## 0.2.6 - 2026-12-01

- Replace append-only Python/Cython TAB with native structural indentation candidates: choose the likely level first, then cycle rightward and wrap. Reuse a lexical prefix checkpoint and repeated-TAB candidates; preserve text-relative point, Unicode, line endings, paste bytes and undo history. Handle enclosing suites, branch headers, continuations, comments, strings and Cython declarations.
- Add per-language `api.configure_mode` settings for spaces/tabs, indentation width, tab display width and automatic indentation. Preserve four-space ordinary defaults and the optional profile's two-space web defaults. Explicit settings win over the profile, including its mode-local TAB binding.
- Reproduce GNU Emacs 30.1 default per-buffer save questions and long-answer exit/kill confirmations, verified with an actual Emacs executable. Implement all listed save choices, preview/help/diff, filename continuation, save-all and save-some-buffers. Failed saves never discard editing buffers. Keep protection for modified unnamed buffers.
- Prevent help and buffer-list diagnostics from overwriting ordinary editing buffers with matching names. Preserve filename length and UTF-8 boundaries in close prompts.
- Reduce LF-only file-open scanning and redundant viewport line/column lookups. Keep inactive split-pane points visible after edits and history traversal; reset indentation cycling after explicit pointer moves.
- Add focused indentation, mode-setting, close-prompt and split-pane regressions, Emacs prompt reference capture and native performance benchmarks. See `docs/configuration.md`, `docs/review-0.2.6.md` and the 0.2.6 verification records.

## 0.2.5 - 2026-11-30

- Decode terminal paste CR/LF/CRLF to the destination buffer's EOL convention, preventing CR-only PuTTY-style input from silently corrupting Unix configuration files. Preserve indentation, literal tabs, blank lines and trailing whitespace; raw file I/O and internal clipboard/kill-ring operations remain byte-exact.
- Add explicit F8 paste capture for terminals without bracketed paste: F8 starts/commits, C-g cancels. Paste is one undoable insertion; stale destinations, invalid UTF-8 and oversized payloads are rejected atomically. Correct JSON-size accounting for newline/tab-heavy pastes.
- Clear pending key/numeric prefixes after successful paste. Carry actual leading tabs and spaces when typing an indented newline.
- Add `set-line-ending` to repair existing files explicitly, preserve cursor positions and final-newline presence, and undo/redo both conversion and future EOL preference. Finalize conversion metadata before invoking editing hooks.
- Protect ordinary editing buffers and saved diagnostic buffers from same-name Python diagnostic logs overwriting their text and undo history.
- Retain external runtime library search paths on installation so a non-system embedded Python remains loadable after relocating the installation prefix.
- Speed up dense newline lookup with bounded vectorizable counting and block skipping; fold CRLF seam handling into the tree traversal. Replace repeated keyword/builtin list scans with an invalidated per-mode lookup table.
- Add native scalar-oracle, PTY, configuration-file, clipboard, hook and diagnostic regressions, plus reproducible line-map and syntax benchmarks. See `docs/review-0.2.5.md` and the 0.2.5 verification records for measured scope and limitations.

## 0.2.4 - 2026-11-29

- Make the native terminal frontend unconditional. Remove the X11 frontend, its build/dependency/test targets, GUI launcher routing, frontend-selection flags, font API/settings and text-scale commands. A positional `nox` is now a filename.
- Read regular files to EOF, including zero-size procfs files; transfer the read allocation into the piece table without a second whole-file copy.
- Accelerate repeated-prefix and reverse literal searches, large character/word movement, terminal pane/face rendering, queued protocol framing and JSON-line writes. Preserve UTF-8, CRLF, piece-boundary matching and lexical-cache invalidation.
- Correct editor-mouse middle-click destinations, cross-pane selection drags and horizontal-wheel/side-button interpretation. Invalidate cached ANSI faces when themes change.
- Validate complete key batches before editing. Stop queued keys at quit/detach, stop macros at their first failure, and forbid macro redefinition while replaying.
- Notify text-change hooks after partially completed undo/redo that exhausts history; avoid notifications for zero-count history commands.
- Preserve pending replies after a client half-closes its write side; enforce limits per frame and stop processing pipelined requests at quit. Reuse the strict JSON parser without accepting malformed raw Unicode escapes.
- Let idle/partial-frame batch backends stop on SIGTERM/SIGINT while stdin remains open. Reject nonterminal interactive startup before loading configuration and reject conflicting backend modes.
- Add native, PTY, randomized, file, protocol, Python, sanitizer and installation checks; include reproducible per-workload benchmarks and the 0.2.4 verification record.

## 0.2.3 - 2026-11-29

- Highlight the current incremental-search match in yellow, other visible matches in purple, and failed queries in red in both frontends. Include Unicode, tabs, overlapping and multiline matches with bounded viewport work.
- Correct search refinement after repeats, shortening to earlier candidates, direction changes, failed-query recovery, empty-query reset and literal TAB input. Save the origin mark consistently when accepting search.
- Highlight query-replace targets, show the replacement string and completed count, reject read-only replacement early, and stop stale search/replace state before external edits, mouse actions and saving hooks.
- Show minibuffer completion candidates and errors on the active mode line. Add keyboard navigation to context menus, GUI Ctrl+Home/End/Backspace/Delete and explicit clipboard failure messages.
- Search directly over piece-table storage, skipping impossible matches without intermediate text copies. Preserve linear worst-case KMP behavior and cross-piece matches.
- Batch cold lexical-state scanning in 32 KiB blocks and skip offscreen token-color lookups. Fix even-backslash string continuation coloring.
- Skip unchanged terminal rows before constructing SGR output and batch already queued X11 keys while preserving IME, clipboard and pointer ordering.
- Resolve aliases of new-file parent directories to the same unsaved buffer; refuse unresolved symlink targets instead of overwriting the link.
- Support all documented Python option getters, reset all pane positions when diagnostic logs are replaced, and accept 10/20/21/24-color themes with compatible defaults.
- Add search, file-identity, prompt, clipboard and frontend regressions plus 24,000 randomized search comparisons. Record final Release/ASan/UBSan logs and alternating same-harness measurements in docs/.

## 0.2.2 - 2026-11-29

- Reduce README to installation and basic usage.
- Restore randomized treap priorities after splits; coalesce neighboring pieces after deletion; append consecutive input without splitting the tree.
- Speed up UTF-8 validation, piece metrics, ASCII viewport/terminal painting, column scans and single-byte search. Reuse syntax spans without copying unchanged lines; compare formatter output with bounded memory.
- Repair inactive-window positions through edits and history, Unicode case conversion, CRLF transposition, open-line redo, adjacent backward matches, macro completion and stale yank-pop state.
- Accept long IME commits and keypad navigation. Preserve complete UTF-8 in messages, modelines, buffer lists, font/theme names, completion and long key sequences.
- Reject malformed/NUL-containing protocol frames and key arrays before partial execution; avoid FIFO-open hangs and long-filename save failures.
- Protect callbacks from buffer/window destruction and nested saves. Fix binding-table pointer lifetime and long binding-list output. Preserve nested Python arguments and original boolean-conversion errors.
- Correct formatter cursor mapping for CR/CRLF and Unicode separators. Add randomized viewport models, regression tests, sanitizer results and reproducible benchmarks; see docs/review-0.2.2.md.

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
