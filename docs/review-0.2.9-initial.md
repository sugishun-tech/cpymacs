# Initial cpymacs 0.2.9 review

This record compares the supplied 0.2.8 with the first 0.2.9, before
[the fast/safety split](review-0.2.9.md). Additional checking and copies
increased open and save costs.

## Reproductions

- json-c 0.18 decoded U+1DAB5 as U+FFFD from the valid JSON pair
  `\ud836\udeb5` while preserving raw UTF-8. Earlier strict parsing
  converted non-ASCII to escapes and exposed valid input to this problem.
  Validation and lossless Unicode decoding were separated. ASCII kept a
  single parse. Invalid surrogates, NUL and integer overflow were rejected.
  `tests/test_backend.c` compared all bytes for 1,112,063 non-NUL Unicode
  scalars in raw and escaped JSON, including unassigned values and
  noncharacters. The save policy was separate.
- Raw C1 CSI and OSC introducers could be discarded as invalid UTF-8,
  leaving payload bytes as text. The decoder consumed controls as units,
  distinguished continuation bytes and preserved a pending C-x across
  unsupported CSI. Tests used fragmented PTY input, paste and similar UTF-8.
- A buffer switch inside `__index__` or `__bool__` could apply settings
  to the wrong buffer. API attribute lookup and hooks that replaced the API
  invalidated borrowed references. Two baseline tests reproduced SIGSEGV
  and a third reproduced misapplied settings. Strong references and buffer
  validation covered reentry.
- Query replace overwrote point after a hook shortened the text to the
  three-byte character U+65E5. Point remained 10 and further input failed.
  Finalizing history before notification and stopping on hook changes kept
  the new point. Tests examined raw Python API offsets as well as snapshots.

## Safeguards and operations

The Unicode 17 table identified new, altered or additional copies of
flagged lines by content and count. Editing visible text on such a line
could trigger review. Existing characters, endings, BOM and EOF state
were preserved. Newly mixed line endings prompted review. After a blocked
`C-x C-s`, use `M-x safety-check`, `M-x safety-next` and, if intentional,
`M-x safety-approve` before saving. Any edit including a pre-save hook
invalidated approval. Force save retained this check.

Existing file identity, size, mtime and ctime checks gained SHA-256.
Both the temporary and installed files were compared to the buffer.
Private `.cpymacs-backups/` retained three distinct prior generations
without filling them on retries. Sync errors prevented success, leaving
dirty state and uncertainty after replacement. Saves protected mode, owner,
group, xattrs, ACLs, hard links, changed symlinks and parent identity.
Cooperating writers used directory locks and exclusive new-file creation.

Checkpoints were attempted on first dirty state, at due request boundaries
after 30 seconds, on EOF and handled shutdown. `M-x recovery-checkpoint`
requested a manual write. The location was `$XDG_STATE_HOME/cpymacs/recovery`
or `$HOME/.local/state/cpymacs/recovery`. `CPYMACS_RECOVERY_DIR` required a
private absolute real directory. `CPYMACS_RECOVERY=0` disabled these copies.

```sh
python3 tools/recover.py --list
python3 tools/recover.py --extract /absolute/path/session-example.cpr --output recovered-copy.py
python3 tools/check_text_safety.py --staged
python3 tools/check_text_safety.py --staged --syntax
```

The recovery tool verified SHA-256 and extracted to a new path. Compare
the contents before restoration. The independent Python checker read staged
blobs or named files and optionally compiled syntax without executing it.
The sample hook and GitHub Actions definition were supplied without
automatic hook installation, pushes or hosted runs.

## Measurements

Seven alternating runs per fixed binary on one Release/LTO host, excluding
startup and with recovery measured separately. See [all samples](performance-0.2.9-initial.json).

| Workload | 0.2.8 | Initial 0.2.9 |
|---|---:|---:|
| 100,000 native ASCII keys, CPU | 13.60 ms | 13.72 ms |
| 100,000 native Japanese keys, CPU | 13.29 ms | 12.74 ms |
| Open 16 MiB | 12.53 ms | 33.97 ms |
| 64 KiB Unicode paste, raw JSON | 1.136 ms | 1.335 ms |
| 64 KiB Unicode paste, escaped JSON | 1.191 ms | 1.899 ms |
| Save changed 1 MiB | 0.290 ms | 4.964 ms |
| Save unchanged 1 MiB | 0.263 ms | 0.713 ms |
| Save changed 16 MiB | 5.901 ms | 81.735 ms |
| Save unchanged 16 MiB | 6.076 ms | 11.504 ms |

The small key differences exclude hooks, drawing and SSH. First edit with
recovery rose from 0.076 to 1.883 ms on 1 MiB and 0.089 to 21.188 ms on
16 MiB. The next 16 MiB edit took 0.057 versus 0.087 ms. Clean history
skipped replacement and backup rotation but still checked the disk hash.
Matching bytes in dirty history could cause a rewrite. Figures describe a
warm temporary filesystem.

## Verification and limits

Release passed 25 groups in 24.92 seconds and ASan/UBSan in 26.49 seconds.
Each passed 434 of 439 Python tests. All 11 relocation checks passed.
See [verification](verification-0.2.9-initial.json) and
[installation](install-smoke-0.2.9-initial.json).

Coverage included all scalar round trips, 50 PTY cases, BOM and mixed
endings, EOF variants, 18 text safety, 19 CLI, 19 storage safety and 18
recovery tests. Fault injection covered damaged backups, readback mismatch,
file and directory sync, attribute loss, deceptive stat, parent replacement
and lock contention. A separate 2,500-edit model covered UTF-8, mixed EOL,
replace, set_text, undo/redo and invalid offsets. Native checks included
60,000 random edits, 660,000 properties, 6,000 large edits and 50,000
sequential inserts. Three pinned Unicode inputs reproduced the C and JSON
tables.

Linux xattrs, socketpair and framing ran. ACL and some AF_UNIX server
checks skipped. LeakSanitizer, physical PuTTY and every SSH path remained
unverified. A kill or power loss can lose edits after the last checkpoint.
Local generations are finite. Other writers can race the last check and
rename. Trusted Python can write files, history has no aggregate memory
cap and text checks cannot validate semantics or every confusable.
See [current behavior](safety.md) for idle polling and mode selection.
