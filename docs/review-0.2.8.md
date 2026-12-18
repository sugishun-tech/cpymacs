# cpymacs 0.2.8 review

On 2026-12-05 the supplied `cpymacs(1).zip` (0.2.7) was revised and
verified. This record covers the source, regressions, harnesses and logs
for that release.

## Terminal and Unicode

The frontend consumed recognized OSC color and clipboard replies, DCS
status and terminal-name responses and Kitty APC replies incrementally
through the terminator, including split reads, without unbounded storage.
C-g and C-x escaped incomplete replies. Unrelated Meta keys remained usable.
CSI status, position and size reports no longer broke a pending C-x and
leaked o, 0 or 1. CSI-u and modifyOtherKeys Ctrl-0, Ctrl-1 and Ctrl-9 kept
their modifiers.

C1 controls were handled for ordinary, Meta and extended input. Backend
`key` and `keys` rejected raw C0, DEL and C1 before executing any element.
Use named `RET`, `C-j` and `TAB` tokens. Files, paste and `insert` kept
document characters. Tests covered CR, LF, CRLF, mixtures, blank lines,
final newline variants, tabs, spaces, Japanese, combining marks, BOM,
fragmented UTF-8 and brackets, bulk paste, F8 and undo/redo. Terminal paste
matched destination EOL without indenting. Internal copies and saves retained
bytes. Unmarked input required explicit F8 capture.

Unprintable Unicode such as U+FDD0 and U+FDDB could previously turn into
terminal control bytes. Rendering used a safe one-column `?` consistently in
text, prompts, horizontal scrolling and point calculations without changing
saved content. Chunked reading kept later visible text after long combining
runs. A 4,096-byte zero-width display budget per row limited response size
while retaining original bytes and offsets. Tests covered edge marks, syntax,
selection, search, hit testing and copying `TAIL` after 10,000 combining marks.

## Storage and hooks

Offsets into the add store survived reallocation, fixing aliased insert
use-after-free without a full copy. Replacement reused the undo copy.
Conflict detection added ctime for same-size external edits with restored
mtime, so metadata-only changes could also require an explicit force save.

Kill, yank, open-line, transpose, case conversion and drag finalized point,
mark and history before `text_changed`. Hook edits or undo kept their point
and invalidated stale yank-pop ranges. Diagnostic refresh protected user
edits and could regenerate a buffer undone to clean state.

## Measurements

Same machine, harness and matching flags, alternating order. Medians used
nine runs for keys and output and five for palette and viewport.

| Workload | 0.2.7 | 0.2.8 | Scope |
|---|---:|---:|---|
| 100,000 ASCII keys | 23.911 ms | 17.907 ms | Dispatch and edit CPU |
| 100,000 Japanese keys | 22.642 ms | 14.118 ms | Dispatch and edit CPU |
| 100 writes of about 2.25 MB after 30,000 edits | 128.857 ms | 79.411 ms | Serialization CPU to `/dev/null` |
| 2,000 theme changes | 393.629 ms | 91.101 ms | Color computation elapsed |
| 4,000 Python viewports at 40 × 100 | 1052.107 ms | 1047.246 ms | Elapsed including JSON |

A binding index skipped impossible first bytes and single keys avoided a
temporary copy. Tests covered default, mode, Unicode and dynamic bindings.
Fragmented output used 16 KiB batches and large blocks streamed directly.
An unedited 2 MiB file written 100 times took 6.547 versus 6.459 ms.
Quantizing each of 24 colors once preserved face and escape checksums.
Unconvincing JSON capacity and tree construction changes were dropped.

Clearing the lone-ESC timer on recognized CSI, SS3 and Meta UTF-8 prefixes
avoided busy `poll(timeout=0)`. Over about 0.5 seconds waiting, CPU fell from
0.50–0.51 seconds to below the 10 ms resolution in all three cases. These
workloads exclude general SSH and disk sync costs. Palette work mainly
affects startup and theme changes. See [samples](performance-0.2.8.json),
[waiting CPU](terminal-input-0.2.8.json) and the `bench/` harnesses
`bench_keys.c`, `bench_write.c`, `bench_palette.c`, `bench_terminal_input.py`
and `bench_viewport.c`.

## Verification and update

Release/LTO passed 21 groups in 22.37 seconds and ASan/UBSan in 26.64.
Each passed 353 of 356 Python cases. Three AF_UNIX listener tests skipped.
Socketpair and framing ran. Coverage included 46 PTY and 32 render tests,
60,000 random text edits, 660,000 properties, 6,000 large edits, 101,592
lexical comparisons over eight dialects and nine states, and Python 3.10
grammar checks. All 12 relocation checks passed outside the tree without
Python or loader overrides, including installed modules, version, help,
BOM/tab/CRLF save, undo/redo, reopen and rebinding. The embedded runtime
remained installed. See [verification](verification-0.2.8.json),
[installation](install-smoke-0.2.8.json) and `test-logs/0.2.8-*`.

Physical Japanese IME, Windows PuTTY and LeakSanitizer were untested. Linux
PTYs used compatible byte sequences. Extended input support covered a subset.
The eight-pane and 200 × 500 rendering limits remained.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
ctest --test-dir build --output-on-failure
cmake --install build --prefix "$HOME/.local"
~/.local/bin/cpymacs --version
```

For this historical release the last command printed `cpymacs 0.2.8`.
