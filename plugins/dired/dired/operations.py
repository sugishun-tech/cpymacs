"""Local Dired actions. Callers select entries, check identities and ask for consent."""
from __future__ import annotations

import errno
import os
from pathlib import Path
import shutil
import stat
import tempfile


def identity(st: os.stat_result) -> tuple[int, ...]:
    """Fingerprint a directory entry using lstat, including dangling symlinks."""
    return (st.st_dev, st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _mode(path: Path) -> int:
    if not path.name or path.name == "..":
        raise ValueError(f"Cannot operate on a directory root, . or ..: {path}")
    return path.lstat().st_mode


def _target(source: Path, destination: Path) -> Path:
    target = destination / source.name if destination.is_dir() else destination
    if "\0" in str(target):
        raise ValueError("Invalid destination")
    # A dangling symlink occupies its name too.
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, "Destination already exists", str(target))
    return target


def _rename(source: Path, target: Path) -> None:
    # Linux rename(2) may replace a file created after the preflight check.
    # Fail closed on unsupported filesystems and across devices.
    import ctypes

    try:
        rename = ctypes.CDLL(None, use_errno=True).renameat2
    except AttributeError:
        raise OSError(errno.ENOSYS, "renameat2 unavailable") from None
    at_fdcwd, noreplace = -100, 1
    if rename(at_fdcwd, os.fsencode(source), at_fdcwd, os.fsencode(target), noreplace):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(source), None, str(target))


def _copy_file(source: str | Path, target: str | Path) -> None:
    # copytree calls this for special files too. Never read from a pipe or device.
    before = os.lstat(source)
    if not stat.S_ISREG(before.st_mode):
        raise OSError(errno.EINVAL, "Cannot copy a special file", str(source))

    def open_source(name, flags):
        return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK)

    with open(source, "rb", opener=open_source) as src, open(target, "xb") as dst:
        if identity(os.fstat(src.fileno())) != identity(before):
            raise OSError(errno.ESTALE, "Source changed before copying", str(source))
        shutil.copyfileobj(src, dst)
        if identity(os.fstat(src.fileno())) != identity(before):
            raise OSError(errno.ESTALE, "Source changed while copying", str(source))
        os.fchmod(dst.fileno(), before.st_mode & 0o777)
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))


def _copy(source: Path, target: Path) -> None:
    # Publish only complete copies. A failed tree copy leaves no partial target.
    with tempfile.TemporaryDirectory(dir=target.parent) as stage:
        staged = Path(stage) / "copy"
        mode = source.lstat().st_mode
        if stat.S_ISLNK(mode):
            staged.symlink_to(os.readlink(source))
        elif stat.S_ISDIR(mode):
            shutil.copytree(source, staged, symlinks=True, copy_function=_copy_file)
        else:
            _copy_file(source, staged)
        _rename(staged, target)


def transfer(sources: list[Path], destination: Path, *, move: bool) -> list[Path]:
    """Check the whole selection first, then publish each entry without replacing."""
    if not sources:
        raise ValueError("No entries selected")
    if len(sources) > 1 and not destination.is_dir():
        raise ValueError("Multiple entries require an existing destination directory")
    targets = [_target(path, destination) for path in sources]
    if len(set(targets)) != len(targets):
        raise ValueError("Several entries have the same destination")
    parent = targets[0].parent.resolve(strict=True)
    for path in sources:
        if stat.S_ISDIR(_mode(path)) and parent.is_relative_to(path.resolve(strict=True)):
            raise ValueError(f"Destination is inside {path}")
    for count, (source, target) in enumerate(zip(sources, targets)):
        try:
            if move:
                _rename(source, target)
            else:
                _copy(source, target)
        except OSError as exc:
            if not count:
                raise
            raise OSError(f"Transferred {count} of {len(sources)} entries: {exc}") from exc
    return targets


def delete(sources: list[Path], *, recursive: bool = False) -> None:
    """Remove links themselves. Require explicit permission for nonempty trees."""
    directories = {p for p in sources if stat.S_ISDIR(_mode(p))}
    if not recursive:
        for path in directories:
            if next(path.iterdir(), None) is not None:
                raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))
    for count, path in enumerate(sources):
        try:
            if path not in directories:
                path.unlink()
            elif recursive:
                shutil.rmtree(path)
            else:
                path.rmdir()
        except OSError as exc:
            if not count:
                raise
            raise OSError(f"Deleted {count} of {len(sources)} entries: {exc}") from exc


def mkdir(path: Path) -> None:
    path.mkdir()


def link(source: Path, target: Path, *, symbolic: bool) -> None:
    _mode(source)
    target = _target(source, target)
    if symbolic:
        target.symlink_to(source.absolute())
    else:
        os.link(source, target, follow_symlinks=False)
