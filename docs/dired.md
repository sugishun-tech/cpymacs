# Dired

Run `cpymacs .` in a directory or press `C-x d RET` in the editor. Dired
opens a read-only listing of the directory, including hidden entries and
symbolic link targets. The cursor starts on a filename. Press `n` or `p`
to move, `RET` to open, `^` to go up and `q` to leave the listing.

Dired is a [bundled Python plugin](plugins.html#bundled). It works with
`-q` and requires no user configuration. The `--no-python` flag disables it.

## Open a directory

| Keys | Action |
|---|---|
| `C-x d`, `M-x dired` | List a directory, one file or names matching a pattern. |
| `C-x C-f` | Prompt for a file or directory. Accept a directory to browse it. |
| `C-x C-j`, `C-u C-x C-j` | Jump to the current file or directory in its parent, or enter a path to jump to. |
| `C-x 4 d`, `C-x 4 C-j` | Open a listing or jump to the current entry in another window. |
| `C-x 4 f`, `C-x 4 C-f` | Open a file or directory in another window. |

The prompt starts in the directory of the selected file or listing.
Press `TAB` to extend a common prefix or append `/` to a directory.
Press `?` to show matching names. See [filename completion](usage.md#find-a-file-or-directory)
for navigating the list, entering an absolute path and starting at home.

Both `C-x d` and `C-x 4 d` complete files and directories. For example,
`C-x d README.md RET` lists one file. Press `RET` on that row to edit it.
`C-x d *.py RET` lists matching names in the current directory. Patterns
apply only to the final component and use case-sensitive Python `fnmatch`
without shell execution. Start the pattern with `.` to include dotfiles.
An existing literal name takes precedence over a pattern, even for a
dangling symlink.

Filtered listings have separate marks and flags. The `g` command keeps the
filter, including when no entries match. Press `^` or `C-x C-j` to open the
full directory at the selected entry. Directory creation and multi-file
destination prompts still complete directories only.

## Browse the listing

| Keys | Action |
|---|---|
| `n`, Space, `C-n`, Down | Move to the next entry. |
| `p`, `C-p`, Up | Move to the previous entry. |
| `>`, `<` | Jump to the next or previous directory line. Numeric arguments count directories. |
| `RET`, `f`, `e` | Visit the entry in this window. Visiting `..` selects the directory just left. |
| `a` | Visit the entry and close the old listing buffer. |
| `o`, `C-o` | Visit in another window. `C-o` leaves focus in Dired. |
| `=` | Compare two marked files with cpydiff. With just one file, supply the second path in the minibuffer. |
| `v` | Preview a file read-only. Press `q` to return to the listing. |
| `^`, `C-u ^` | Go up and select this directory in its parent. Use `C-u` to display the parent in another window. |
| `j` | Jump to a filename in this listing. |
| `k`, `M-1 k` | Hide the marked lines or just the current line. Files stay on disk. |
| `l`, `g` | Refresh the selected entries, or reread the whole directory and restore hidden lines. |
| `s` | Switch between name order and newest modification time first. |
| `(` | Hide or show permissions, link count, owner, group, size and timestamp. |
| `?`, `q` | Show a key summary or quit the listing. |

The `v` preview takes a snapshot of a regular UTF-8 file up to 16 MiB
without NUL bytes. If the file is open, the preview uses the live buffer,
including unsaved edits. Reopen the preview to see later changes.

## Mark and flag entries

For example, to copy all Python files into an existing `archive/` directory,
press `U` to clear old marks, press `% m`, enter `\.py$` and press `RET`.
Check the `*` marks, press `C`, append `archive/` to the proposed directory
and press `RET`. Use `U` to clear the marks when finished.

| Keys | Action |
|---|---|
| `m`, `* m` | Mark with `*` and advance. |
| `u`, `* u` | Clear the mark or flag and advance. |
| `DEL`, `* DEL` | Move back and clear the mark or flag. |
| `U`, `* !` | Clear every mark and flag. |
| `M-DEL`, `* ?` | Enter a mark or flag and press `RET` to clear just that type. Empty input clears all. |
| `* N` | Report the count and total byte size of entries marked with `*`. |
| `t`, `* t` | Toggle `*` marks while retaining deletion and copy flags. |
| `* s` | Mark all entries except `.` and `..`. |
| `* /`, `* @`, `* *` | Mark directories, symbolic links or executable files. |
| `% m`, `* %`, `% d` | Mark names matching a Python regular expression. Use `% d` to flag matches for deletion. |
| `M-}`, `* C-n`, `M-{`, `* C-p` | Jump forward or backward among marks and flags. Movement wraps at either end. |
| `d`, `~`, `#` | Flag one entry, backup files ending in `~`, or auto-save names such as `#memo#` for deletion. |
| `C-/`, `C-_`, `C-x u` | Undo a change to marks, flags or lines hidden with `k`. |

Use a numeric prefix with `m`, `u` or `d` for several entries, or apply the
command to a region selected with `C-SPC` and movement keys. The region
also limits `t`, filename filters and regexp marking. A prefix such as
`C-u` before `* /`, `* @`, `* *`, `% m`, `% d`, `~` or `#` clears matching
marks and flags. The listing keeps up to 64 changes. Rereading entries clears that history
and retains marks only on unchanged entries.

## Work on files

`C`, `R`, `H`, `S`, `Y`, `w` and `D` use the entries marked `*`, falling back to
the entry under the cursor when there are no such marks. A numeric argument
overrides these marks. For example, `M-1 D` requests deletion of only the
current entry, `M-2 C` copies this entry and the next, and `M-- 2 C` copies
the two preceding entries. A bare `C-u` selects only the current entry for
file operations, with the `w` exception below. The `x` command uses only
entries flagged `D`. Check the first column before confirming.

| Keys | Action |
|---|---|
| `w`, `M-0 w` | Copy names or full paths to the kill ring. Multiple names with spaces are quoted. `C-u w` retains cpymacs' full-path behavior. Paste with `C-y`. |
| `+` | Create one new directory under an existing parent. |
| `C` | Copy files or directory trees. Copies in this listing get a `C` flag. |
| `R` | Rename or move. |
| `H`, `S`, `Y` | Create hard links, absolute symbolic links or relative symbolic links. |
| `D` | Request deletion of the selection. |
| `x` | Request deletion of all entries flagged with `d` or `~`. |

To rename one file, clear other marks with `U`, put the cursor on the
file, press `R`, enter the new name after the proposed directory and
press `RET`. An existing directory as the destination keeps each source
name. Several sources require an existing destination directory. Dired
refuses to overwrite an existing entry, including a dangling symlink.

**Deletion is permanent.** Type `yes` and press `RET` to confirm. Deleting
a nonempty directory requires a second confirmation covering all contents.
Use `C-g` to cancel. Deleting a symbolic link removes the link itself.
Buffer undo and [safety-mode backups](safety.md) do not reverse these changes.

## Limits

- Dired works on local files and runs synchronously. A large listing or copy
  can keep the editor busy. Editing files requires UTF-8 without NUL bytes.
  The listing escapes control characters and uses the original names for
  filesystem operations.
- If an entry changed since the listing was read, press `g` and check the
  selection again. Close file buffers visiting a source or any file below
  it before moving or deleting it. Copies use the contents on disk, so save
  any edits you want included.
- Copies preserve symbolic links and reject special files such as FIFOs.
  Copy and rename use Linux `renameat2` with `RENAME_NOREPLACE`. Moving
  across filesystems is unsupported. A batch can stop after completing some
  entries. cpymacs checks all sources against the listing before it starts
  and rechecks each entry as it processes the batch. Filesystem operations
  can race with other programs. Check the result before retrying.
