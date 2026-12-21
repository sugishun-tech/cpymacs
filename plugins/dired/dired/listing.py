"""Dired's display model. Never recover filenames by parsing rendered text."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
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
    def __init__(self, directory: Path, name: str):
        self.directory, self.name = directory, name
        self.entries: list[Entry] = []
        self.marks: dict[str, str] = {}
        self.history = []
        self.starts: list[int] = []
        self.positions: list[int] = []
        self.by_time = self.hide_details = False
        self.previous = None
        self.close_window = False
        self.revision = -1

    def read(self):
        """Only replace a live listing after a successful scan."""
        root = self.directory
        dots = [_entry(root, name, (root / name).lstat()) for name in (".", "..")]
        items = []
        with os.scandir(root) as files:
            for f in files:
                try:
                    items.append(_entry(root, f.name, f.stat(follow_symlinks=False)))
                except FileNotFoundError:
                    continue  # Raced an unlink.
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
        api.point = self.positions[min(max(0, row), len(self.positions) - 1)]

    def render(self, api, row: int, focus: str | None = None):
        lines = [f"  {display(str(self.directory))}:",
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
        api.log(self.name, "\n".join(lines), directory=self.directory)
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
            self.history.append((undo, self.index(api.point)))
            del self.history[:-64]
            self.render(api, row)
        else:
            self.move(api, row)

    def undo(self, api):
        if not self.history:
            return api.status("No earlier mark changes")
        changes, row = self.history.pop()
        for name, old in changes.items():
            if old:
                self.marks[name] = old
            else:
                self.marks.pop(name, None)
        self.render(api, row)
