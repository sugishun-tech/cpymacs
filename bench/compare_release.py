#!/usr/bin/env python3
"""Compare native workloads with identical harnesses and compiler flags.

Usage: python bench/compare_release.py OLD_SOURCE CURRENT_SOURCE --runs 7
Both source trees must already have a CMake Release build in build/.
Requires cc, pkg-config and python3-config from the embedding Python toolchain.
All timings exclude process startup. TUI timings exclude snapshot construction,
backend processing, terminal emulation and display latency.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import shlex
import statistics
import subprocess
import tempfile


def flags(*command):
    return shlex.split(subprocess.check_output(command, text=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--runs', type=int, default=7)
    args = parser.parse_args()
    if not 1 <= args.runs <= 20:
        parser.error('--runs must be between 1 and 20')
    trees = {'before': args.before.resolve(), 'after': args.after.resolve()}
    harness = Path(__file__).resolve().parent
    compiler = os.environ.get('CC', 'cc')
    options = ['-O3', '-DNDEBUG', '-flto', '-std=c11']
    jsonflags = flags('pkg-config', '--cflags', '--libs', 'json-c')
    pythonflags = flags('python3-config', '--embed', '--ldflags')
    workloads = {
        'search_syntax': ('bench_search_syntax.c', []),
        'backend': ('bench_backend.c', []),
        'text': ('bench_text.c', ['64', '20000']),
        'motion': ('bench_motion.c', []),
        'tui': ('bench_tui.c', []),
        'tui_syntax': ('bench_tui.c', ['--syntax']),
        'open': ('bench_open.c', []),
    }
    output = {
        'schema': 2,
        'environment': platform.platform(),
        'compiler': subprocess.check_output([compiler, '--version'], text=True).splitlines()[0],
        'flags': options,
        'runs_per_version': args.runs,
        'execution_order': 'Alternating before/after and after/before within each workload',
        'conditions': [
            'Each version uses its own headers and implementation with the same current harness.',
            'Native search: 8 MiB, 12 searches; cold syntax: 100,000 Python lines, 3 jumps.',
            'TUI: 3,000 frames at 50x160; a distinct snapshot object on every frame.',
            'TUI deep-copy and release time are excluded; output is written to /dev/null.',
            'Motion: 1 MiB ASCII word, 12 forward/back pairs; 100,000-character moves, 24 pairs.',
            'Open: one 64 MiB ASCII file, reading plus indexing, no plugins/snapshots; warm filesystem cache.',
            'Open peak_rss_kib measures the whole process, not just the text allocation.',
            'Storage, native backend and TUI painting are separate workloads.',
            'No general editor speedup or GNU Emacs comparison is implied.',
        ],
        'results': {},
    }
    with tempfile.TemporaryDirectory(prefix='cpymacs-native-compare-') as temporary:
        fixture = Path(temporary) / 'open-64m.txt'
        with fixture.open('wb') as stream:
            block = b'a' * (1024 * 1024)
            for _ in range(64):
                stream.write(block)
        workloads['open'][1].append(str(fixture))
        executables = {}
        for name, (source, _) in workloads.items():
            for label, tree in trees.items():
                target = Path(temporary) / f'{name}-{label}'
                command = [compiler, *options, '-I', str(tree / 'include')]
                if name.startswith('tui'):
                    command += [f'-DCPYMACS_TUI_SOURCE="{tree / "src/tui.c"}"',
                                str(harness / source),
                                *[str(tree / 'src' / p) for p in ('term_style.c', 'transport.c', 'text.c')],
                                *jsonflags, '-lm']
                elif name == 'text':
                    command += [str(harness / source), str(tree / 'src/text.c')]
                else:
                    command += [str(harness / source),
                                *[str(tree / 'build' / p) for p in
                                  ('libcpymacs_core.a', 'libcpymacs_text.a', 'libcpymacs_transport.a')],
                                *jsonflags, *pythonflags, '-lm']
                subprocess.run([*command, '-o', str(target)], check=True)
                executables[name, label] = target
        for name, (_, arguments) in workloads.items():
            samples = {label: [] for label in trees}
            for run in range(args.runs):
                order = list(trees) if run % 2 == 0 else list(reversed(trees))
                for label in order:
                    result = subprocess.run([str(executables[name, label]), *arguments],
                                            stdout=subprocess.DEVNULL if name.startswith('tui') else subprocess.PIPE,
                                            stderr=subprocess.PIPE, text=True, check=True, timeout=30)
                    samples[label].append(json.loads(result.stderr if name.startswith('tui') else result.stdout))
            metrics = [key for key in samples['before'][0]
                       if key.endswith(('_ms', '_seconds', '_microseconds', '_per_character'))
                       or key in ('seconds', 'peak_rss_kib')]
            medians = {}
            for key in metrics:
                before, after = (statistics.median(sample[key] for sample in samples[label])
                                 for label in trees)
                ratio = 'ratio' if key == 'peak_rss_kib' else 'speedup'
                medians[key] = {'before': before, 'after': after, ratio: before / after}
            output['results'][name] = {'medians': medians, 'samples': samples}
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
