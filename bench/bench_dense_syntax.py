#!/usr/bin/env python3
"""Compare a long Python line with many tokens against a short control line.

Use identical Release builds. This measures a full batch request through the
snapshot response, including pipe transport, but excludes Python JSON decoding,
editor startup and setup. Output must match on every corresponding request.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import tempfile
from time import perf_counter_ns


def measure(binary, count, repetitions, home):
    env = dict(os.environ, HOME=home, LC_ALL='C.UTF-8', CPYMACS_RECOVERY='0')
    command = [str(binary.resolve()), '--batch', '--fast', '--no-user-config']
    digest = hashlib.sha256()
    with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        def request(op, **fields):
            payload = json.dumps(dict(op=op, **fields)).encode() + b'\n'
            start = perf_counter_ns()
            proc.stdin.write(payload)
            proc.stdin.flush()
            line = proc.stdout.readline()
            elapsed = perf_counter_ns() - start
            result = json.loads(line)
            if not result['ok']:
                raise ValueError(result)
            if 'state' in result:
                digest.update(line)
            return elapsed / 1000

        request('hello', rows=24, cols=100, no_snapshot=True)
        request('set_text', text='1, ' * count + 'None\n', no_snapshot=True)
        request('command', name='python-mode', no_snapshot=True)
        first = request('point', byte=0)
        times = [request('point', byte=(count * 3 if i % 2 == 0 else 0))
                 for i in range(repetitions)]
        # Linux records maximum resident memory per process in KiB.
        status = Path(f'/proc/{proc.pid}/status').read_text().splitlines()
        peak = next(int(s.split()[1]) for s in status if s.startswith('VmHWM:'))
        proc.stdin.close()
        if proc.wait(timeout=10):
            raise RuntimeError('editor failed')
    return dict(first_us=first, subsequent_us=times, median_us=median(times),
                peak_kib=peak, snapshots_sha256=digest.hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--repetitions', type=int, default=20)
    parser.add_argument('--rounds', type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 1 or args.repetitions < 1:
        parser.error('rounds and repetitions must be positive')
    result = dict(system=platform.platform(), mode='fast', geometry='100x24',
                  repetitions=args.repetitions, rounds=args.rounds, cases=[])
    with tempfile.TemporaryDirectory() as home:
        for count in (100, 80000):
            runs = []
            for index in range(args.rounds):
                order = ['baseline', 'candidate']
                if index % 2:
                    order.reverse()
                run = {key: measure(getattr(args, key), count, args.repetitions, home)
                       for key in order}
                if run['baseline']['snapshots_sha256'] != run['candidate']['snapshots_sha256']:
                    raise ValueError('snapshot responses differ')
                runs.append(run)
            result['cases'].append(dict(repeated_tokens=count, runs=runs))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
