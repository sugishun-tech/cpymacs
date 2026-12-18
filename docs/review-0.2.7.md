# cpymacs 0.2.7 review

The baseline was `cpymacs-0.2.6(1).zip`. A split tree replaced the
single-orientation equal grid.

## Window geometry

Only the selected window split on `C-x 2` or `C-x 3`, retaining the extra
cell on odd dimensions. Nested orientations were allowed. `C-x o` walked
layout order. `C-x 0` gave space to the preceding sibling when possible,
otherwise the next. `C-x 1` retained the selected point. Same-direction
splits shared a parent. Deletion collapsed redundant parents. Recording
integer dimensions prevented rounding drift. No window operation discarded
unsaved buffers.

`tests/capture_emacs_windows.el` captured [GNU Emacs 30.1 coordinates](emacs-window-reference-0.2.7.json).
`tests/test_emacs_windows.py` matched 46 stages across ten fixed-size
patterns without requiring Emacs at test time. Deletion chose the absorbing
neighbor rather than reproducing Emacs's recent-use history. Resize policy
and arbitrary configurations were outside this comparison.

The tree survived shrink and restoration. One row showed the minibuffer
only, two added one text row. Rendering handled 1 × 1 through the upper-left
200 × 500 cells. Normal panes required 12 × 3 with at most eight panes.
Failed splits kept the layout. A dedicated one-cell separator excluded text,
clicks and selection while the modeline used full width. Paging and centering
used pane height. Request dimensions applied before commands even with
`no_snapshot=true`.

Preview, help and diff restored the tree, pane points and scroll positions.
Scrolling another view of the same buffer left the selected point alone.
Hook edits updated saved positions. Tiny unsplittable windows rejected
preview without losing the edit target. Both `M-C-v` and `C-M-v` scrolled it.

## PTY input

CSI-u Ctrl-x, xterm modifyOtherKeys Ctrl-x and a key-release report between
ordinary Ctrl-x and its suffix all leaked `o01` in 0.2.6. Each left the
document empty in 0.2.7. Separate pane positions confirmed actual switching,
deletion and maximization. Plain rapid Ctrl-x alone did not reproduce the
problem. The original user's exact bytes were unavailable.

The decoder normalized extended controls and ignored releases, standalone
modifiers and lock reports. It checked numeric overflow, consumed oversized
sequences to the end, recovered on ESC or C-g and avoided dispatching
unsupported Super/Hyper combinations as plain keys. It accepted extended
F8 and C-g and up to 32 associated code points. Bracketed text stayed
literal. No extended protocol was forced on the terminal.

[Input bytes and outcomes](terminal-input-0.2.7.json) include 1,000 repeated
sets, split writes, 256-event boundaries, delayed responses, focus, mouse
motion and resize. References include the
[Kitty keyboard protocol](https://sw.kovidgoyal.net/kitty/keyboard-protocol/),
[XTerm control sequences](https://invisible-island.net/xterm/ctlseqs/ctlseqs.html)
and [Emacs window deletion](https://www.gnu.org/software/emacs/manual/html_node/elisp/Deleting-Windows.html).

## Measurements

One warm-up per binary, nine paired runs alternating order on the same
Release/LTO host. Medians follow.

| Workload | 0.2.6 | 0.2.7 | Change |
|---|---:|---:|---|
| Three cold scans of 100,000 Python lines | 49.362 ms | 15.630 ms | 68.34% less time |
| 4,000 warm 40 × 100 Python viewports | 981.788 ms | 972.579 ms | 0.94% difference |

Off-screen scanning skipped identifier and number classification while
tracking multiline strings and comments. The full-color path agreed in
101,592 comparisons across eight dialects and nine states, including
non-NUL-terminated data, truncation, random inputs and long lines. Search
ratios stayed near 0.99–1.03. Viewport included JSON, excluding startup,
IPC, drawing and first lexing. See [samples](performance-0.2.7.json),
`bench/bench_search_syntax.c` and `bench/bench_viewport.c`.

## Verification

Release and ASan/UBSan each passed 21 groups, 335 of 338 Python tests,
with three AF_UNIX listener skips. Coverage included 18 layout tests,
38 PTY cases and 22 save/exit checks. Layout exercised 1,200 random actions,
70 delete-and-resplit cycles at eight panes, tiny terminals, restoration,
odd dimensions and preview cancellation. PTYs covered ordinary and extended
keys, paste, mouse, resize and separators. Socketpair and framing ran.
Relocation checked Python modules, indentation, nested splits, paste/save
bytes and exit. Windows PuTTY, physical IME and LeakSanitizer were untested.
See [verification](verification-0.2.7.json) and `test-logs/0.2.7-*`.
