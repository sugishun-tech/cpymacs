# cpydiff 0.1.0

An Ediff-style plugin for [cpymacs](https://github.com/sugishun-tech/cpymacs) 0.2.9 on Linux. MIT. Python 3.10+ standard library. No helper process.

## Install

From the extracted project root (the one containing this README), run

```sh
install -Dm644 cpydiff/__init__.py ~/.config/cpymacs/cpydiff/__init__.py
```

Append the following to `~/.config/cpymacs/init.py` and restart cpymacs. Use the corresponding directory under `$XDG_CONFIG_HOME` if set. Keep your existing settings.

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    api.load_plugin("cpydiff")
finally:
    sys.path.pop(0)
```

## Compare

Run `M-x ediff` or `M-x ediff-files`. Type an existing file path on the first line and press Return for A, then B. A blank line accepts the displayed default. TAB cycles open candidates. Relative paths use the editor's working directory. A visited file uses its live text, including unsaved edits.

- `M-x ediff-buffers` accepts existing buffer names, including unnamed drafts.
- `M-x ediff-directories` compares two trees on disk. RET opens a DIFF pair, `d` returns and `r` rescans. One-sided entries, type changes, skipped links/devices and limits are listed. No tree writes.
- `M-x ediff-merge` takes **ancestor, A, B** in that order. **B is the destination.** Independent changes combine in memory. For each conflict choose `a`, `b` or `o` (ancestor). Use `n` to advance. Once resolved, `t` toggles the result preview. Press `m` to apply to B in one undo group and return to A/B comparison. Save separately.

| Keys in a view | Action |
| --- | --- |
| n / p, j number RET, . | Next, previous, jump, recenter |
| a / b | Copy current block A → B / B → A |
| u / U | Undo / redo session edits or staged choices |
| TAB, C-x C-s | Change save target, save only the side labeled SAVE |
| v / V, C-n / C-p, > / < | Scroll both panes by 8 rows, 1 row or 12 characters |
| w, f, r / ! | Ignore ASCII spaces/tabs, toggle folds, recompute from buffers |
| ?, q | Help, close without saving. Applied edits remain in their buffers |

Copy uses whole raw lines, including their endings. `w` affects two-way matching only. The last edited side becomes the save target. An unnamed buffer needs native Save As after closing. Use `Esc` or `C-c C-k` to cancel a form. cpymacs handles `C-g` before mode keys. If you leave the views manually, use `M-x ediff-quit`.

## Limits

- One session. Read-only diagnostic views use native selection and lexical colors. `+`, `-`, `~` are relative to A. Quoted segments mark changed text. Control characters and syntax delimiters may be escaped. Long lines show 256 characters at a time. BOM belongs to the destination and is invisible to the text API.
- Use the listed scrolling keys for synchronization. cpymacs handles resizing. In a narrow window TAB switches sides and `s` retries splitting. Exact scroll offsets and manually rearranged layouts cannot be restored through this API.
- UTF-8 without NUL. Each input is limited to 16 MiB and 250,000 lines, with up to 20,000 changes per diff. Ambiguous oversized regions marked `?` cannot be copied or auto-merged. Directory scans allow 10,000 entries per tree and 256 MiB of paired content per side. Commands run synchronously.
- Native save checks, hooks, safety recovery and undo rules apply. No force-save or automatic approval. If a source changes elsewhere, use `r` to refresh. This resets session history and staged choices. A fresh edit drops native redo as usual. Close before rearranging panes or changing modes. Mode-local keys stay registered after first use. No global key overrides or edit hooks.

## Verify

```sh
export CPYMACS=/absolute/path/to/cpymacs
python3 -m unittest discover -s tests -v
python3 benchmarks/measure.py
```

See [verification and timings](benchmarks/REPORT-ja.md), [raw metrics](benchmarks/results.json) and [test output](tests/results.txt).
