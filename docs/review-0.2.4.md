# cpymacs 0.2.4 review

On 2026-11-29 the supplied 0.2.3 became terminal-only. `cpymacs file.py`
stopped consulting `DISPLAY`. The release removed `src/gui_x11.c`, GUI
drivers, tests and installation, X11 discovery and linkage, frontend flags,
font controls and scaling. Themes, syntax and search colors remained. Help,
documentation and harnesses changed accordingly. See [migration](usage.md)
for obsolete launcher flags and `cpymacs-gui` cleanup.

## Implementation and measurements

KMP skipped piece interiors missing a required completion byte while retaining
cross-piece matches and linear worst-case behavior. Reverse single-byte search
used `memrchr()`. File opens transferred ownership of the read buffer instead
of copying. Counts and long motions used 4,096-byte blocks with UTF-8 and CRLF
support. Small motions kept their original path. The renderer fetched geometry
once per frame and cached ANSI strings until theme changes. JSON Lines used
offsets, `writev()` and parser reuse. Editing skipped inactive lexical caches
and filtered bindings by first character.

Medians of seven alternating runs per version on one host with GCC 14.2.0
Release/LTO, matching harness and version-specific headers and libraries.
[Conditions and samples](performance-0.2.4.json).

| Workload | 0.2.3 | 0.2.4 | Time ratio |
|---|---:|---:|---:|
| 12 repeated-prefix forward misses on 8 MiB | 169.34 ms | 1.36 ms | 124.15× |
| 12 repeated-prefix reverse misses on 8 MiB | 183.05 ms | 1.66 ms | 110.01× |
| 12 ordinary reverse misses on 8 MiB | 7.76 ms | 1.63 ms | 4.75× |
| 12 round trips across a 1 MiB ASCII word | 879.09 ms | 61.23 ms | 14.36× |
| 24 round trips of 100,000 characters | 57.87 ms | 7.09 ms | 8.16× |
| 3,000 plain frames at 50 × 160 | 50.03 ms | 34.67 ms | 1.44× |
| Same with syntax colors | 186.31 ms | 153.61 ms | 1.21× |
| Open 64 MiB through backend protocol | 115.69 ms | 82.27 ms | 1.41× |

Native peak RSS fell 47.6%, from 137,600 to 72,064 KiB, excluding Python
plugins and display. The repeated-prefix stress case searched for patterns
such as `aaaaaz` among repeated `a` bytes. Search and motion omit startup,
IPC and drawing. Rendering sent fresh snapshots to `/dev/null` without
copy/free time or emulator latency.

Key-plus-snapshot round trips barely changed, from 0.1668 to 0.1625 ms on
1 MiB and 0.1642 to 0.1630 ms on 64 MiB. Ordinary forward misses and cold
lexing also stayed similar. Native open medians were 270.81 and 90.41 ms,
but ranges were 115.74–406.44 and 84.03–166.38 ms. The table uses the
separate protocol workload. Build each version in its own `build/` first.

```sh
python bench/compare_release.py /path/to/0.2.3 /path/to/0.2.4 --runs 7
python bench/compare_protocol.py /path/to/0.2.3/build /path/to/0.2.4/build --samples 7
```

## Fixes

- Read zero-stat-size regular files such as `/proc/version` to EOF. Validate
  whole key arrays, including empty and oversized keys. Stop at quit or detach.
- Halt macros at the first failure and reject redefinition during playback.
  Report applied undo/redo and clear the selection before returning a history
  shortage. A zero count sends no notification.
- Middle-click pastes only at document positions. Drag selection stays in
  its original pane. Ignore horizontal wheel and unsupported button reports.
- Consume complete JSON lines before checking remaining frame length. Flush
  replies after client write-half close. Reject a backslash followed by raw
  non-ASCII while retaining valid escaped backslashes followed by Unicode.
- Handle SIGTERM/SIGINT while idle or waiting on an incomplete line. Reject
  conflicting backend options and terminal launches without a TTY before
  executing configuration.

## Verification

Release and ASan/UBSan each passed 14 CTest groups, 209 of 211 Python cases
with two environmental skips, native text, colors, framing and documentation.
Main new regressions failed on 0.2.3. Coverage included random edits,
search, Unicode and EOL references, PTY key handling, paste, search colors,
theme changes, mouse, resize and restoration, Python hooks, save, undo and
macros. Relocation loaded the moved Python modules outside the checkout,
reported 0.2.4 and showed no GUI binary or X11/Xft/XCB dependency.

AF_UNIX restrictions skipped persistent-server connection and attached-client
colors. Socketpair, framing and half-close responses ran. Physical terminals,
Windows PuTTY and Japanese IME use were untested. Tracing constraints required
`detect_leaks=0`. See [verification](verification-0.2.4.json) and the release,
sanitizer and installation logs in `test-logs/0.2.4-*`.
