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
| `C-x d`, `M-x dired` | Prompt for a directory. Tab completes directory names only. |
| `C-x C-f` | Prompt for a file or directory. Accept a directory to browse it. |
| `C-x C-j` | Open the parent directory at the current file or directory. |
| `C-x 4 d`, `C-x 4 C-j` | Open a directory or jump to the current entry in another window. |
| `C-x 4 f`, `C-x 4 C-f` | Open a file or directory in another window. |

The prompt starts in the directory of the selected file or listing.
Press `TAB` to extend a common prefix or append `/` to a directory.
Press `?` to show matching names. See [filename completion](usage.md#find-a-file-or-directory)
for navigating the list, entering an absolute path and starting at home.

## Browse the listing

| Keys | Action |
|---|---|
| `n`, Space, `C-n`, Down | Move to the next entry. |
| `p`, `C-p`, Up | Move to the previous entry. |
| `RET`, `f` | Visit the entry in this window. |
| `a` | Visit the entry and close the old listing buffer. |
| `o`, `C-o` | Visit in another window. `C-o` leaves focus in Dired. |
| `=` | Compare two marked files with cpydiff. With just one file, supply the second path in the minibuffer. |
| `v` | Preview a file read-only. Press `q` to return to the listing. |
| `^` | Go up and position the cursor on the directory just left. |
| `j` | Jump to a filename in this listing. |
| `g` | Reread the directory. |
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
| `DEL` | Move back and clear the mark or flag. |
| `U`, `* !` | Clear every mark and flag. |
| `t`, `* t` | Toggle `*` marks while retaining deletion and copy flags. |
| `* s` | Mark all entries except `.` and `..`. |
| `* /`, `* @`, `* *` | Mark directories, symbolic links or executable files. |
| `% m`, `* %` | Mark filenames matching a Python regular expression. |
| `M-}`, `M-{` | Move to the next or previous marked or flagged entry. |
| `d`, `~` | Flag the entry for deletion with `D`, or flag all names ending in `~`. |
| `C-/`, `C-_`, `C-x u` | Undo a change to marks or flags. |

Use a numeric prefix with `m`, `u` or `d` for several entries, or apply the
command to a region selected with `C-SPC` and movement keys. The listing
keeps up to 64 mark changes. Rereading the directory clears that history
and retains marks only on unchanged entries.

## Work on files

`C`, `R`, `H`, `S`, `w` and `D` use the entries marked `*`, falling back to
the entry under the cursor when there are no such marks. The `x` command
uses only entries flagged `D`. Check the first column before confirming.

| Keys | Action |
|---|---|
| `w`, `C-u w` | Copy names or full paths to the kill ring. Paste with `C-y`. |
| `+` | Create one new directory under an existing parent. |
| `C` | Copy files or directory trees. Copies in this listing get a `C` flag. |
| `R` | Rename or move. |
| `H`, `S` | Create a hard link or an absolute symbolic link for one entry. |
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
  entries. Check the result before retrying.
