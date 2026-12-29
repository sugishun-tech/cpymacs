# Save checks and recovery

## Choose a mode

```sh
cpymacs file.py
cpymacs --fast file.py
cpymacs --safety file.py
CPYMACS_MODE=safety cpymacs file.py
```

An unset or empty `CPYMACS_MODE` selects fast mode. The variable accepts
`fast` or `safety`. A command-line flag takes precedence. Supplying both flags
fails. The modeline shows `[FAST]` or `[SAFETY]`. The backend keeps that mode
throughout its session. A `--connect` client inherits it and rejects mode flags.

| Operation | Fast | Safety |
|---|---|---|
| UTF-8 and NUL validation, lossless JSON, terminal input checks | Yes | Yes |
| Metadata conflict checks, exclusive creation, temporary file and replacement | Yes | Yes |
| Length, owner, group, mode, xattrs and file/directory sync | Yes | Yes |
| Manual `safety-check` and `safety-next` | Yes | Yes |
| Automatic suspicious-text and mixed-EOL review | No | Yes |
| SHA-256 disk check and full saved-byte readback | No | Yes |
| Private previous versions | None created | Up to three |
| Automatic and manual recovery | No | Yes, unless disabled |

Fast mode can miss a content change with indistinguishable metadata or a
same-length write corruption. Existing safety-mode backups and recovery copies
remain on disk.

These backup and recovery settings cover editor buffers. [Dired](dired.md)
changes the filesystem directly. Even in safety mode, deleting a file from
Dired creates no backup and buffer undo cannot restore it.

## Review before saving

1. Run `M-x safety-check` to inspect the current revision.
2. Use `M-x safety-next` to visit each flagged character. Check its code point,
   category, line and byte offset.
3. Correct mistakes or undo. For intentional content only, run
   `M-x safety-approve` and save with `C-x C-s`.

Approval expires after another edit, even if followed by undo. Save hooks run
before the final scan and cannot approve findings. `force-save-buffer`
authorizes an external overwrite and leaves the text guard active.

The Unicode 17.0.0 policy flags control and format characters, non-ASCII
spaces and separators, default ignorables, noncharacters and U+FFFD. It
excludes tab, LF, CR and ASCII space. Possible findings include NBSP, ESC,
bidi controls, zero-width spaces, internal BOMs and variation selectors. Some
occur in ordinary writing and emoji. The check never deletes, substitutes or
normalizes text. A leading UTF-8 BOM is stored separately.

Safety mode records the SHA-256 digest and multiplicity of each flagged
logical line, excluding its terminator. Moving an identical line is allowed.
Editing its visible text, adding a flagged line or increasing its copy count
requires another review. A changed line can matter even with the same total
number of invisible characters. The guard cannot infer intent or detect all
confusables.

The backend's `safety_check` result lists up to 128 lines while counting
and enforcing across the entire buffer. Lines start at one. Byte offsets
start at zero after removing the file BOM. Fast mode has no disk baseline.
It reports all flagged content as unreviewed, with `baseline_known` and
`automatic_guard` false. Running a manual inspection leaves saving unguarded.
Approval is unavailable in fast mode.

## Line endings

Ordinary file I/O preserves LF, CRLF, CR, mixed endings and final-newline
presence. Introducing a new ending type into a mixture requires safety review.
An existing mixture with the same types can remain. Converting the entire file
to another single style falls outside this guard. See [paste and EOL policy](usage.md)
for `CPYMACS_PASTE_EOL=literal` and undoable `M-x set-line-ending` conversion.
The kill ring and raw insertion retain the supplied bytes.

## Save transaction

For a changed existing file in safety mode, cpymacs performs these steps.

1. Check the destination against the opened file.
2. Run save hooks and check the resulting text.
3. Read and verify the current disk contents using SHA-256.
4. Create a private backup, read it back and sync it.
5. Write a temporary file in the same directory and compare its bytes to
   the buffer.
6. Preserve attributes and sync the temporary file.
7. Recheck destination, parent and newest backup identity before replacement.
8. Sync the parent, compare the installed bytes and recheck destination,
   parent and newest backup identity.
9. Mark the buffer saved only on success. Further edits by a save hook
   remain unsaved, with a warning in either mode.

Fast mode skips the automatic text review, hash, backup and full readbacks.
Both paths check write length, sync and handle conflicts. When history still
identifies the saved version after hooks, saving can skip rewriting the inode
and rotating backups. Fast mode checks metadata and the parent, safety mode
also checks the fingerprint. A dirty history can still cause a rewrite even
if its bytes happen to match.

Both modes preserve ownership, group, permissions and Linux extended attributes
including POSIX ACLs, or stop if preservation fails. New files honor the umask
and inherited default ACLs. Exclusive installation protects against a file
created during the save. Multiple hard links block replacement. Use `C-x C-w`
to write a separate copy. An existing symlink is resolved on open. Replacing
the resolved leaf with another symlink blocks saving.

Failure before replacement leaves the editor's destination unreplaced.
Another writer or trusted hook could still have changed it. A failure during
directory sync or verification **after** replacement can leave new bytes on
disk and the buffer dirty. Inspect both copies before trying again.

A nonblocking directory lock coordinates cpymacs writers. Other processes can
race the final check and rename. [Linux fsync(2)](https://man7.org/linux/man-pages/man2/fsync.2.html)
explains the separate directory sync. Remote filesystems, kernel or device
failure and actual power-loss behavior remain outside these checks.

## Backups

Safety mode keeps the previous on-disk contents in `.cpymacs-backups/` beside
the destination. The private directory uses 0700 and copies use 0600. Names
combine part of the filename and a path digest. Generation `.1` is newest,
followed by `.2` and `.3`. Duplicate old content from repeated failed saves
does not consume all generations. An unsafe directory, failed backup,
verification error or sync error stops the save before replacement.

Copy a backup to a separate filename and compare before restoring. Exclude
`.cpymacs-backups/` from Git where appropriate. Later saves rotate out older
versions, so keep independent copies for longer retention.

## Recovery

In safety mode the first dirty request attempts a private checkpoint.
Further automatic attempts are throttled to 30 seconds per buffer. Backend
idle polling also checks for due work, even without a new key. Use
`M-x recovery-checkpoint` to request an immediate checkpoint. Handled shutdown
and EOF attempt a final checkpoint outside signal handlers. Successful saves
and explicit discard clean up the corresponding copies. Even when the buffer
revision has not changed, a due or forced check now verifies the checkpoint
path and metadata. The editor holds one close-on-exec file descriptor per
live checkpoint to identify its file. If another file replaces a checkpoint
or a hard link appears, the editor leaves that entry alone and writes its
next copy under a new name. External writers can still race the final
filesystem operation. Avoid editing the checkpoint directory during a session.

A checkpoint can contain the exact text that triggered a save warning.
A failed checkpoint reports a problem and leaves the original alone. SIGKILL,
a crash or power loss can prevent the final attempt. Edits since the last
successful checkpoint can be lost. Synchronous writes can delay the first edit
of a large file.

The default path is `$XDG_STATE_HOME/cpymacs/recovery`, falling back to
`$HOME/.local/state/cpymacs/recovery`. Set `CPYMACS_RECOVERY_DIR` to an absolute
private directory, optionally ending in a slash. `CPYMACS_RECOVERY=0`
disables checkpoints only. This setting is read on first use. Fast mode rejects
manual checkpoints even with `CPYMACS_RECOVERY=1`.

From the source root, list and verify copies, then extract one to a **new**
path. The installed tools live in `<prefix>/share/cpymacs/tools/`.

```sh
python3 tools/recover.py --list
python3 tools/recover.py --extract /absolute/path/session-example.cpr --output recovered-copy.py
```

The `.cpr` format contains metadata and raw text. A buffer label over
4096 UTF-8 bytes is shortened with `name_truncated` set to true. The path
and file bytes stay intact. Open the extracted file to compare it with the
saved version.

## Independent text check

The Python standard-library checker works independently of the C editor.

```sh
python3 tools/check_text_safety.py --staged
python3 tools/check_text_safety.py --staged --syntax
python3 tools/check_text_safety.py file.py settings.toml
python3 tools/check_text_safety.py --baseline original.py edited.py
python3 tools/check_text_safety.py --staged --json
```

`--staged` reads Git index blobs, including partial staging, renames and an
initial commit. Known text formats are checked for invalid UTF-8 and NUL.
Other binary files, symlinks and submodules are skipped with reasons. Supply
unrecognized text paths explicitly. The optional syntax check parses Python
without executing it. Use the target Python version. A legal string may still
contain unwanted invisible characters.

Exit status 0 means clean, 1 means findings and 2 means incomplete or failed
checks. Reject either nonzero result in a pre-commit gate. The default read
limit is 64 MiB per file and the diagnostic limit is 65,536 findings per file
or baseline. Exceeding a limit fails the check. Adapt the example
`tools/pre-commit-text-safety` to the local paths and any existing hooks.
Keep `check_text_safety.py` and `safety_ranges.json` together.

## Costs and evidence

The editor reuses inspection results for a revision, scans ASCII in runs
and hashes flagged lines. Navigation can seek into the affected line list.
The JSON grammar check precedes a single json-c decode. Raw UTF-8 needs no
extra conversion and valid surrogate pairs are converted during validation.
Safety mode adds disk checks and copies. See the [0.2.9 measurements](performance-0.2.9.json),
[current verification](verification-0.2.10.md) and [Unicode data and license](provenance.md).
Tests with Linux pseudo-terminals cannot establish how every PuTTY, clipboard
or SSH configuration transforms text. Python configuration runs with the
user's privileges and can write files independently.
