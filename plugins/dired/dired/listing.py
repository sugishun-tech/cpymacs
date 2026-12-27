"""Dired's display model. Never recover filenames by parsing rendered text."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fnmatch import fnmatchcase
from functools import lru_cache
import grp
import os
from pathlib import Path
import pwd
import stat
import time

from .operations import identity


def display(name: str) -> str:
    """Keep one terminal line per entry, including undecodable Unix names."""
    if name.isprintable() and "\\" not in name:
        return name
    return "".join(c if c.isprintable() and c != "\\" else repr(c)[1:-1] for c in name)


@lru_cache(maxsize=256)
def _owner(identifier: int, group: bool) -> str:
    try:
        return display(grp.getgrgid(identifier).gr_name if group else pwd.getpwuid(identifier).pw_name)
    except KeyError:
        return str(identifier)


@dataclass(frozen=True)
class Entry:
    name: str
    stamp: tuple[int, ...]
    details: str
    label: str

    @property
    def mode(self):
        return self.stamp[2]

    @property
    def ordinary(self):
        return self.name not in (".", "..")


@dataclass(frozen=True)
class NameFilter:
    """Keep literal names literal even if the file disappears on refresh."""
    name: str
    wildcard: bool

    def matches(self, name: str) -> bool:
        if not self.wildcard:
            return name == self.name
        if name.startswith(".") and not self.name.startswith("."):
            return False
        return fnmatchcase(name, self.name)

    def label(self) -> str:
        kind = "pattern" if self.wildcard else "file"
        return f" [{kind}: {display(self.name)}]"


def _entry(directory: Path, name: str, st: os.stat_result) -> Entry:
    label = display(name)
    if stat.S_ISLNK(st.st_mode):
        label += " -> " + display(os.readlink(directory / name))
    try:
        modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
    except (OverflowError, OSError, ValueError):
        modified = "????-??-?? ??:??"
    owner, group = _owner(st.st_uid, False), _owner(st.st_gid, True)
    details = (f"{stat.filemode(st.st_mode)} {st.st_nlink:>3} {owner} {group} "
               f"{st.st_size:>8} {modified} ")
    return Entry(name, identity(st), details, label)


class Listing:
    def __init__(self, directory: Path, name: str, scope: NameFilter | None = None):
        self.directory, self.name = directory, name
        self.scope = scope
        self.entries: list[Entry] = []
        self.marks: dict[str, str] = {}
        self.history = []
        self.starts: list[int] = []
        self.positions: list[int] = []
        self._rendered_names: tuple[str, ...] = ()
        self.by_time = self.hide_details = False
        self.previous = None
        self.close_window = False
        self.revision = -1
        self.focus = None

    def read(self, names=None):
        """Only replace a live listing after a successful scan."""
        root = self.directory
        dots = [_entry(root, name, (root / name).lstat()) for name in (".", "..")]
        items = []
        if names is None and self.scope and not self.scope.wildcard:
            name = self.scope.name
            try:
                items.append(_entry(root, name, (root / name).lstat()))
            except FileNotFoundError:
                pass
        elif names is None:
            with os.scandir(root) as files:
                for f in files:
                    if self.scope and not self.scope.matches(f.name):
                        continue
                    try:
                        items.append(_entry(root, f.name, f.stat(follow_symlinks=False)))
                    except FileNotFoundError:
                        continue  # Raced an unlink.
        else:
            # 'l' updates existing rows only. Don't bring back rows hidden with 'k'.
            for entry in self.entries[2:]:
                if entry.name not in names:
                    items.append(entry)
                    continue
                try:
                    items.append(_entry(root, entry.name, (root / entry.name).lstat()))
                except FileNotFoundError:
                    continue
        items.sort(key=lambda item: item.name)
        if self.by_time:
            items.sort(key=lambda item: -item.stamp[4])
        old = {entry.name: entry.stamp for entry in self.entries if entry.name in self.marks}
        self.marks = {item.name: self.marks[item.name] for item in items
                      if old.get(item.name) == item.stamp}
        self.history.clear()
        self.entries = dots + items

    def index(self, point: int) -> int:
        return bisect_right(self.starts, point) - 1

    def move(self, api, row: int):
        row = min(max(0, row), len(self.positions) - 1)
        api.point = self.positions[row]
        self.focus = self.entries[row].name

    def seek(self, api, row, count, *, marked):
        if not count:
            return self.move(api, row)
        start, stop, step = (0, len(self.entries), 1) if count > 0 else (len(self.entries) - 1, -1, -1)
        # On wrap Emacs retries the original count from the opposite end.
        for wrapped in (False, True) if marked else (False,):
            needed = abs(count)
            for i in range(start if wrapped else row + step, stop, step):
                entry = self.entries[i]
                matches = entry.name in self.marks if marked else stat.S_ISDIR(entry.mode)
                if not matches:
                    continue
                needed -= 1
                if not needed:
                    self.move(api, i)
                    if wrapped:
                        api.status("Wraparound for marked file")
                    return
        api.status("No more marked files" if marked else "No more subdirectories")

    def render(self, api, row: int, focus: str | None = None):
        suffix = self.scope.label() if self.scope else ""
        lines = [f"  {display(str(self.directory))}:{suffix}",
                 f"  {len(self.entries) - 2} entries  {'-alt' if self.by_time else '-al'}"]
        length = sum(len(line.encode()) + 1 for line in lines)
        starts, positions = [], []
        for index, item in enumerate(self.entries):
            if item.name == focus:
                row = index
            prefix = self.marks.get(item.name, " ") + " "
            if not self.hide_details:
                prefix += item.details
            starts.append(length)
            positions.append(length + len(prefix.encode()))
            line = prefix + item.label
            lines.append(line)
            length += len(line.encode()) + 1
        # Another window may be pointing at a different entry in this listing.
        # Track it by name even when a refresh changes the order or row width.
        names = tuple(item.name for item in self.entries)
        points = None
        if self._rendered_names and api.buffer["window_count"] > 1:
            offsets = dict(zip(names, positions))
            points = (0, 0) + tuple(offsets.get(name, positions[min(i, len(positions) - 1)])
                                    for i, name in enumerate(self._rendered_names))
        api.log(self.name, "\n".join(lines), directory=self.directory, line_points=points)
        self._rendered_names = names
        if api.buffer["name"] != self.name:
            api.run_command("switch-to-buffer", self.name)
        if api.buffer["mode"] != "dired-mode":
            api.set_mode("dired-mode", "dired", 0)
        self.revision = api.buffer["revision"]
        self.starts, self.positions = starts, positions
        self.move(api, row)

    def mark(self, api, changes, row):
        undo = {}
        for entry, value in changes:
            if not entry.ordinary:
                continue
            name = entry.name
            old = self.marks.get(name)
            if old != value:
                undo[name] = old
                if value:
                    self.marks[name] = value
                else:
                    self.marks.pop(name, None)
        if undo:
            self.history.append((undo, self.index(api.point), ()))
            del self.history[:-64]
            self.render(api, row)
        else:
            self.move(api, row)

    def hide(self, api, selected, row):
        names = {e.name for e in selected}
        hidden = [(i, e) for i, e in enumerate(self.entries) if e.name in names]
        undo = {name: self.marks.pop(name, None) for name in names}
        self.history.append((undo, row, hidden))
        del self.history[:-64]
        self.entries = [e for e in self.entries if e.name not in names]
        self.render(api, row - sum(i < row for i, _ in hidden))
        api.status(f"Removed {len(hidden)} lines from listing. Press g to reread")

    def undo(self, api):
        if not self.history:
            return api.status("No earlier mark changes")
        changes, row, hidden = self.history.pop()
        if hidden:
            restored = dict(hidden)
            remaining = iter(self.entries)
            self.entries = [restored[i] if i in restored else next(remaining)
                            for i in range(len(self.entries) + len(hidden))]
        for name, old in changes.items():
            if old:
                self.marks[name] = old
            else:
                self.marks.pop(name, None)
        self.render(api, row)
