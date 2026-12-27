#!/usr/bin/env python3
"""Optional live PTY comparison with GNU Emacs 30.1 (requires pexpect and pyte).

    python3 tests/compare_emacs_completion.py build/cpymacs --emacs emacs
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

import pexpect
import pyte


KEYS = {
    "C-x C-f": "\x18\x06", "C-x o": "\x18o", "C-x 3": "\x183", "C-x d": "\x18d",
    "TAB": "\t", "RET": "\r", "C-g": "\x07", "M-v": "\x1bv", "M-RET": "\x1b\r",
    "C-x 2": "\x182", "C-x 1": "\x181", "C-x 0": "\x180",
    "C-p": "\x10", "C-n": "\x0e", "C-b": "\x02", "C-f": "\x06",
    "Right": "\x1b[C", "Up": "\x1b[A", "M-<": "\x1b<", "M->": "\x1b>",
    "M-Up": "\x1b[1;3A",
    "Down": "\x1b[B", "M-Down": "\x1b[1;3B", "S-TAB": "\x1b[Z",
}
STEPS = [
    # Exact directory, second TAB, then cycle through all three windows.
    "C-x C-f", "TAB", "TAB", "C-x o", "C-x o", "TAB", "C-x o", "M-v", "C-g", "C-g",
    # Typing alone leaves the old list visible. M-v selects it directly.
    "C-x C-f", "a", "TAB", "p", "M-v", "n", "S-TAB", "q", "C-g",
    # Choosing archive/ resumes the prompt with the slash intact.
    "C-x C-f", "a", "TAB", "M-v", "Down", "RET", "C-g",
    "C-x d", "a", "?", "M-Down", "M-Down", "C-g",
    # Header versus candidate motion, horizontal and vertical wrapping.
    "C-x C-f", "a", "TAB", "M-v", "C-p", "C-n", "C-f", "C-b", "Up", "Right",
    "Down", "n", "M-<", "TAB", "M->", "p", "q", "C-g",
    # Three pages with overlapping rows, then TAB wraps to the top.
    "C-x C-f", "many/f", "TAB", "TAB", "TAB", "TAB", "TAB", "M-v", "q", "C-g",
    "C-x C-f", "a", "TAB", "z", "TAB", "C-g",
    "C-x C-f", "a", "TAB", "M-Up", "M-RET", "C-g",
    "C-x 2", "C-x C-f", "a", "TAB", "C-x o", "C-x o", "C-x o", "TAB", "C-g",
    "C-g", "C-x 1",
    # The completion window spans both columns. Open apricot on the right.
    "C-x 3", "C-x o", "C-x C-f", "a", "TAB", "C-x o", "C-x o", "C-x o", "C-x o",
    "M-v", "n", "RET",
    "C-x C-f", "a", "?", "M-Down", "M-RET",
]


def snapshot(screen, menu):
    rows = [line.rstrip() for line in screen.display]
    # Compare mode line locations and buffer names, omitting editor-specific flags.
    modes = [(i, re.findall(r"original|apple|apricot|\*Completions\*", line))
             for i, line in enumerate(rows[:-1]) if line.startswith(("-", "%"))]
    listing = modes and "*Completions*" in modes[-1][1]
    boundary = modes[-2][0] if listing and len(modes) > 1 else 22
    x, y = screen.cursor.x, screen.cursor.y
    # Only the editing area starts one row later under GNU Emacs's menu.
    if modes and y < modes[0][0]:
        y -= menu
    return {
        "body": rows[menu],
        "mode lines": modes,
        "cursor": (x, y),
        "completion rows": rows[boundary + 1:22],  # retain all inter-column spaces
        # cpymacs echoes the file name after a successful visit.
        "prompt": "" if rows[-1].startswith("Opened ") else rows[-1],
    }


def capture(binary, flags, directory, home, menu):
    screen = pyte.Screen(80, 24)
    stream = pyte.Stream(screen)
    env = dict(os.environ, HOME=str(home), TERM="xterm-256color", LC_ALL="C.UTF-8",
               CPYMACS_RECOVERY="0")
    frames = []
    with pexpect.spawn(binary, flags + ["original"], cwd=directory, env=env,
                       encoding="utf-8", dimensions=(24, 80)) as child:
        child.delaybeforesend = 0
        # Some Emacs builds draw *scratch* before visiting the command-line file.
        deadline = time.monotonic() + 10
        while "original" not in screen.display[22]:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"{binary} did not open original")
            stream.feed(child.read_nonblocking(65536, timeout=deadline - time.monotonic()))
        for name in STEPS:
            child.send(KEYS.get(name, name))
            # Read one complete redraw, including transient minibuffer messages.
            timeout = 0.75
            try:
                while True:
                    stream.feed(child.read_nonblocking(65536, timeout=timeout))
                    timeout = 0.09
            except pexpect.TIMEOUT:
                frames.append(snapshot(screen, menu))
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cpymacs", type=Path)
    parser.add_argument("--emacs", default="emacs")
    args = parser.parse_args()
    emacs = shutil.which(args.emacs)
    if not emacs:
        parser.error(f"Cannot find {args.emacs!r}")
    with tempfile.TemporaryDirectory(prefix="cm") as root:
        home, work = Path(root) / "h", Path(root) / "w"
        home.mkdir()
        work.mkdir()
        for name in ("original", "apple", "apricot", "banana"):
            (work / name).write_text(name.upper() + "\n", encoding="utf-8")
        for name in ("archive", "azalea"):
            (work / name).mkdir()
        (work / "many").mkdir()
        for i in range(220):
            (work / "many" / f"files{i:03}").touch()
        expected = capture(str(Path(emacs).absolute()), ["-Q", "-nw", "--no-splash"],
                           work, home, menu=1)
        actual = capture(str(args.cpymacs.absolute()), ["-q"], work, home, menu=0)

    failed = 0
    for step, (name, ref, got) in enumerate(zip(STEPS, expected, actual), 1):
        if ref != got:
            failed += 1
            print(f"Step {step} ({name})")
            for field in ref:
                if ref[field] != got[field]:
                    print(f"  {field}\n    Emacs   {ref[field]!r}\n    cpymacs {got[field]!r}")
    print(f"{len(STEPS) - failed}/{len(STEPS)} matching PTY snapshots (80x24)")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
