# Revised cpymacs 0.2.9 review

This revision kept the same version, made fast mode the default and
offered additional checks at startup. Both modes retained the
[initial Unicode, C1, Python reentry and query-replace fixes](review-0.2.9-initial.md).

## Mode selection

```sh
cpymacs file.py
cpymacs --fast file.py
cpymacs --safety file.py
CPYMACS_MODE=safety cpymacs file.py
```

`CPYMACS_MODE` selected fast or safety, defaulting to fast when empty.
A flag took precedence. Combining both flags failed. Arguments after
`--` were filenames. The modeline showed `[FAST]` or `[SAFETY]`.
Snapshots and `hello` even with `no_snapshot:true` reported `execution_mode`.
A client inherited server policy and could not override it on `--connect`.

Both modes preserved UTF-8, rejected NUL, checked external metadata, paths,
hard links, temporary size and permissions, retained ownership and xattrs,
synced files and directories, used exclusive creation and atomic replacement
and kept dirty state on failure. Fast mode bypassed automatic scans, hashing,
readback, backup and recovery entirely, including recovery environment lookup
and allocation. Even `CPYMACS_RECOVERY=1` could not enable it. Clean saves
ran hooks and checked stat and parent identity. Explicit force overwrite of
an external change still wrote the file.

Manual `safety-check` and `safety-next` worked in both modes. Fast mode
lacked a baseline, marked all findings unreviewed and rejected approval and
manual checkpoints. Safety added review for suspicious lines and newly mixed
endings, hash checks, readback, three backup generations and optional
recovery. Approval expired on editing, including save hooks. Force save
retained the text guard.

## Performance and fixes

After UTF-8 validation an independent strict JSON grammar check replaced
ASCII conversion and disposable json-c validation objects. A single decode
kept raw UTF-8 and converted valid surrogate pairs during validation.
Without pairs the scanner allocated no conversion buffer. Ordinary strings
used eight-byte runs. NUL, malformed surrogates, invalid UTF-8, signed
64-bit overflow, comments, trailing commas and excess data still failed.

Safety mode reused the temporary-file digest while retaining post-replacement
byte comparison. `safety-next` binary-searched flagged lines and scanned
after point, caching results by revision.

- The request `{"op":"hello","id":1e999}` previously emitted invalid
  `Infinity` as an ID. Recursive checks rejected non-finite values before
  edits or replies, including nested values. Tests covered nonstandard
  NaN/Infinity syntax, maximum double, overflow, `0e999` and underflow.
- Recovery accepted a trailing slash in `CPYMACS_RECOVERY_DIR` while
  rejecting symlinks and `..`.
- Both modes caught short temporary contents after falsely successful
  `fwrite` and unapplied permissions before replacement.

## Measurement

Seven runs per copied SHA-256-pinned binary, rotating and reversing order,
same Release/LTO environment. Medians follow.

| Workload | Initial 0.2.9 | Revised fast | Revised safety |
|---|---:|---:|---:|
| 100,000 native ASCII keys, CPU | 14.451 ms | 13.422 ms | 14.186 ms |
| 128 requests of 128 ASCII keys, IPC included | 7.231 ms | 7.910 ms | 7.186 ms |
| Open 16 MiB | 33.861 ms | 13.097 ms | 35.984 ms |
| 64 KiB Unicode paste, raw JSON | 1.302 ms | 0.662 ms | 0.675 ms |
| 64 KiB Unicode paste, escaped JSON | 1.695 ms | 1.081 ms | 1.091 ms |
| Save changed 1 MiB | 5.232 ms | 0.356 ms | 4.243 ms |
| Save clean 1 MiB | 0.737 ms | 0.027 ms | 0.740 ms |
| Save changed 16 MiB | 85.859 ms | 6.309 ms | 72.661 ms |
| Save clean 16 MiB | 11.915 ms | 0.034 ms | 11.873 ms |

Fast open and save avoided extra scans and copies. Both improved Unicode
paste. Safety improved changed saves while retaining comparison, though
its open median rose. Native keys exclude terminal, IPC and hooks. Fast
IPC batches took about 9% longer with overlapping ranges.

Recovery was disabled for the table. Enabling it in safety mode increased
first edit from 0.079 to 1.849 ms on 1 MiB and 0.092 to 22.153 ms on 16 MiB.
The next 16 MiB edit took 0.055 versus 0.092 ms. File and directory fsync
remained enabled throughout. The warm temporary filesystem does not predict
SSD, NFS or SSH behavior. See [samples](performance-0.2.9.json) and
`bench/compare_modes_release.py`.

## Verification

| Build and mode | CTest | Python | Elapsed |
|---|---:|---:|---:|
| Release fast | 27/27 | 461 passed, 5 skipped | 24.78 s |
| Release safety | 27/27 | 461 passed, 5 skipped | 24.42 s |
| ASan/UBSan fast | 27/27 | 461 passed, 5 skipped | 26.86 s |
| ASan/UBSan safety | 27/27 | 461 passed, 5 skipped | 26.59 s |

- All 1,112,063 non-NUL Unicode scalar values matched in raw and escaped
  JSON. Python's independent parser checked 12,098 frames including 1,200
  random values, two representations, eight mutations each and fixed
  numeric and syntax boundaries. All 32 C0 bytes in 16 positions covered
  512 cases across eight-byte scan boundaries.
- Eleven startup tests checked CLI precedence, invalid values, conflicts,
  `--`, server policy and frontend handoff. Safety and recovery each had
  21 tests. Storage passed 26 of 28.
- Injected EIO on old and temporary file reads let fast saves complete and
  blocked safety verification. Tests covered atomicity, size, attributes,
  sync, conflicts, preservation and force save. Earlier coverage included
  50 terminal cases, the 2,500-edit model and 60,000 native random edits.
- All 32 relocation checks passed, including installed Python modules, both
  modes, checker and recovery tools. Thirteen HTML pages and 272 local links
  or fragments passed.

Each configuration skipped two ACL tests due to ENOTSUP and three AF_UNIX
bind cases. General xattrs, socketpair and framing ran. LeakSanitizer was
disabled. The workflow definition included both modes without a hosted run
or push. See [verification](verification-0.2.9.json) and
[installation](install-smoke-0.2.9.json).

## Limits

`libssl-dev` remained required. Fast mode could miss metadata-preserving
changes and same-length corruption. The historical report described the
30-second checkpoint interval in terms of request boundaries. The backend
also polls while idle. See [current safety and recovery](safety.md).
Power loss or SIGKILL can lose edits since a checkpoint. Local copies do
not replace long-term backups. The final rename race, physical hardware
failures, PuTTY/Windows/SSH variations, trusted Python and Unicode confusables
remain limits. The standalone `tools/check_text_safety.py --staged --syntax`
check works independently of the editor mode.
