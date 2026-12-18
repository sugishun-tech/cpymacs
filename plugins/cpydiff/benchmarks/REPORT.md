# cpydiff 0.1.0 verification and benchmarks

These historical results date from 2026-12-15 and cover [cpymacs 0.2.9 on main](https://github.com/sugishun-tech/cpymacs/tree/31f2c7c281f643db32655a3b03d48a6545441962). The GitHub reference was checked at checkout and during verification. The Release build and temporary installation were outside the source tree. Tracked editor files remained unchanged.

The test machine ran Debian 13 x86-64 on an Intel Xeon Platinum 8573C with GCC 14.2, CMake 3.31.6, Python 3.12.16, json-c 0.18 and OpenSSL 3.5.10. The original commands below assume installed build dependencies, a separate cpydiff 0.1.0 source directory as the working directory and a fresh upstream checkout.

```sh
git clone https://github.com/sugishun-tech/cpymacs.git upstream
git -C upstream checkout 31f2c7c281f643db32655a3b03d48a6545441962
cmake -S upstream -B build -DCMAKE_BUILD_TYPE=Release -DPython3_EXECUTABLE="$(command -v python3)"
cmake --build build -j4
ctest --test-dir build -j3 --output-on-failure
cmake --install build --prefix "$PWD/install"
export CPYMACS="$PWD/install/bin/cpymacs"
python3 -m unittest discover -s tests -v
python3 benchmarks/measure.py
```

## Implementation and verification

The review covered the public API in `python/cpymacs.py`, the C bridge in `src/python.c`, native editing, key dispatch, rendering, saving and window management. It also covered bundled plugins, configuration examples, the API, plugin and safety guides, and the Python and terminal tests. All commands and options used were checked against the dispatch code and the running editor.

| Scope | Passed | Coverage |
| --- | ---: | --- |
| Editor CTest | 30/30 | Baseline before installing the plugin, with [log](../tests/upstream-ctest.txt) |
| Diff algorithms | 11/11 | Line endings, Unicode, folding, directories, limits, conflicts and randomized inputs |
| Batch editor | 27/27 | Five entry commands, saves, safety refusals, external changes, state restoration, 100,000 lines and invalid input |
| Linux PTY | 2/2 | ESC x, UTF-8, paste, SIGWINCH, navigation, copying in both directions, undo, redo, saving, ordinary typing and exit |

The [plugin test log](../tests/results.txt) records both batch and PTY runs with the package and sample configuration under a temporary HOME. The PTY used xterm-256color. Testing did not cover Windows PuTTY, a live SSH connection or every combination of user plugins.

- For 2,000 random pairs, applying differences in each direction reproduced the other sequence. For 1,500 pairs, dynamic programming confirmed the match length from Myers. For 400 pairs, three-way merges covered identical branches and cases where either branch equaled the ancestor.
- The first integration test exposed unilateral edits incorrectly included in overlapping conflicts. The implementation now reevaluates equal-length substitutions line by line, preserving one-sided changes. It treats overlaps involving insertions and deletions conservatively. The help test also needed a correction to its pane selection.
- Before editing, the plugin checks source buffer IDs, paths, revisions and target byte spans. Manually edited views survive cleanup with the special mode removed. Tests covered reusing names after closing buffers, read-only targets, save refusal, extra edits from hooks and buffer limits.
- Only `api.save_file()` writes files. A save includes earlier unsaved edits. Native safety recovery stays active. The editor controls changes from external hooks and undo groups within compound macros.

## Cost of loading and using the plugin

Values are medians in milliseconds. All runs used `--batch --fast` on the same Linux host with two warmups and 25 timed trials per condition, reversing the order on alternate rounds. Startup spans process creation through the hello response. Typing and motion each used a single JSON request with screen snapshots disabled. These times exclude terminal rendering and network delays.

| Condition | Startup | Type 4,000 characters | Move left or right 2,000 times |
| --- | ---: | ---: | ---: |
| Without plugin | 34.083 | 1.868 | 2.205 |
| Plugin loaded | 34.946 | 1.910 | 2.142 |
| After one comparison closed with q | — | 2.513 | 2.531 |

After closing a comparison, typing cost about 0.65 ms more per 4,000 characters than without the plugin. Mode-specific bindings register on first use. The editor had no unbind API, so key lookup could still cost more outside cpydiff. Ordinary typing had no Python callbacks. Startup varied with machine load and the observed difference was small. The final row omits startup because it preceded the comparison.

| Input | Open | Open p95 | Recompute | Median peak RSS increase |
| --- | ---: | ---: | ---: | ---: |
| Two lines | 5.12 | 5.39 | 0.49 | 588 KiB |
| 100,000 Japanese lines, two changes | 104.40 | 195.46 | 9.19 | 41,300 KiB |
| 100,000 identical Japanese lines | 90.65 | 95.96 | 9.14 | 30,108 KiB |
| 100,000 repeated lines, halves exchanged | 66.04 | 75.41 | 16.72 | 13,264 KiB |

Each case used one warmup and seven measured runs. Opening spanned submission of two paths to an already running editor through receipt of the first snapshot, including file reads and excluding human input. In the two-change case A contained 2,200,000 bytes. Moving to the next change took 0.71 ms, moving back took 0.70 ms and copying with recomputation took 47.53 ms. The peak RSS increase subtracts pre-comparison VmRSS from VmHWM near process exit and includes editor and input memory. With seven observations p95 equals the maximum. Exchanging repeated halves yielded a large unresolved region where copying was refused.

## Algorithm selection

Each case used arrays of 1,500 lines, one warmup and five timed runs. Median times are in milliseconds. Applying every candidate's ranges to A in reverse order reproduced B. The candidates used the Python standard library or the supplied comparison code. The Histogram prototype favored low-frequency runs, Patience used a single pass of unique-line anchors, and Myers had a search budget. These variants differ from Git's implementations. Some methods stop early and return coarse ranges.

| Algorithm | Three unique-line edits | Three repeated-line edits | Full rewrite | Rotate by 120 lines |
| --- | ---: | ---: | ---: | ---: |
| SequenceMatcher, autojunk=False | 0.773 | 243.230 | 0.348 | 0.600 |
| Myers | 0.178 | 0.182 | 1.418 | 1.340 |
| Patience | 0.714 | 0.151 | 0.298 | 0.719 |
| Histogram prototype | 1.003 | 0.545 | 0.393 | 1.675 |
| cpydiff | 0.075 | 0.074 | 1.773 | 0.665 |

For three edits among repeated lines, summing the longer side of each block gave 1,284, 6, 1,291, 1,291 and 3 lines respectively. When lengths match and substitutions are sparse, cpydiff favors positional alignment. The checks and search cost additional time on full rewrites. There is no guarantee of minimum edit distance.

The algorithm strips common prefixes and suffixes. It handles equal-length spans with up to 256 mismatched lines directly when no mismatches can match across sides. For small spans, SequenceMatcher has an input product cap of 8,192 per region and a total budget of 400,000. Patience anchors divide large regions. The remaining Myers search allows an edit distance of 96 and 600,000 total steps. Ambiguous regions containing shared lines require manual review. Character comparison operates within the displayed range. If the product exceeds 4,096, it highlights the middle after removing the shared prefix and suffix. The display limit is 200 rows and the character diff cache holds 512 pairs. These limits bound inputs and computation without guaranteeing wall time or a hard memory ceiling.

See the [benchmark code](measure.py) and [recorded results](results.json).
