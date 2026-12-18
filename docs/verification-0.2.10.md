# Verification for cpymacs 0.2.10

The reference is the fresh Git checkout of `sugishun-tech/cpymacs`, branch
`main`, commit `7527dd888809ff362da655015afe8b8931dc9bd3`. Both CMake and the
binary reported 0.2.9. The remote returned no tags, releases or issues at
inspection. There was no published Debian package for the upgrade test.
The fixes preserve the editor's public file formats, mode defaults and
Python API. The separately maintained plugin moves from 0.1.0 to 0.1.1.

## Failure reproductions

| Reproducer | 0.2.9 | 0.2.10 |
|---|---|---|
| Raw C1 CSI in F8 capture and an inner bracketed paste | Capture could swallow the paste or execute its controls | Both CSI encodings finish and cancel correctly. UTF-8 continuation bytes remain data. |
| Broken X10 mouse report containing NUL, or a truncated UTF-8 suffix followed by C1 paste end | Inserted a partial payload or lost the next key | Reject the whole payload, then process the following key |
| Move the backup directory before or after replacement, or move the parent during readback | Could report success with the expected path missing | Abort before commit, or report uncertain disk state and retain a dirty buffer after commit |
| Remove or truncate a checkpoint without typing again | Unchanged revision hid damage | Periodic and forced checks repair missing or changed copies. A moved directory causes an explicit error. |
| Leave a large batch response unread, then send SIGTERM | Process was still blocked after three seconds | Clean exit with latest safety checkpoint verified |
| Kill an idle private backend | Raw terminal persisted until another event | Restore terminal and report signal without waiting for a keystroke |
| Record a search ending with M-d, then replay | Deleted an extra word | One deletion per invocation |
| Reverse an unsuccessful search and shorten it | Used a stale search origin | Recover the earlier match in the new direction |
| Apply a resolved cpydiff merge already equal to unsaved B | Stayed in merge mode and refused a normal save | Return to comparison without creating a synthetic edit. Save B normally. |

Both editor and plugin warn on new unsaved changes from an `after_save`
hook. The separate fast policy still uses metadata conflict checks without
hashing, recovery or backup work. The safety policy pays for extra name and
metadata checks. A successful checkpoint is verified on creation. Later
unchanged-revision checks use metadata, not a periodic whole-file hash.
An uncooperative writer can still race the last check and replacement.
A crash or power failure can lose changes since the last durable checkpoint.

## Backend diagnosis on Ubuntu 22.04

An isolated amd64 Jammy userspace used GCC 11.2, glibc 2.35, system CPython
3.10.4, json-c 0.15 and OpenSSL 3.0.2. Both versions were compiled from their
own sources there with `-O3 -DNDEBUG -flto -std=c11`. All linked libraries
resolved. The deployed modules loaded from `/usr/share/cpymacs/python` and
Japanese text round-tripped through batch mode with empty stderr in both modes.

From a disposable directory, run each binary with `--fast -q --config probe.py`
in a PTY. An empty file started normally in both builds. With the following
file, 0.2.9 printed `backend disconnected` before drawing the scratch buffer.

```python
import os
os.write(1, b"plugin stdout\n")
```

The same configuration on 0.2.10 printed the plugin message on stderr and
exited normally via C-x C-c. A separate `os._exit(42)` probe produced a
diagnostic with status 42. Terminal attributes were restored in all six trials.
The stream collision is one confirmed cause. There is no original incident
trace to identify the cause on another machine. Trusted code can still block
the backend indefinitely. Check its stderr and use `-q` or `--no-python`
to isolate it. See [troubleshooting](usage.md#troubleshooting).

The Linux binary built on Debian 13 cannot be copied directly to that Ubuntu
base. The loader reported missing GLIBC_2.38 and libpython3.13.so.1.0. Build
on the target suite. The Jammy source build passed 9 frontend, 3 targeted
keyboard, 5 transport and 43 plugin cases. One listener test was unavailable.

## Local validation

- Debian 13.7 amd64, kernel 6.18.64, GCC 14.2, CMake 3.31.10, Ninja 1.13.2,
  system Python 3.13.5, json-c 0.18 and OpenSSL 3.5.10. The host lacked
  development headers. Headers extracted from matching Debian packages
  were supplied to CMake, with the system interpreter and shared libraries.
  Builds were out of tree. HOME and test data were disposable.
- Baseline Release passed all 30 CTest groups in both modes. Candidate
  Release and non-PIE Debug with ASan/UBSan each passed 31 groups in both
  modes. Each candidate run reported 514 Python cases, 510 passed, four
  skipped because this host denies AF_UNIX listeners. Those cases cover
  shared state/detach, theme ownership, shared paste cancellation and a
  truncated server reply. Native socketpair framing, partial EOF, idle
  termination, signals and PTY teardown ran. LeakSanitizer was disabled.
- Native reference editing used seed `0x71b3925`, 1,000,000 operations,
  532,245 edits, 71,073 undo operations, 7,588 redos and 1,954 file checks.
  Tests covered 100,000 fragmented streams (seed `0xd3153a11`), 60,000
  randomized text edits (`0x41cb64a3`), 101,592 lexical comparisons across
  eight dialects (`0x79ac942d`), randomized views (690218 and 81107), all
  1,112,063 non-NUL Unicode scalars and 46 recorded Emacs window stages.
  Long lines scroll horizontally. There is no soft wrapping.
- The eight additional PTY bursts combine both modes, both paste policies,
  bracketed and F8 input. They include BOM, Japanese, combining marks, tabs,
  trailing spaces, mixed newlines, UTF-8 lookalikes for raw CSI and both EOF
  variants. All 2,660,008-byte bracketed and 2,660,006-byte manual payloads
  matched expected saved bytes and undid in one operation. Tests also
  exercise typed Return, terminal selection and editor mouse handling.
- Fault injection covers ENOSPC, short writes, failed sync, directory moves,
  corruption, interrupted replacement and retry with undo/redo. POSIX ACL
  cases ran on a filesystem supporting ACLs. Checks cover three backup
  generations, links, permissions, external changes and multi-buffer cancel.
- During integration a startup SIGTERM produced a broken pipe while a
  snapshot was outstanding. The frontend now restores the terminal before
  draining that reply. A separate PTY test race read a partial CSI while
  inspecting a split. The test now waits for a complete row snapshot and
  passed 12 consecutive sanitizer trials.
- Unicode 17.0.0 regeneration verified upstream SHA-256 values and reproduced
  the header and JSON policy byte for byte. Local links and the staged
  text/syntax check passed. External documentation URLs were not crawled.
- The [Debian release procedure](distribution.md) was exercised with the
  official stable-slim amd64 image filesystem in isolated Linux namespaces.
  Signed Debian stable metadata identified Debian 13.8 trixie. The separate
  package build used GCC 14.2, binutils 2.44, CMake 3.31.6, Ninja 1.12.1,
  dpkg-dev 1.22.22, Python 3.13.5, libjson-c5 0.18 and libssl3t64 3.5.9.
  Both modes, 45 relocation checks, 43 installed-editor plugin tests, fresh
  APT installation, offline launch, upgrade from a locally packaged 0.2.9-1
  checkout, removal, purge and retained user drafts/configuration were checked.
  cpydiff is optional and its tests use a temporary XDG configuration.
- actionlint 1.7.12, ShellCheck 0.10.0, positive and negative tag checks and
  simulated GitHub CLI responses covered publishing guards. No live GitHub
  Actions, Docker Buildx execution, tag creation or publication was performed.
  Physical Windows PuTTY, a real SSH link, physical IME and power loss were
  not tested.

## Matched Release measurements

Both revisions used GCC Release/LTO on the same AMD EPYC 9V74 host. See the
[paired runs, timings, counts and hashes](performance-0.2.10.json) and
[syntax samples](dense-syntax-0.2.10.json). Files were on the workspace
filesystem. Kernel page caches were not flushed. The first launch of each
binary in a series is shown separately. It is a fresh process, not a cold
disk measurement. Neither run models terminal painting, SSH or network time.

### Terminal latency

The last series ran on logical CPUs 2 and 3 with no concurrent test suite.
The PTY was 100 columns by 24 rows, with Python, fast mode, no user config,
a hardware cursor and 256 colors. Time ends at the final cursor-show marker.
After the first pair, the harness alternated order over 24 pairs. Each
process typed 64 x characters and sent 128 C-n keys, waiting for a redraw
after each. Key and movement percentiles use pooled nearest ranks. Other
rows use the median of 24 observations.

| Measurement | 0.2.9 | 0.2.10 |
|---|---:|---:|
| First launch, ms (one pair) | 43.59 | 31.88 |
| Warm launch, ms | 29.65 | 30.70 |
| Typing, 1,536 events, p50 / p95 / p99, µs | 214.36 / 315.87 / 684.52 | 211.91 / 467.75 / 1,071.75 |
| Vertical movement, 3,072 events, p50 / p95 / p99, µs | 242.50 / 324.92 / 508.86 | 239.93 / 351.75 / 1,052.28 |
| Literal paste, 2,640,006 bytes through redraw, ms | 56.52 | 57.35 |
| C-x C-s through confirmation, ms | 4.32 | 4.26 |

The paste timer starts after the receiving indicator. Terminal output
remained at 3,256 bytes on startup, 18,300 while typing, 329,469 on movement
and 3,210 on paste. Keystroke output, movement output and saved file hashes
matched in every pair. Incomplete CSI, SS3 and Meta-UTF-8 waits over 0.5 s
each registered no frontend CPU ticks in either build (10 ms resolution).

Tail latency regressed on this run. In 15 of 24 pairs the candidate also had
a higher per-process p95 for typing. Warm startup varied from 26.09 to
287.13 ms on the baseline and 26.64 to 64.76 ms on the candidate. One
candidate paste took 420.47 ms. Earlier trials also varied with scheduling.

| Series | 0.2.9 typing p50 / p95 / p99, µs | 0.2.10 typing p50 / p95 / p99, µs |
|---|---:|---:|
| CPUs 2 and 3, tests on other CPUs, 12 pairs | 200.84 / 333.53 / 593.66 | 214.60 / 417.76 / 909.93 |
| CPU 1 only, 16 pairs | 151.34 / 370.61 / 709.48 | 194.48 / 321.38 / 453.33 |

In the 12-pair series the median paste took 58.67 and 54.88 ms respectively.
Single-CPU paste took 59.05 and 62.91 ms. These trials give no consistent
end-to-end speedup for normal typing or paste. Keep the interruptible IPC
and disconnect handling for correctness. The measurements do not isolate
a cause for the slowest frames.

### Syntax and key dispatch

Six fresh process pairs per size compared a Python line of repeated
`1, ` followed by `None\n` in a 100 by 24 batch view. Snapshot timings
include IPC and exclude client JSON decoding. Each process made one initial
request and 20 alternating end/start requests. All snapshot hashes matched.

| Median | 0.2.9 | 0.2.10 |
|---|---:|---:|
| 80,000 repetitions (240,005 bytes), first view, ms | 40.192 | 0.476 |
| Same line, 120 subsequent requests per build, ms | 25.311 | 1.060 |
| Same case, backend peak RSS (VmHWM), KiB | 42,576 | 13,010 |
| Short control, 100 repetitions, subsequent requests, µs | 94.36 | 110.69 |
| Short control, peak RSS, KiB | 11,954 | 11,954 |

Limiting offscreen span allocation helped the dense case. The short control
was slower. A separate 18-round rotating native experiment on CPU 1
measured 100,000 keys per invocation of `bench_keys`. Hashing every key into
a shared table increased median ASCII CPU time from 9.337 to 9.667 ms.
That trial is recorded as `preopt`. Reserving literal ASCII buckets,
validating once and copying only prefixed sequences gave 8.372 ms. Unicode
CPU times were 10.966, 11.096 and 9.844 ms respectively.

With cpydiff 0.1.1 on both editors, the plugin benchmark's `editor()`
function used two warmups and 25 trials. After quitting a comparison, the
median for 4,000 batched characters went from 2.191 to 2.132 ms and the
2,000 C-b/C-f batch from 2.119 to 0.842 ms. These batches omit redraw.

### Search and storage

The search harness used 40 rows by 120 columns and the same visible text.
Medians over five runs of 300 warm snapshots include IPC and client JSON
decoding. For 1 MiB the time rose from 0.208 to 0.234 ms and for 64 MiB
from 0.208 to 0.254 ms. Six alternating single-sample runs on CPU 1 reversed
the result (0.215 to 0.180 ms and 0.292 to 0.210 ms). The search change
corrects the failed-search anchor.

Eight rotations of the four build and mode combinations kept file and
directory sync enabled, with checkpoint overhead measured separately.
Each run measured three changed and three unchanged saves after warmup.
The table shows changed saves in milliseconds on CPUs 2 and 3.

| File | 0.2.9 fast | 0.2.10 fast | 0.2.9 safety | 0.2.10 safety |
|---|---:|---:|---:|---:|
| 1 MiB | 3.067 | 2.769 | 10.292 | 10.669 |
| 16 MiB | 11.824 | 11.574 | 93.805 | 91.726 |

## Reproduction

Use the build dependencies in the [README](../README.md). Start in the
candidate source directory with the unmodified reference in a sibling
directory named `baseline`. Use fresh output directories and a temporary
home. The sanitizer flags below match the host test build.

```sh
export HOME="$(mktemp -d)" TMPDIR="$(mktemp -d)" LC_ALL=C.UTF-8
export PYTHONDONTWRITEBYTECODE=1
cmake -S ../baseline -B ../base-build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DCMAKE_INSTALL_PREFIX=/usr
cmake -S . -B ../release -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DCMAKE_INSTALL_PREFIX=/usr
cmake -S . -B ../sanitized -G Ninja -DCMAKE_BUILD_TYPE=Debug \
  -DPython3_EXECUTABLE=/usr/bin/python3 -DCMAKE_INSTALL_PREFIX=/usr \
  -DCPYMACS_SANITIZERS=ON -DCMAKE_C_FLAGS=-fno-pie -DCMAKE_EXE_LINKER_FLAGS=-no-pie
export ASAN_OPTIONS=detect_leaks=0:abort_on_error=1
export UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1
for build in ../base-build ../release ../sanitized
do
  cmake --build "$build" -j 2
  CPYMACS_MODE=fast ctest --test-dir "$build" -j 2 --output-on-failure
  CPYMACS_MODE=safety ctest --test-dir "$build" -j 2 --output-on-failure
done
python3 tests/check_paste_bursts.py ../release/cpymacs
python3 tests/check_installation.py --build ../release --stage ../stage \
  --relocated ../moved --report ../install.json
export CPYMACS="$(realpath ../moved/bin/cpymacs)"
(cd plugins/cpydiff && python3 -m unittest discover -s tests -v)
unset CPYMACS

export CPYMACS_RECOVERY=0 CPYMACS_MODE=fast
old=../base-build/cpymacs
new=../release/cpymacs
taskset -c 2,3 python3 bench/bench_terminal_input.py --baseline "$old" --candidate "$new" --seconds .5
taskset -c 2,3 python3 bench/bench_dense_syntax.py "$old" "$new" --rounds 6
taskset -c 2,3 python3 bench/bench_redraw.py "$old" "$new" --runs 12
taskset -c 1 python3 bench/bench_redraw.py "$old" "$new" --runs 16
taskset -c 2,3 python3 bench/bench_redraw.py "$old" "$new" --runs 24
taskset -c 2,3 python3 bench/measure_search_ui.py ../base-build --samples 5
taskset -c 2,3 python3 bench/measure_search_ui.py ../release --samples 5
taskset -c 2,3 python3 bench/compare_modes_release.py ../base-build ../release \
  --runs 8 --output ../modes.json
```

Adapt the CPU list to the available machine. For the single-CPU storage
repeat, use `taskset -c 1` and a separate output path. The measurement
harness in the candidate tree runs against both builds.
