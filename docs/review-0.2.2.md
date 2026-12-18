# cpymacs 0.2.2 review

On 2026-11-29 the supplied 0.2.1 was revised. The README went from 320
lines to 41, retaining Debian and Ubuntu setup, launch, keys, mouse and
configuration. The historical GUI tests below apply to that release.

## Measurements

GCC 14.2, same host, alternating binaries. Medians cover five native runs
and three protocol runs. Text used `-O3 -DNDEBUG -std=c11`, backend and
renderer used `-O3 -DNDEBUG -flto`, without CPU-specific flags.
[All samples and environment](performance-0.2.2.json).

| Workload | 0.2.1 | 0.2.2 | Time ratio |
|---|---:|---:|---:|
| Initialize 64 MiB | 96.2981 ms | 56.2207 ms | 1.71× |
| Validate 64 MiB UTF-8 | 38.9188 ms | 5.1351 ms | 7.58× |
| Random insert/delete pair | 2.7737 µs | 2.1267 µs | 1.30× |
| Round trip between position and line | 1.2730 µs | 1.1498 µs | 1.11× |
| Sequential character | 0.3175 µs | 0.0839 µs | 3.79× |
| 4,095 concentrated inserts | 22.2612 ms | 0.8652 ms | 25.73× |
| 48,200 fragmented reads | 19.4316 ms | 1.0533 ms | 18.45× |
| 40 missing-byte searches on 4 MiB | 54.0865 ms | 5.8655 ms | 9.22× |
| 30 ASCII width scans on 4 MiB | 560.6955 ms | 41.3033 ms | 13.58× |
| 20 one-byte changes via `set_text` on 4 MiB | 110.5264 ms | 10.8684 ms | 10.17× |
| 3,000 frames at 50 × 160 | 456.7321 ms | 91.9289 ms | 4.97× |

Typing inserted 100,000 characters in the middle of 64 MiB. The fragmentation
stress case concentrated edits in 4 KiB of an original 1 MiB buffer.
`draw_state` output went to `/dev/null` without terminal display, input or
backend communication. A separate comparison matched all 1,488,363 bytes.

Each protocol run used 300 keys, including Python driver, JSON, local pipes,
editing and 40 × 120 snapshots, excluding terminal and X11 drawing.

| File | Median key response | Ratio | p95 key response | Open excluding startup |
|---|---:|---:|---:|---:|
| 1 MiB | 0.1781 → 0.1692 ms | 1.05× | 0.5007 → 0.2789 ms | 3.66 → 2.40 ms |
| 64 MiB | 0.1905 → 0.1612 ms | 1.18× | 0.3322 → 0.1971 ms | 192.65 → 120.29 ms |

Small differences on 1 MiB can vary by host. The existing size limit disabled
syntax coloring on 64 MiB.

## Implementation

- Independent split priorities and tree-order repair prevented near-linear
  fragmented lookups. Deletion coalesced original spans. Sequential input
  appended directly into existing add storage.
- Counting and UTF-8 validation used bounded runs, including eight-byte
  ASCII checks, with dense newline and multibyte coverage. Rendering grouped
  ASCII between syntax, selection and cursor boundaries.
- Matching revision caches avoided full line copies. Edits checked content
  and incoming lexical state. Mode changes invalidated cached colors.
  Single-byte search used `memchr`. `set_text` compared common prefixes and
  suffixes in 32 KiB chunks without copying the entire old document.

## Reproduced defects and fixes

- Inactive cursors followed edits and undo/redo without splitting UTF-8 or
  blocking rendering. Window deletion restored the destination pane's point.
  Case conversion with negative counts stayed in bounds and zero counts left
  redo history alone. Transpose preserved CRLF and point through undo/redo.
  Redo of `open-line` restored point. Repeated backward searches found adjacent
  matches.
- API macro termination kept its last two keys. Edits and buffer changes
  invalidated stale yank-pop ranges. Python point changes reset the goal column.
- The GUI stopped dropping 100–255 byte IME commits. Tests covered 99, 100,
  101, 254, 255, 256 and 600 bytes, Japanese and undo. NumLock-off keypad
  navigation, Delete and Insert were recognized.
- Completion, minibuffer defaults, status, modeline, buffer lists, font and
  theme names respected UTF-8 boundaries. Oversized key sequences and
  minibuffer input returned errors instead of truncating or claiming success.
- Nonblocking opens rejected FIFOs before reading. Fixed-size temporary names
  allowed `NAME_MAX` destinations. Raw NUL in JSON Lines and invalid key arrays
  were rejected before editing.
- Hooks could edit text but could no longer invalidate active references by
  killing or switching buffers, restructuring windows or recursively saving.
  Python commands survived keymap growth, `describe-bindings` handled many
  long bindings, nested commands restored `argument` and `argument_count`,
  and failed truth conversion preserved the option and original exception.
  Formatter point mapping counted LF, CRLF and CR only.

## Verification

Release and ASan/UBSan each passed ten CTest groups. Each ran 150 successful
Python cases with four skips. Native coverage included 60,000 random edits,
660,000 property checks, 6,000 larger mixed-ending UTF-8 edits, 50,000
sequential insertions, fragmentation, cross-piece CRLF and saved bytes.
An independent character model compared 100 documents, colors and selections.
Tests exercised 80 syntax-colored horizontal scrolls, 155-line cache
collisions, undo and mode changes. The GUI input/clipboard harness used the
real backend with an Xlib substitute. PTY input, a GUI-free build and a
relocated installation with installed Python modules also passed.

AF_UNIX restrictions skipped two X11 and two server tests. Actual X rendering,
OS IME integration and Windows PuTTY remained untested. Tracing restrictions
disabled LeakSanitizer. See [verification](verification-0.2.2.json) and
`test-logs/0.2.2-*-ctest.txt`.

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build -j
ctest --test-dir build --output-on-failure

cmake -S . -B build-asan -G Ninja -DCMAKE_BUILD_TYPE=Debug \
    -DCPYMACS_SANITIZERS=ON -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build build-asan -j
ASAN_OPTIONS=detect_leaks=0 UBSAN_OPTIONS=halt_on_error=1 \
    ctest --test-dir build-asan --output-on-failure

./build/bench_text 64 20000
./build/bench_backend
./build/bench_tui >/dev/null
python3 bench/compare_protocol.py /path/to/old-build build
```

X11 tests required Xvfb, fonts and Unix sockets. Use identical benchmark sources
and build flags for both versions. The C harnesses describe comparison builds.
