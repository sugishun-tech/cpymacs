#!/usr/bin/env python3
"""Measure search highlighting through JSON-line snapshots, excluding painting.

Usage: python bench/measure_search_ui.py BUILD_DIRECTORY --samples 3
The visible text and query are identical in 1 MiB and 64 MiB documents. This
checks the size dependence of repaint work after the initial search is complete.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
import time


def measure(binary, path, iterations):
    with subprocess.Popen([str(binary), '--batch', '--no-python', '--no-user-config', str(path)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        def request(op, **fields):
            process.stdin.write((json.dumps({'op': op, **fields}) + '\n').encode())
            process.stdin.flush()
            result = json.loads(process.stdout.readline())
            if not result['ok']:
                raise RuntimeError(result)
            return result['state']
        request('snapshot', rows=40, cols=120)
        request('command', name='isearch-forward', argument='needle')
        durations = []
        for _ in range(iterations):
            start = time.perf_counter_ns()
            state = request('snapshot')
            durations.append((time.perf_counter_ns() - start) / 1e6)
        assert state['search']['active'] and state['search']['match_start'] == 0
        assert state['panes'][0]['lines'][0]['spans'][0] == [0, 6, 21]
        process.stdin.close()
        if process.wait(timeout=10):
            raise RuntimeError(process.stderr.read().decode())
    return {'median_ms': statistics.median(durations),
            'p95_ms': sorted(durations)[int(len(durations) * .95)],
            'iterations': iterations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('--samples', type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20:
        parser.error('--samples must be between 1 and 20')
    binary = (args.build / 'cpymacs').resolve()
    result = {'conditions': '40x120; same visible text and query; 300 warm snapshots per run; includes IPC and Python JSON decoding; excludes GUI/TUI paint',
              'runs_per_size': args.samples, 'results': {}}
    with tempfile.TemporaryDirectory(prefix='cpymacs-search-paint-') as temporary:
        line = b'needle alpha beta gamma delta epsilon needle\n'
        paths = {}
        for mib in (1, 64):
            path = Path(temporary) / f'{mib}.txt'
            path.write_bytes((line * ((mib*1024*1024 + len(line)-1)//len(line)))[:mib*1024*1024])
            paths[mib] = path
        samples = {mib: [] for mib in paths}
        for repetition in range(args.samples):
            for mib in (list(paths) if repetition % 2 == 0 else list(reversed(paths))):
                samples[mib].append(measure(binary, paths[mib], 300))
        for mib, values in samples.items():
            result['results'][f'{mib}_MiB'] = {'runs': values,
                'median_ms': statistics.median(item['median_ms'] for item in values)}
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
