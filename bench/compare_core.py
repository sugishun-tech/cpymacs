#!/usr/bin/env python3
"""Compare the same editor workloads against two built source trees.

Usage: python bench/compare_core.py BASELINE_BUILD CURRENT_BUILD
Prints measured JSON; no claim about other editors or different hardware.
Both binaries run without Python plugins, over local JSON-line pipes. Rendering
snapshots are included for navigation; actual terminal/X11 painting is excluded.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import time


class Backend:
    def __init__(self, binary: Path, path: Path | None = None):
        self.errors = tempfile.TemporaryFile()
        command = [str(binary), '--batch', '--no-python', '--no-user-config']
        if path is not None:
            command.append(str(path))
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.errors)
        self.state = None
        self.request('hello', rows=40, cols=120)

    def request(self, operation: str, **fields):
        self.process.stdin.write(json.dumps({'op': operation, **fields}).encode() + b'\n')
        self.process.stdin.flush()
        response = json.loads(self.process.stdout.readline())
        if not response['ok']:
            raise RuntimeError(response)
        if 'state' in response:
            self.state = response['state']
        return response

    @property
    def pane(self):
        return next(pane for pane in self.state['panes'] if pane['active'])

    def close(self):
        self.process.stdin.close()
        code = self.process.wait(timeout=10)
        self.process.stdout.close()
        self.errors.seek(0)
        errors = self.errors.read().decode(errors='replace')
        self.errors.close()
        if code:
            raise RuntimeError(f'Backend exited {code}: {errors}')


def workload(binary: Path, path: Path, name: str, operations: int, line_size: int):
    backend = Backend(binary, None if name == 'repeated_newline' else path)
    samples = []
    try:
        if name == 'repeated_newline':
            begin = time.perf_counter_ns()
            backend.request('command', name='newline', count=20000, no_snapshot=True)
            samples.append((time.perf_counter_ns() - begin) / 1e6)
            backend.request('snapshot')
            assert backend.pane['size'] == 20000
        else:
            size = path.stat().st_size
            backend.request('point', byte=size)
            if name == 'backward_search':
                backend.request('key', key='C-r')
                backend.request('insert', text='NEEDLE')
                key = 'C-r'
            else:
                key = 'C-b' if name == 'long_line_left' else 'DEL'
            for _ in range(operations):
                begin = time.perf_counter_ns()
                backend.request('key', key=key)
                samples.append((time.perf_counter_ns() - begin) / 1e6)
            if name == 'backward_search':
                assert backend.pane['point'] == size - (operations + 1) * line_size + 9
            else:
                assert backend.pane['point'] == size - operations
                if name == 'long_line_backspace':
                    assert backend.pane['size'] == size - operations
        return {'median_ms': statistics.median(samples),
                'total_ms': sum(samples), 'operations': len(samples)}
    finally:
        backend.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('current', type=Path)
    parser.add_argument('--samples', type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20:
        parser.error('--samples must be between 1 and 20')
    builds = {'baseline': args.baseline.resolve(), 'current': args.current.resolve()}
    results = {}
    with tempfile.TemporaryDirectory(prefix='cpymacs-compare-') as temporary:
        directory = Path(temporary)
        long_line = directory / 'long-line.txt'
        long_line.write_bytes(b'a' * (4 * 1024 * 1024))
        search = directory / 'search.txt'
        line = b'abcdefgh NEEDLE ijklmnop\n'
        search.write_bytes(line * (16 * 1024 * 1024 // len(line)))
        workloads = [('long_line_left', long_line, 120),
                     ('long_line_backspace', long_line, 120),
                     ('backward_search', search, 40),
                     ('repeated_newline', long_line, 1)]
        # Alternate versions within each repetition to reduce systematic drift.
        for name, path, operations in workloads:
            runs = {label: [] for label in builds}
            for repetition in range(args.samples):
                order = list(builds) if repetition % 2 == 0 else list(reversed(builds))
                for label in order:
                    runs[label].append(workload(builds[label] / 'cpymacs', path,
                                                name, operations, len(line)))
            medians = {label: statistics.median(run['median_ms'] for run in values)
                       for label, values in runs.items()}
            results[name] = {'runs': runs, 'median_ms': medians,
                             'speedup': medians['baseline'] / medians['current']}
    print(json.dumps({'schema': 1, 'environment': platform.platform(),
                      'repetitions': args.samples, 'results': results,
                      'limitations': [
                          'Warm local process pipes; timings depend on this machine.',
                          '4 MiB long line; 16 MiB backward-search file.',
                          'No Python plugins, network latency or terminal/X11 painting.',
                          'Navigation includes 40x120 snapshots and driver JSON overhead.',
                          'Repeated-newline timing inserts 20,000 LF bytes in one command.',
                          'No comparison with GNU Emacs or other editors.']}, indent=2))


if __name__ == '__main__':
    main()
