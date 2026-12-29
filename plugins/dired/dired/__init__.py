"""Local, keyboard-driven directory editing for cpymacs."""
from __future__ import annotations

from copy import copy
from functools import partial
import json
import os
from pathlib import Path
import re
import stat

from . import operations
from .listing import Listing, NameFilter, display


def _default(api) -> Path:
    if api.buffer["directory"]:
        return Path(api.buffer["directory"])
    return api.path.parent if api.path else Path.cwd()


def _initial(path: Path) -> str:
    return str(path).rstrip("/") + "/"


def _path(root: Path, answer: str) -> Path:
    if not answer:
        raise ValueError("No file name supplied")
    return root / Path(answer).expanduser()


def _interactive(api, action, *args):
    try:
        action(*args)
    except (OSError, RuntimeError, ValueError, OverflowError, re.error) as exc:
        api.status(display(str(exc)))


def _ask(api, label, callback, initial="", kind="text"):
    api.prompt(label, partial(_interactive, api, callback), initial, kind=kind)


def _other(api, action, *, stay=False):
    split = api.buffer["window_count"] == 1
    if split:
        api.run_command("split-window-below")
    api.run_command("other-window")
    try:
        action(split)
    except Exception:
        if split:
            api.run_command("delete-window")
        else:
            api.run_command("other-window", count=-1)
        raise
    if stay:
        api.run_command("other-window", count=-1)


class Dired:
    def __init__(self, api):
        self.api = api
        self.views: dict[int, Listing] = {}
        self.previews: dict[int, str] = {}

    def visit(self, path, *, focus=None, other=False, stay=False, scope=None):
        api = self.api
        root = path.resolve(strict=True)
        origin = api.buffer["id"]
        live = {b["id"]: b["name"] for b in api.buffers()}
        self.views = {i: v for i, v in self.views.items() if i in live}
        view = next((v for v in self.views.values() if v.directory == root and v.scope == scope), None)
        if view is None:
            suffix = scope.label() if scope else ""
            base = f"*Dired: {display(str(root))}{suffix}*"
            name = base
            number = 2
            while name in live.values():
                name = f"{base}<{number}>"
                number += 1
            view = Listing(root, name, scope)
        else:
            # Don't change the live model until the new listing is visible.
            # A failed split must leave its old rows and identities intact.
            view = copy(view)
            view.history = []
        row = 2
        if api.buffer["name"] == view.name:
            row = view.index(api.point)
            if focus is None and row >= 0:
                focus = view.entries[row].name
        elif focus is None:
            focus = view.focus
        view.read()

        def show(split):
            view.render(api, row, focus)
            current = api.buffer["id"]
            if origin != current:
                view.previous, view.close_window = origin, split
            elif split:
                view.close_window = True
            self.views[current] = view
            api.status(f"{len(view.entries) - 2} entries   (Type ? for help)")

        if other:
            _other(api, show, stay=stay)
        else:
            show(False)

    def up(self, view, *, other):
        if view.scope:
            row = view.index(self.api.point)
            focus = view.entries[row].name if row >= 2 else None
            return self.visit(view.directory, focus=focus, other=other)
        return self.visit(view.directory.parent, focus=view.directory.name, other=other)

    def start(self, command, api):
        root = _default(api)
        other = command.endswith("-other-window")
        if command.startswith("dired-jump"):
            def jump(value):
                path = _path(root, value)
                self.visit(path.parent, focus=path.name, other=other)
            if api.argument:
                return jump(api.argument)
            if api.argument_explicit:
                return _ask(api, "Jump to Dired file: ", jump, _initial(root), "file")
            if api.buffer["mode"] == "dired-mode" and api.buffer["id"] in self.views:
                return self.up(self.views[api.buffer["id"]], other=other)
            if not api.path:
                return self.visit(root, other=other)
            return jump(str(api.path))

        def accept(value):
            path = _path(root, value)
            if command == "find-file-other-window":
                if path.is_dir():
                    return self.visit(path, other=True)
                # Path removes trailing slashes. Preserve the request for a
                # directory so a typo cannot create a new regular file buffer.
                _other(api, lambda split: api.open_file(_initial(path) if value.endswith("/") else path))
            elif path.is_dir():
                self.visit(path, other=other)
            else:
                if value.endswith("/") or path.name in {"", ".."}:
                    raise ValueError("Not a directory")
                # Resolve only the parent. A symlink (even a broken one)
                # is itself a valid selection, and '*' can be a literal name.
                try:
                    path.lstat()
                    wildcard = False
                except FileNotFoundError:
                    if not any(c in path.name for c in "*?["):
                        raise
                    wildcard = True
                self.visit(path.parent, scope=NameFilter(path.name, wildcard), other=other)

        if api.argument is not None:
            return accept(api.argument)
        if command == "find-file-other-window":
            label = "Find file other window: "
        else:
            label = "Dired other window (directory): " if other else "Dired (directory): "
        _ask(api, label, accept, _initial(root), "file")

    def quit(self, view):
        api = self.api
        if view.close_window and api.buffer["window_count"] > 1:
            view.close_window = False
            return api.run_command("delete-window")
        buffers = {b["id"]: b["name"] for b in api.buffers()}
        name = buffers.get(view.previous)
        if not name or name == view.name:
            name = ""
        api.run_command("switch-to-buffer", name)

    def preview(self, view, path):
        api = self.api
        resolved = path.resolve(strict=True)
        live = api.buffers()
        existing = next((b for b in live if b["path"] == str(resolved)), None)
        limit = 16 * 1024 * 1024
        if existing:
            api.run_command("switch-to-buffer", existing["name"])
            try:
                if api.buffer["size"] > limit:
                    raise ValueError("Preview exceeds 16 MiB")
                text = api.get_text()
            finally:
                api.run_command("switch-to-buffer", view.name)
        else:
            if not stat.S_ISREG(resolved.stat().st_mode):
                raise ValueError("Preview requires a regular file")
            def reader(name, flags):
                return os.open(name, flags | os.O_NONBLOCK | os.O_NOFOLLOW)
            with open(resolved, "rb", opener=reader) as source:
                raw = source.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("Preview exceeds 16 MiB")
            text = raw.decode("utf-8-sig")
            if "\x00" in text:
                raise ValueError("Preview requires UTF-8 text without NUL")
        name = f"*View: {display(str(path))}*"
        api.log(name, text, directory=view.directory)
        api.run_command("switch-to-buffer", name)
        api.set_mode("dired-view-mode", "text", 0)
        self.previews[api.buffer["id"]] = view.name
        api.status("Read-only preview. Type q to return")

    def close_preview(self, api):
        name = self.previews.pop(api.buffer["id"], None)
        if name:
            api.run_command("kill-buffer", api.buffer["name"])
            if any(b["name"] == name for b in api.buffers()):
                api.run_command("switch-to-buffer", name)

    def local(self, command, api):
        info = api.buffer
        view = self.views.get(info["id"])
        if not view or info["mode"] != "dired-mode" or view.revision != info["revision"]:
            return api.status("Not in a current Dired listing")
        _interactive(api, self.execute, view, command, info)

    def execute(self, v, command, info):
        api = self.api
        row = v.index(info["point"])
        count = api.argument_count
        prefix = api.argument_explicit
        here = v.entries[row] if row >= 0 else None
        if command == "quit-window":
            return self.quit(v)
        if command == "dired-summary":
            return api.status("n/p move  RET open  ^ up  m/u mark  d/x delete  C copy  R rename  + mkdir  g refresh  q quit")
        if command == "dired-up-directory":
            return self.up(v, other=prefix)
        if command in {"dired-next-line", "dired-previous-line"}:
            return v.move(api, row + (count if command == "dired-next-line" else -count))
        if command in {"dired-next-marked-file", "dired-prev-marked-file",
                       "dired-next-dirline", "dired-prev-dirline"}:
            delta = -count if command.startswith("dired-prev-") else count
            return v.seek(api, row, delta, marked=command.endswith("-marked-file"))
        if command in {"dired-revert", "dired-sort-toggle-or-edit", "dired-hide-details-mode"}:
            if command == "dired-hide-details-mode":
                v.hide_details = not v.hide_details
            else:
                if command == "dired-sort-toggle-or-edit":
                    v.by_time = not v.by_time
                v.read()
            return v.render(api, row, here.name if here else None)
        if command == "dired-goto-file":
            def goto(answer):
                path = _path(v.directory, answer)
                if path.parent.resolve() == v.directory:
                    for i, item in enumerate(v.entries):
                        if item.name == path.name:
                            return v.move(api, i)
                api.status("File not in this listing")
            return self.read_path("Goto file: ", v, goto)
        if command == "dired-undo":
            return v.undo(api)
        if command in MARKS:
            if info["mark_active"] and info["mark"] != info["point"]:
                entries, target = _region(v, info), row
            else:
                if command == "dired-unmark-backward":
                    count = -count
                target = row + count
                entries = _nearby(v, row, count)
            return v.mark(api, ((entry, MARKS[command]) for entry in entries), target)
        if command == "dired-number-of-marked-files":
            marked = [entry for entry in v.entries if v.marks.get(entry.name) == "*"]
            if not marked:
                return api.status("No marked files")
            size = sum(e.stamp[3] for e in marked)
            return api.status(f"{len(marked)} marked file{'s' if len(marked) != 1 else ''} ({size} bytes)")
        if command == "dired-unmark-all-files":
            def remove(marker):
                if len(marker) > 1:
                    raise ValueError("Enter a single mark or RET")
                v.mark(api, ((e, None) for e in v.entries
                             if not marker or v.marks.get(e.name) == marker), row)
            return _ask(api, "Remove marks (RET means all): ", remove)
        if command == "dired-unmark-all-marks":
            return v.mark(api, ((e, None) for e in v.entries), row)
        if command == "dired-toggle-marks":
            return v.mark(api, ((e, None if v.marks.get(e.name) == "*" else "*")
                                for e in _region(v, info) if v.marks.get(e.name) in (None, "*")), row)
        if command in FILTERS:
            predicate, marker = FILTERS[command]
            if prefix and command != "dired-mark-all-files":
                marker = None
            return v.mark(api, ((e, marker) for e in _region(v, info) if predicate(e)), row)
        if command in {"dired-mark-files-regexp", "dired-flag-files-regexp"}:
            deleting = command == "dired-flag-files-regexp"
            marker = None if prefix else ("D" if deleting else "*")
            def mark(pattern):
                if not pattern:
                    raise ValueError("Empty regexp")
                matches = re.compile(pattern).search
                v.mark(api, ((e, marker) for e in _region(v, info) if matches(e.name)), row)
            if api.argument is not None:
                return mark(api.argument)
            verb = "Unmark" if prefix else ("Flag for deletion" if deleting else "Mark")
            return _ask(api, f"{verb} files (regexp): ", mark)
        if command == "dired-create-directory":
            def create(answer):
                path = _path(v.directory, answer)
                operations.mkdir(path)
                self.refresh(v, row, path)
                api.status(f"Created {display(str(path))}")
            return self.read_path("Create directory: ", v, create, directory=True)
        if command in OPEN:
            if not here:
                return api.status("No file on this line")
            path = v.directory / here.name
            if here.ordinary:
                self.check([here], v)
            alternate = command == "dired-find-alternate-file"
            if path.is_dir():
                other = command in {"dired-find-file-other-window", "dired-display-file"}
                self.visit(path, focus=v.directory.name if here.name == ".." else None,
                           other=other, stay=command == "dired-display-file")
            elif command == "dired-view-file":
                return self.preview(v, path)
            elif command in {"dired-find-file-other-window", "dired-display-file"}:
                return _other(api, lambda split: api.open_file(path), stay=command == "dired-display-file")
            else:
                api.open_file(path)
            if alternate and api.buffer["id"] != info["id"]:
                replacement = self.views.get(api.buffer["id"])
                if replacement:
                    if v.previous != api.buffer["id"]:
                        replacement.previous = v.previous
                    replacement.close_window = v.close_window
                api.run_command("kill-buffer", v.name)
                self.views.pop(info["id"], None)
            return
        full_names = command == "dired-copy-filename-as-kill" and (count == 0 or api.argument_universal)
        if command == "dired-do-flagged-delete":
            selected = [item for item in v.entries if v.marks.get(item.name) == "D"]
            if not selected:
                return api.status("No deletions requested")
        elif prefix and not full_names:
            # A numeric prefix overrides '*' marks. A plain C-u selects only point.
            selected = _nearby(v, row, 1 if api.argument_universal else count)
        else:
            selected = [item for item in v.entries if v.marks.get(item.name) == "*"]
            if not selected and command != "dired-do-kill-lines" and here and here.ordinary:
                selected = [here]
        if not selected:
            return api.status("No operable file on this line" if command != "dired-do-kill-lines"
                              else "No marked files")
        if command == "dired-do-kill-lines":
            return v.hide(api, selected, row)
        if command == "dired-do-redisplay":
            v.read({e.name for e in selected})
            return v.render(api, row, here.name if here else None)
        if command == "dired-diff":
            def compare(answer=None):
                paths = self.check(selected, v)
                if answer is not None:
                    paths.append(_path(v.directory, answer))
                if len(paths) != 2 or not all(p.is_file() for p in paths):
                    raise ValueError("Compare two regular files")
                api.run_command("ediff-files", json.dumps([str(p) for p in paths]))

            if len(selected) == 1:
                return self.read_path("Diff with: ", v, compare)
            return compare()
        if command == "dired-copy-filename-as-kill":
            values = [str(v.directory / e.name) if full_names else e.name for e in selected]
            names = values[0] if len(values) == 1 else " ".join(
                json.dumps(value, ensure_ascii=False) if re.search(r"""[\s"'\\]""", value) else value
                for value in values)
            api.copy(names)
            return api.status(display(names))
        self.action(v, row, command, selected)

    def read_path(self, label, v, callback, *, directory=False):
        if self.api.argument is not None:
            return callback(self.api.argument)
        _ask(self.api, label, callback, _initial(v.directory), "directory" if directory else "file")

    def check(self, selected, v, *, destructive=False):
        if self.api.buffer["revision"] != v.revision or self.api.buffer["name"] != v.name:
            raise ValueError("Listing changed. Press g to refresh")
        paths = [v.directory / item.name for item in selected]
        for path, item in zip(paths, selected):
            try:
                same = operations.identity(path.lstat()) == item.stamp
            except FileNotFoundError:
                same = False
            if not same:
                raise ValueError(f"{item.name} changed. Press g to refresh")
        if destructive:
            for buf in self.api.buffers():
                if buf["path"] and any(Path(buf["path"]).is_relative_to(path) for path in paths):
                    raise ValueError(f"File visited in {buf['name']}. Close that buffer first")
        return paths

    def refresh(self, view, row, target=None, marks=None):
        view.read()
        focus = None
        if target and target.parent.resolve() == view.directory:
            focus = target.name
        if marks:
            view.marks.update((e.name, marks[e.name]) for e in view.entries if e.name in marks)
        view.render(self.api, row, focus)

    def action(self, v, row, command, selected):
        api = self.api
        expected = {v.directory / entry.name: entry.stamp for entry in selected}
        single = len(selected) == 1
        what = display(selected[0].name) if single else f"[{len(selected)} files]"
        if command in {"dired-do-delete", "dired-do-flagged-delete"}:
            if not single:
                example = ", ".join(display(e.name) for e in selected[:3])
                what += " " + example[:48] + ("…" if len(example) > 48 or len(selected) > 3 else "")

            def confirm(answer, recursive=False):
                if answer != "yes":
                    return api.status("Deletion cancelled")
                paths = self.check(selected, v, destructive=True)
                if not recursive and any(stat.S_ISDIR(e.mode) and next(p.iterdir(), None) is not None
                                         for p, e in zip(paths, selected)):
                    return _ask(api, f"Recursively delete {what} and all contents (yes or no) ",
                                partial(confirm, recursive=True), kind="confirm")
                try:
                    operations.delete(paths, recursive=recursive, expected=expected)
                finally:
                    self.refresh(v, row)
                api.status(f"Deleted {what}")

            self.check(selected, v, destructive=True)
            return _ask(api, f"Delete {what} (yes or no) ", confirm, kind="confirm")

        verb = TRANSFERS[command]

        def transfer(answer):
            target = _path(v.directory, answer)
            if answer.endswith("/") and not target.is_dir():
                raise ValueError("Destination directory does not exist")
            move = verb == "Rename"
            paths = self.check(selected, v, destructive=move)
            marks, focus = {}, None
            try:
                if verb in ("Hardlink", "Symlink", "Relative symlink"):
                    focus = operations.links(paths, target, symbolic=verb != "Hardlink",
                                             relative=verb == "Relative symlink", expected=expected)[0]
                else:
                    destinations = operations.transfer(paths, target, move=move, expected=expected)
                    focus = destinations[0]
                    for source, dest in zip(paths, destinations):
                        if dest.parent.resolve() == v.directory:
                            if not move:
                                marks[dest.name] = "C"
                            elif v.marks.get(source.name) == "*":
                                marks[dest.name] = "*"
            finally:
                self.refresh(v, row, focus, marks)
            api.status(f"{verb}: {what} → {display(str(target))}")

        self.read_path(f"{verb} {what} to: ", v, transfer, directory=not single)


def _nearby(view, row, count):
    start, end = sorted((row, row + count))
    return view.entries[max(2, start):max(2, end)]


def _region(view, info):
    if not info["mark_active"] or info["mark"] == info["point"]:
        return view.entries
    start, end = sorted((info["mark"], info["point"]))
    return view.entries[max(2, view.index(start)):view.index(end - 1) + 1]


MARKS = {"dired-mark": "*", "dired-unmark": None, "dired-unmark-backward": None,
         "dired-flag-file-deletion": "D"}
FILTERS = {
    "dired-mark-directories": (lambda e: stat.S_ISDIR(e.mode), "*"),
    "dired-mark-symlinks": (lambda e: stat.S_ISLNK(e.mode), "*"),
    "dired-mark-executables": (lambda e: stat.S_ISREG(e.mode) and e.mode & 0o111, "*"),
    "dired-mark-all-files": (lambda e: True, "*"),
    "dired-flag-backup-files": (lambda e: not stat.S_ISDIR(e.mode) and e.name.endswith("~"), "D"),
    "dired-flag-auto-save-files": (lambda e: not stat.S_ISDIR(e.mode) and
                                  len(e.name) > 2 and e.name.startswith("#") and e.name.endswith("#"), "D"),
}
OPEN = {"dired-find-file", "dired-find-file-other-window", "dired-display-file",
        "dired-find-alternate-file", "dired-view-file"}
TRANSFERS = {"dired-do-copy": "Copy", "dired-do-rename": "Rename",
             "dired-do-hardlink": "Hardlink", "dired-do-symlink": "Symlink",
             "dired-do-relsymlink": "Relative symlink"}
GLOBAL = {
    "dired": ("C-x d",), "dired-other-window": ("C-x 4 d",),
    "dired-jump": ("C-x C-j",), "dired-jump-other-window": ("C-x 4 C-j",),
    "find-file-other-window": ("C-x 4 f", "C-x 4 C-f"),
}
LOCAL = {
    "dired-next-line": ("n", " ", "C-n", "<down>"),
    "dired-previous-line": ("p", "C-p", "<up>"),
    "dired-next-marked-file": ("M-}", "* C-n"), "dired-prev-marked-file": ("M-{", "* C-p"),
    "dired-next-dirline": (">",), "dired-prev-dirline": ("<",),
    "dired-find-file": ("RET", "f", "e"), "dired-find-file-other-window": ("o",),
    "dired-view-file": ("v",), "dired-copy-filename-as-kill": ("w",), "dired-diff": ("=",),
    "dired-display-file": ("C-o",), "dired-find-alternate-file": ("a",),
    "dired-up-directory": ("^",), "dired-goto-file": ("j",),
    "dired-revert": ("g",), "dired-sort-toggle-or-edit": ("s",),
    "dired-hide-details-mode": ("(",), "dired-summary": ("?",),
    "quit-window": ("q",), "dired-undo": ("C-/", "C-_", "C-x u"),
    "dired-mark": ("m", "* m"), "dired-unmark": ("u", "* u"),
    "dired-do-kill-lines": ("k",), "dired-do-redisplay": ("l",),
    "dired-unmark-all-files": ("M-DEL", "* ?"), "dired-number-of-marked-files": ("* N",),
    "dired-unmark-backward": ("DEL", "* DEL"), "dired-unmark-all-marks": ("U", "* !"),
    "dired-toggle-marks": ("t", "* t"), "dired-mark-files-regexp": ("% m", "* %"),
    "dired-mark-directories": ("* /",), "dired-mark-symlinks": ("* @",),
    "dired-mark-executables": ("* *",), "dired-mark-all-files": ("* s",),
    "dired-flag-files-regexp": ("% d",), "dired-flag-auto-save-files": ("#",),
    "dired-flag-file-deletion": ("d",), "dired-flag-backup-files": ("~",),
    "dired-do-flagged-delete": ("x",), "dired-do-delete": ("D",),
    "dired-do-copy": ("C",), "dired-do-rename": ("R",), "dired-create-directory": ("+",),
    "dired-do-hardlink": ("H",), "dired-do-symlink": ("S",), "dired-do-relsymlink": ("Y",),
}


def install(api):
    if getattr(api, "_dired_installed", False):
        return
    browser = Dired(api)
    for command, keys in GLOBAL.items():
        api.add_command(command, partial(browser.start, command))
        for key in keys:
            api.bind_key(key, command)
    for command, keys in LOCAL.items():
        api.add_command(command, partial(browser.local, command))
        for key in keys:
            api.bind_key(key, command, mode="dired-mode")
    api.add_command("dired-quit-view", browser.close_preview)
    api.bind_key("q", "dired-quit-view", mode="dired-view-mode")
    api.bind_key(" ", "scroll-up-command", mode="dired-view-mode")
    api.bind_key("DEL", "scroll-down-command", mode="dired-view-mode")
    api._dired_installed = True
