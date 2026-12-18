# cpymacs 0.2.6 review

The revision of 0.2.5 added structural indentation, mode settings and
save prompts. See [configuration](configuration.md) for keys and examples.

## Indentation

Python and Cython Tab changed leading whitespace while retaining point in
the code. It chose a likely level, advanced rightward and wrapped. Each
change was undoable. An unchanged candidate left the dirty state alone.
Motion including mouse input restarted ranking. Consecutive presses reused
candidates. Forward analysis processed only new lines. Earlier edits, mode
changes and width changes rebuilt state.

Analysis covered enclosing and empty blocks, branches, functions, loops,
brackets, backslash continuations, quotes, comments and Cython declarations.
Triple-quoted content stayed intact. Colons in strings, comments, dictionaries
and slices did not open blocks. The scanner distinguished assignments to
`match` and `case` from headers. It excluded handlers after bare `except:`,
mixing `except` with `except*` and cases after recognizable unconditional
patterns. This structural heuristic accepted incomplete code.

`api.configure_mode` validated all settings before applying `indent_width`,
`indent_tabs_mode`, `tab_width` and `auto_indent`. The default was four
spaces, with two for web modes under dotemacs. Explicit options won during
automatic and manual selection without rewriting text. Return kept the
existing indent bytes. After a multiline header it used the starting line
and configured width, matching Tab even when tab and indent widths differed.

## Save and quit

All three default GNU Emacs 30.1 prompts matched through trailing spaces.
See the [exit reference](emacs-exit-reference-0.2.6.json),
[comparison](exit-prompt-comparison-0.2.6.json) and
[kill reference](emacs-kill-tty-reference-0.2.6.json).
Save, skip, save all, save current only, stop asking, preview, diff, help,
visit and cancellation were supported. `C-x s` only asked about saving.
Final exit required a full yes or no. `C-x k` also accepted y/n/s plus Enter
and defaulted to save then kill. New files prompted for a path. Failed
saves and post-save edits retained dirty text. Unlike default Emacs scratch
handling, modified unnamed buffers still prompted. The comparison excluded
arbitrary configurations, versions, recursive edits and layouts. Preview
used a single linear-time unified diff with three context lines.

Help, buffer lists and save diffs avoided overwriting ordinary name collisions.
Edited diagnostic buffers prompted. Inactive panes recovered after large
deletions and shortened lines. Long paths and Japanese names avoided a
100-byte prompt cutoff. Terminal, F8, mouse and kill-ring whitespace survived.

## Measurements

Same host and Release/LTO flags, warmed, median of seven alternating runs.

| Workload | 0.2.5 | 0.2.6 | Time saved |
|---|---:|---:|---:|
| Load and index 32 MiB LF | 43.966 ms | 21.281 ms | 51.6% |
| 4,000 Python viewports at 40 × 100 | 1,075.009 ms | 972.493 ms | 9.5% |

LF classification skipped unnecessary byte checks and rendering reused line
boundaries and column zero. Open excluded Python, syntax and initial display.
Viewport included JSON but excluded startup, IPC, drawing and cold lexing.
See [samples](performance-0.2.6.json), `bench/bench_open.c` and
`bench/bench_viewport.c`.

`bench/bench_indent.c` measured new work separately from the old space
insertion. First Tab after 50,000 lines took 6.337 ms median, 10,000 repeated
presses took 9.415 ms (0.941 µs each), and moving forward over another
9,999 lines took 15.134 ms in the core, excluding IPC and drawing.
[Indentation samples](indent-performance-0.2.6.json).

## Verification

Release and ASan/UBSan each passed 18 groups and 302 of 305 Python cases.
Three AF_UNIX listener tests skipped. Coverage included 29 indentation,
11 mode and 19 exit cases, plus [23 counterexamples and 160 comparisons
of reused and rebuilt state](independent-indent-review-0.2.6.json).
Relocation without loader or Python overrides checked installed modules,
language settings, literal tabs, paste/save bytes and clean exit.

PTY input, socketpair, framing and paste state checks ran. Physical IME,
Windows PuTTY and LeakSanitizer did not. Very long sequences of combining
characters could still hide later content under the per-row display budget
in this release. Japanese, Unicode, long lines and horizontal scrolling
were exercised. See [verification](verification-0.2.6.json) and
`test-logs/0.2.6-*`.
