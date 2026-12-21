"""Local, keyboard-driven directory editing for cpymacs."""
from __future__ import annotations

from functools import partial
import os
from pathlib import Path
import re
import stat

from . import operations
from .listing import Listing, display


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
    except (OSError, RuntimeError, ValueError, re.error) as exc:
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

    def visit(self, path, *, focus=None, other=False):
        api = self.api
        root = path.resolve(strict=True)
        origin = api.buffer["id"]
        live = {b["id"]: b["name"] for b in api.buffers()}
        self.views = {i: v for i, v in self.views.items() if i in live}
        view = next((v for v in self.views.values() if v.directory == root), None)
        if view is None:
            base = f"*Dired: {display(str(root))}*"
            name = base
            suffix = 2
            while name in live.values():
                name = f"{base}<{suffix}>"
                suffix += 1
            view = Listing(root, name)
        row = 2 if len(view.entries) != 2 else 1
        if api.buffer["name"] == view.name:
            row = view.index(api.point)
            if focus is None and row >= 0:
                focus = view.entries[row].name
        view.read()

        def show(split):
            view.render(api, row, focus)
            current = api.buffer["id"]
            if origin != current:
                view.previous, view.close_window = origin, split
            self.views[current] = view
            api.status(f"{len(view.entries) - 2} entries   (Type ? for help)")

        if other:
            _other(api, show)
        else:
            show(False)

    def start(self, command, api):
        root = _default(api)
        other = command.endswith("-other-window")
        if command.startswith("dired-jump"):
            path = _path(root, api.argument) if api.argument else (api.path or root)
            if api.path is None and not api.buffer["directory"] and not api.argument:
                return self.visit(root, other=other)
            return self.visit(path.parent, focus=path.name, other=other)

        def accept(value):
            path = _path(root, value)
            if command == "find-file-other-window":
                _other(api, lambda split: api.open_file(path))
            else:
                self.visit(path, other=other)

        if api.argument is not None:
            return accept(api.argument)
        label = "Find file other window: " if command == "find-file-other-window" else "Dired (directory): "
        _ask(api, label, accept, _initial(root), "file" if command.startswith("find") else "directory")

    def quit(self, view):
        api = self.api
        if view.close_window and api.buffer["window_count"] > 1:
            return api.run_command("delete-window")
        buffers = {b["id"]: b["name"] for b in api.buffers()}
        name = buffers.get(view.previous)
        if not name:
            name = next((n for n in buffers.values() if n != view.name), "*scratch*")
        api.run_command("switch-to-buffer", name)

    def preview(self, view, path):
        api = self.api
        if path.is_dir():
            return self.visit(path)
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
        here = v.entries[row] if row >= 0 else None
        if command == "quit-window":
            return self.quit(v)
        if command == "dired-summary":
            return api.status("n/p move  RET open  ^ up  m/u mark  d/x delete  C copy  R rename  + mkdir  g refresh  q quit")
        if command == "dired-up-directory":
            return self.visit(v.directory.parent, focus=v.directory.name)
        if command in {"dired-next-line", "dired-previous-line"}:
            return v.move(api, row + (count if command == "dired-next-line" else -count))
        if command in {"dired-next-marked-file", "dired-prev-marked-file"}:
            step = 1 if command == "dired-next-marked-file" else -1
            for i in range(row + step, len(v.entries) if step > 0 else -1, step):
                if v.entries[i].name in v.marks:
                    return v.move(api, i)
            return api.status("No more marked files")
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
            mark = MARKS[command]
            if info["mark_active"]:
                start, end = sorted((info["mark"], info["point"]))
                first, last = v.index(start), v.index(max(start, end - 1))
                indices = range(max(first, 2), last + 1)
                target = row
            else:
                if command == "dired-unmark-backward":
                    count = -count
                target = row + count
                first, last = sorted((row, target))
                indices = range(max(2, first), min(len(v.entries), last))
            return v.mark(api, ((v.entries[i], mark) for i in indices), target)
        if command in FILTERS:
            selector = FILTERS[command]
            return v.mark(api, ((e, selector(e, v.marks.get(e.name))) for e in v.entries), row)
        if command == "dired-mark-files-regexp":
            def mark(pattern):
                matches = re.compile(pattern).search
                v.mark(api, ((e, "*") for e in v.entries if matches(e.name)), row)
            if api.argument is not None:
                return mark(api.argument)
            return _ask(api, "Mark files (regexp): ", mark)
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
            if command == "dired-view-file":
                return self.preview(v, path)
            if command in {"dired-find-file-other-window", "dired-display-file"}:
                def visit(split):
                    api.open_file(path)
                    if split and api.buffer["id"] in self.views:
                        self.views[api.buffer["id"]].close_window = True
                return _other(api, visit, stay=command == "dired-display-file")
            api.open_file(path)
            if command == "dired-find-alternate-file" and api.buffer["id"] != info["id"]:
                api.run_command("kill-buffer", v.name)
            return
        if command == "dired-do-flagged-delete":
            selected = [item for item in v.entries if v.marks.get(item.name) == "D"]
            if not selected:
                return api.status("No deletions requested")
        else:
            selected = [item for item in v.entries if v.marks.get(item.name) == "*"]
            if not selected:
                if not here or not here.ordinary:
                    return api.status("No operable file on this line")
                selected = [here]
        if command == "dired-diff":
            import json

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
            names = " ".join(str(v.directory / e.name) if count != 1 else e.name for e in selected)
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
            view.marks.update(marks)
        view.render(self.api, row, focus)

    def action(self, v, row, command, selected):
        api = self.api
        single = len(selected) == 1
        what = display(selected[0].name) if single else f"[{len(selected)} files]"
        if command in {"dired-do-delete", "dired-do-flagged-delete"}:
            def confirm(answer, recursive=False):
                if answer != "yes":
                    return api.status("Deletion cancelled")
                paths = self.check(selected, v, destructive=True)
                if not recursive and any(stat.S_ISDIR(e.mode) and next(p.iterdir(), None) is not None
                                         for p, e in zip(paths, selected)):
                    return _ask(api, f"Recursively delete {what} and all contents (yes or no) ",
                                partial(confirm, recursive=True), kind="confirm")
                try:
                    operations.delete(paths, recursive=recursive)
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
                if verb in ("Hardlink", "Symlink"):
                    if not single:
                        raise ValueError("Link one file at a time")
                    focus = target / paths[0].name if target.is_dir() else target
                    operations.link(paths[0], target, symbolic=verb == "Symlink")
                else:
                    destinations = operations.transfer(paths, target, move=move)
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


MARKS = {"dired-mark": "*", "dired-unmark": None, "dired-unmark-backward": None,
         "dired-flag-file-deletion": "D"}
FILTERS = {
    "dired-unmark-all-marks": lambda e, old: None,
    "dired-toggle-marks": lambda e, old: None if old == "*" else old or "*",
    "dired-mark-directories": lambda e, old: "*" if stat.S_ISDIR(e.mode) else old,
    "dired-mark-symlinks": lambda e, old: "*" if stat.S_ISLNK(e.mode) else old,
    "dired-mark-executables": lambda e, old: "*" if stat.S_ISREG(e.mode) and e.mode & 0o111 else old,
    "dired-mark-all-files": lambda e, old: "*",
    "dired-flag-backup-files": lambda e, old: "D" if e.name.endswith("~") else old,
}
OPEN = {"dired-find-file", "dired-find-file-other-window", "dired-display-file",
        "dired-find-alternate-file", "dired-view-file"}
TRANSFERS = {"dired-do-copy": "Copy", "dired-do-rename": "Rename",
             "dired-do-hardlink": "Hardlink", "dired-do-symlink": "Symlink"}
GLOBAL = {
    "dired": ("C-x d",), "dired-other-window": ("C-x 4 d",),
    "dired-jump": ("C-x C-j",), "dired-jump-other-window": ("C-x 4 C-j",),
    "find-file-other-window": ("C-x 4 f", "C-x 4 C-f"),
}
LOCAL = {
    "dired-next-line": ("n", " ", "C-n", "<down>"),
    "dired-previous-line": ("p", "C-p", "<up>"),
    "dired-next-marked-file": ("M-}",), "dired-prev-marked-file": ("M-{",),
    "dired-find-file": ("RET", "f"), "dired-find-file-other-window": ("o",),
    "dired-view-file": ("v",), "dired-copy-filename-as-kill": ("w",), "dired-diff": ("=",),
    "dired-display-file": ("C-o",), "dired-find-alternate-file": ("a",),
    "dired-up-directory": ("^",), "dired-goto-file": ("j",),
    "dired-revert": ("g",), "dired-sort-toggle-or-edit": ("s",),
    "dired-hide-details-mode": ("(",), "dired-summary": ("?",),
    "quit-window": ("q",), "dired-undo": ("C-/", "C-_", "C-x u"),
    "dired-mark": ("m", "* m"), "dired-unmark": ("u", "* u"),
    "dired-unmark-backward": ("DEL",), "dired-unmark-all-marks": ("U", "* !"),
    "dired-toggle-marks": ("t", "* t"), "dired-mark-files-regexp": ("% m", "* %"),
    "dired-mark-directories": ("* /",), "dired-mark-symlinks": ("* @",),
    "dired-mark-executables": ("* *",), "dired-mark-all-files": ("* s",),
    "dired-flag-file-deletion": ("d",), "dired-flag-backup-files": ("~",),
    "dired-do-flagged-delete": ("x",), "dired-do-delete": ("D",),
    "dired-do-copy": ("C",), "dired-do-rename": ("R",), "dired-create-directory": ("+",),
    "dired-do-hardlink": ("H",), "dired-do-symlink": ("S",),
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
