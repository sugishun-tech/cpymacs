#!/usr/bin/env python3
"""List cpymacs checkpoints or verify/extract one to a new private file.

Never writes to the recorded original path. No third-party Python packages.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

MAGIC = b'CPYMACS-RECOVERY-1\n'


def default_directory() -> Path:
    override = os.environ.get('CPYMACS_RECOVERY_DIR')
    if override:
        return Path(override)
    state = os.environ.get('XDG_STATE_HOME')
    if state:
        return Path(state) / 'cpymacs' / 'recovery'
    home = os.environ.get('HOME')
    if not home:
        raise ValueError('HOME or XDG_STATE_HOME is required')
    return Path(home) / '.local' / 'state' / 'cpymacs' / 'recovery'


def private_directory(path: Path) -> None:
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('checkpoint directory must be an absolute path without ..')
    current = Path(path.anchor)
    for component in path.parts[1:]:
        current /= component
        info = current.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError('checkpoint directory components must be directories, never symlinks')
    info = path.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        raise ValueError('checkpoint directory must be owned by the current user with mode 0700')


def open_snapshot(path: Path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode):
        os.close(descriptor)
        raise ValueError('checkpoint must be a regular file')
    return os.fdopen(descriptor, 'rb')


def metadata_fields(pairs):
    # Version 1 is a flat record. Validate every label before returning it
    # in --list, including escaped lone surrogates accepted by json.loads.
    result = {}
    for key, value in pairs:
        if key in result or type(value) not in (str, int, bool, type(None)):
            raise ValueError('invalid recovery metadata field')
        for text in (key, value):
            if isinstance(text, str):
                if '\x00' in text:
                    raise ValueError('NUL in recovery metadata')
                text.encode('utf-8')
        result[key] = value
    return result


def inspect_snapshot(stream):
    before = os.fstat(stream.fileno())
    if stream.readline(len(MAGIC) + 1) != MAGIC:
        raise ValueError('unsupported recovery checkpoint format')
    header = stream.readline(65537)
    if len(header) > 65536 or not header.endswith(b'\n'):
        raise ValueError('checkpoint header is oversized or incomplete')
    try:
        metadata = json.loads(header.decode('utf-8'), object_pairs_hook=metadata_fields)
    except RecursionError as error:
        raise ValueError('invalid recovery metadata nesting') from error
    if not isinstance(metadata, dict) or type(metadata.get('format')) is not int or metadata['format'] != 1:
        raise ValueError('invalid recovery metadata')
    size = metadata.get('bytes')
    digest = metadata.get('sha256')
    if type(size) is not int or size < 0 or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
        raise ValueError('invalid recovery size or SHA-256')
    if metadata.get('path') is not None and not isinstance(metadata['path'], str):
        raise ValueError('invalid original path')
    offset = stream.tell()
    if before.st_size - offset != size:
        raise ValueError('checkpoint length does not match its metadata')
    computed = hashlib.sha256()
    count = 0
    for block in iter(lambda: stream.read(65536), b''):
        computed.update(block)
        count += len(block)
    after = os.fstat(stream.fileno())
    if count != size or computed.hexdigest() != digest:
        raise ValueError('checkpoint SHA-256 verification failed')
    if (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
        raise ValueError('checkpoint changed while it was verified')
    return metadata, offset


def extract(path: Path, output: Path) -> dict:
    with open_snapshot(path) as stream:
        metadata, offset = inspect_snapshot(stream)
        original = metadata.get('path')
        if original and output.resolve() == Path(original).resolve():
            raise ValueError('choose a new output path; extraction never writes the recorded original')
        descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        identity = os.fstat(descriptor)
        try:
            stream.seek(offset)
            computed = hashlib.sha256()
            count = 0
            with os.fdopen(descriptor, 'wb') as target:
                os.fchmod(target.fileno(), 0o600)
                for block in iter(lambda: stream.read(65536), b''):
                    target.write(block)
                    computed.update(block)
                    count += len(block)
                if count != metadata['bytes'] or computed.hexdigest() != metadata['sha256']:
                    raise ValueError('checkpoint changed during extraction')
                target.flush()
                os.fsync(target.fileno())
            directory = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except BaseException:
            try:
                current = output.lstat()
                if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                    output.unlink()
            except FileNotFoundError:
                pass
            raise
    return metadata


def print_json(data, **options):
    # Keep Unicode filenames readable while escaping arbitrary filesystem
    # bytes represented by Python as surrogate escapes.
    text = json.dumps(data, ensure_ascii=False, **options)
    print(text.encode('utf-8', 'backslashreplace').decode('utf-8'))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument('--list', action='store_true', help='verify and list available checkpoints as JSON')
    operation.add_argument('--extract', type=Path, metavar='SNAPSHOT', help='verify a checkpoint and copy its exact file bytes')
    parser.add_argument('--directory', type=Path, help='checkpoint directory (default: XDG state directory)')
    parser.add_argument('--output', type=Path, help='new destination for --extract; existing files are refused')
    args = parser.parse_args(argv)
    try:
        if args.list:
            if args.output:
                parser.error('--output requires --extract')
            directory = args.directory or default_directory()
            if not directory.exists():
                print('[]')
                return 0
            private_directory(directory)
            records = []
            damaged = False
            for path in sorted(directory.glob('session-*.cpr')):
                try:
                    with open_snapshot(path) as stream:
                        metadata, _ = inspect_snapshot(stream)
                    records.append({**metadata, 'snapshot': str(path), 'verified': True})
                except (ValueError, OSError, UnicodeError) as error:
                    records.append({'snapshot': str(path), 'verified': False, 'error': str(error)})
                    damaged = True
            print_json(records, indent=2)
            return 1 if damaged else 0
        if args.output is None:
            parser.error('--extract requires --output NEW_FILE')
        metadata = extract(args.extract, args.output)
        print_json({'output': str(args.output), 'bytes': metadata['bytes'], 'sha256': metadata['sha256']})
        return 0
    except (ValueError, OSError, UnicodeError) as error:
        print(f'cpymacs recovery: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
