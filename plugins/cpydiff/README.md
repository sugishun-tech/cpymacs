# cpydiff 0.2.1

Run `M-x ediff RET`, select file A, then file B. Use `TAB` for filename
completion and `RET` to accept a path or the displayed default. Press `C-g`
to cancel any prompt. Relative paths start in the current file or Dired
directory. Already visited files use their live text, including unsaved edits.

This version requires [cpymacs](https://github.com/sugishun-tech/cpymacs)
0.2.14 or later for buffer completion and buffer metadata. The CMake install
and Debian package include cpydiff and its [MIT license](LICENSE). No user
configuration is needed, even with `-q`. Remove the [old setup](examples/init.py)
if it is still in your configuration. The `--no-python` flag disables plugins.

## Compare and edit

The first difference is selected when the comparison opens. Press `a` to
copy A's block to B. The same block stays selected, marked `=`. Press `r b`
to restore that block in B, or `SPC` to advance. Press `w b` to save B and
`q` to return to the original buffer. Two-key sequences such as `w b` mean
pressing `w` followed by `b`.

| Keys | Action |
| --- | --- |
| `SPC`, `n` / `DEL`, `p` | Next / previous difference |
| `j` number `RET`, `C-l` or `.` | Jump to a difference, recenter |
| `a` / `b` | Copy the selected block A → B / B → A |
| `r a` / `r b` | Restore this block on A / B to its text at the last comparison |
| `w a` / `w b` | Save A / B, including other unsaved edits in that buffer |
| `TAB`, `C-x C-s` | Change save target, save the side labeled SAVE |
| `u` / `U` | Undo / redo a session edit or staged choice |
| `~` | Swap A and B, keeping edits and history with each buffer |
| `\|` | Switch between side-by-side and stacked panes |
| `v` / `V` or `^`, `C-n` / `C-p`, `>` / `<` | Scroll both panes by 8 rows, 1 row or 12 characters |
| `*`, `h`, `f` | Toggle fine differences, selection highlight, folded context |
| `# #` or `W`, `!` | Toggle ignoring spaces and tabs, recompute from live buffers |
| `?`, `q` | Help, close without saving. Applied edits remain in their buffers |

Two-way copies replace whole raw lines including their endings. Repeating
the same copy preserves the undo history. Copying a deletion leaves a
selectable placeholder. Recomputing with `!` or changing whitespace mode
renumbers the remaining differences and resets the restore baseline. These
keys replace the old single-key `r` and `w` shortcuts. The last edited side
becomes the save target. For an unnamed buffer, close the comparison and
use `C-x C-w` in that buffer. If you leave the views manually, run
`M-x ediff-quit`.

## Other commands

- `M-x ediff-files` is equivalent to `M-x ediff`. In Dired, mark two files and press `=`.
- `M-x ediff-buffers` accepts existing buffer names, including unnamed drafts. `TAB` completes a name.
- `M-x ediff-directories` compares two trees on disk. `RET` opens a DIFF pair, `d` returns and `r` or `g` rescans. The scan lists one-sided entries, type changes, skipped links or devices and limits. The scan does not write files.
- `M-x ediff-merge` takes **ancestor, A, B** in that order. **B is the destination.** Independent changes combine in memory. Choose `a`, `b` or `o` (ancestor) for each conflict and press `n` to advance. Once resolved, `t` toggles a preview. Press `m` to apply to B in one undo group and return to A/B comparison. If the result already matches B, the existing undo history stays intact. Save separately.

## Limits

- One session. Read-only diagnostic views use native selection and lexical colors. `+`, `-`, `~` are relative to A. Quoted segments mark changed text. Control characters and syntax delimiters may be escaped. Long lines show 256 characters at a time. BOM belongs to the destination and is invisible to the text API.
- In a narrow window `TAB` switches sides and `s` retries splitting. Exact scroll offsets and manually rearranged layouts cannot be restored through this API.
- UTF-8 without NUL. Each input is limited to 16 MiB and 250,000 lines, with up to 20,000 changes per diff. Ambiguous oversized regions marked `?` cannot be copied or auto-merged. Directory scans allow 10,000 entries per tree and 256 MiB of paired content per side. Commands run synchronously.
- Native save checks, hooks, safety recovery and undo rules apply. If a live buffer changes outside cpydiff, `!` refreshes it and clears session history and staged choices. This does not reload files from disk. A fresh edit drops native redo as usual.

## Verify

From this directory, set `CPYMACS` to the executable built from this tree
or use the matching installed `cpymacs` on `PATH`.

```sh
export CPYMACS=../../build/cpymacs
python3 -m unittest discover -s tests -v
python3 benchmarks/measure.py
```

Historical 0.1.0 results are in [verification and timings](benchmarks/REPORT.md),
[raw metrics](benchmarks/results.json) and [test output](tests/results.txt).
