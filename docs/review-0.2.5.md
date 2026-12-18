# cpymacs 0.2.5 review

On 2026-11-30 the supplied terminal-only 0.2.4 was compared with the
revision using identical PTY input.

```python
b"if True:\r\tprint('ok')\rprint('done')\r"
```

## Paste and line endings

In 0.2.4 bracketed paste stored CR even though it looked like a line break.
Unmarked input became typing, turning tabs into spaces and adding eight
spaces even to `print('done')`. In 0.2.5 bracketed paste and explicit F8
capture both produced LF with the original tab in a Linux file. The
[hex comparison](paste-reproduction-0.2.5.json) reproduces possible causes.
The user's actual damaged configuration was unavailable. Timing alone cannot
distinguish these bytes from typing. See PuTTY's
[clipboard](https://the.earth.li/~sgtatham/putty/0.85/htmldoc/Chapter3.html#using-selection)
and [bracketed paste](https://the.earth.li/~sgtatham/putty/0.85/htmldoc/Chapter4.html#config-features-bracketedpaste)
documentation.

The new `terminal_paste` operation converted CR/LF/CRLF to uniform destination
CRLF or CR, otherwise LF, leaving existing mixed text alone. Tabs, whitespace,
Unicode and final-newline presence survived. NUL, invalid UTF-8 and excessive
size rejected the whole paste. Manual F8 capture committed on F8 as one undo
step, cancelled on C-g and rejected a changed destination state, including a
resize in this release. Ordinary file I/O, internal clipboard, kill ring and
JSON `insert` preserved raw bytes. Native selection copied screen cells and
could expand tabs, include line numbers and omit clipped columns. See
[current paste behavior](usage.md) for options.

```text
M-x set-line-ending → Enter → lf → Enter → C-x C-s
```

The command also accepted `crlf` and `cr`, preserving BOM and whitespace.
Undo/redo restored EOL preference with text, including inactive pane point.
Preference-only changes left no text history. The one `text_changed`
notification came after committing EOL and history so hook edits or undo
survived. Lost tabs and unwanted indentation still required the original text.

## Other fixes

- Return and C-j retained leading tabs and spaces, including Python's extra
  indentation after a colon. Successful nonempty paste cleared incomplete
  `C-x` and numeric prefixes. Empty and failed pastes left them intact.
- JSON sizing counted two bytes for escaped tabs, CR and LF instead of six,
  accepting 3 MiB of tabs within the limit.
- `api.log()` updated only a dedicated diagnostic buffer and refused collisions
  that had destroyed ordinary text, undo history and dirty state.
- Install retained required nonstandard Python shared library search paths.

## Measurements

Dense newline counting used vectorizable 4,096-byte blocks and skipped
64-byte chunks for line starts. Sparse paths stayed in place. CRLF boundary
correction joined the existing tree walk without extra metadata. Syntax
keyword and builtin lookups used a mode-invalidated hash while retaining
precedence, duplicates and Unicode. Paste dispatch removed a redundant UTF-8
check.

Same host, GCC 14.2.0, matching C harness against each version's own headers
and Release libraries. Line mapping used 200,000 queries on 32 MiB per run,
median of three pairs. Python highlighting used three passes over 20,000
lines, median of seven alternating runs. Times exclude startup, SSH and
terminal display.

| Workload | 0.2.4 | 0.2.5 | Time ratio |
|---|---:|---:|---:|
| 80-byte LF lines, position to line | 175.84 ms | 124.93 ms | 1.41× |
| 8-byte LF lines, position to line | 474.37 ms | 128.29 ms | 3.70× |
| 8-byte LF lines, line to position | 403.77 ms | 127.88 ms | 3.16× |
| 80-byte CRLF lines, position to line | 444.31 ms | 162.40 ms | 2.74× |
| Empty LF lines, position to line | 3,411.40 ms | 135.76 ms | 25.13× |
| Empty LF lines, line to position | 2,950.91 ms | 189.04 ms | 15.61× |
| Python identifier coloring, 600,000 spans | 557.72 ms | 122.25 ms | 4.56× |

Empty lines were a stress case. Ordinary LF line starts took 122.60 and
123.28 ms, with a slower 4,096-byte-line sample of 85.88 to 94.73 ms.
Five paired CPU-time runs gave 2.378 to 2.410 µs per insert/delete and
0.1618 to 0.1639 µs per sequential character, around 1.3% higher. Shared-host
noise and variable read/write times precluded general speed claims.
[Measurements](performance-0.2.5.json) used `bench/bench_line_map.c` and
`bench/bench_syntax_words.c`.

```sh
./build/bench_line_map 8 lf
./build/bench_line_map 80 crlf
./build/bench_syntax_words "$PWD/python"
```

## Verification

Release/LTO and ASan/UBSan each passed 15 groups, including 240 of 243
Python cases and three environmental skips. Native text, color, backend
and HTML checks passed. PTYs exercised split delimiters and UTF-8, controls,
manual confirmation and cancellation, and atomic rejection. Python, INI
and Makefile saves matched expected bytes including tabs, whitespace,
Japanese, BOM and EOF variants. Tests included mixed-ending clipboard
undo/redo, reentrant hooks and pane positions, diagnostic collisions,
keyword precedence and invalidation.

The suite ran 60,000 random edits, 660,000 property checks, 6,000 large
edits, 50,000 sequential inserts and 24,000 search comparisons. An independent
oracle checked 6,240 positions across 39 dense and sparse patterns including
4 KiB boundaries and edited save bytes. Relocation outside the source tree
checked modules and nonstandard Python libraries, paste/save, `--version`,
`--help` and absence of GUI or X11 dependencies.

AF_UNIX restrictions skipped shared server, attached colors and cross-client
paste changes. Socketpair, protocol, state tokens and local PTY cancellation
ran. Windows PuTTY, physical IME and LeakSanitizer were untested.
[Verification](verification-0.2.5.json), `test-logs/0.2.5-*` and
[previous review](review-0.2.4.md) retain the evidence.
