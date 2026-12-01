#!/usr/bin/env python3
"""Compare native file-open and warmed viewport benchmarks between two builds.

Compile both releases with the same Release/LTO flags and compile the identical
bench_viewport.c harness against each release's own headers and libraries.
Python/plugin startup is excluded by the native benchmark timers. Supply any
required loader environment (for example LD_LIBRARY_PATH) when invoking this
script; it does not change the selected Python runtime or build configuration.
"""
from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
import statistics
import subprocess
import tempfile

FIXTURE_BYTES = 32 * 1024 * 1024
FIXTURE_LINE = b"    value = sorted(values) if values else []\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before-build", type=Path, required=True)
    parser.add_argument("--after-build", type=Path, required=True)
    parser.add_argument("--before-python", type=Path, required=True)
    parser.add_argument("--after-python", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    result = {
        "platform": platform.platform(),
        "repeats": args.repeats,
        "method": "One warm-up per executable; alternate before/after order on successive repetitions; report medians. File-system page cache is warm.",
        "fixture": {
            "bytes": FIXTURE_BYTES,
            "encoding": "ASCII (valid UTF-8), LF only, no BOM",
            "line": FIXTURE_LINE.decode(),
            "construction": "Repeat line enough times, truncate to exactly bytes; no extra final newline is added.",
        },
        "workloads": {},
    }
    with tempfile.TemporaryDirectory(prefix="cpymacs-perf-") as directory:
        fixture = Path(directory) / "input.py"
        fixture.write_bytes((FIXTURE_LINE * ((FIXTURE_BYTES + len(FIXTURE_LINE) - 1) // len(FIXTURE_LINE)))[:FIXTURE_BYTES])
        commands = {
            "lf_open_32m": {
                "before": [args.before_build / "bench_open", fixture],
                "after": [args.after_build / "bench_open", fixture],
            },
            "python_viewport": {
                "before": [args.before_build / "bench_viewport", args.before_python],
                "after": [args.after_build / "bench_viewport", args.after_python],
            },
        }
        for workload, variants in commands.items():
            samples = {"before": [], "after": []}
            for argv in variants.values():
                subprocess.run(argv, check=True, stdout=subprocess.DEVNULL)
            for repeat in range(args.repeats):
                order = ("before", "after") if repeat % 2 == 0 else ("after", "before")
                for name in order:
                    samples[name].append(json.loads(subprocess.check_output(variants[name])))
            metric = "open_ms" if workload == "lf_open_32m" else "viewport_ms"
            before = statistics.median(sample[metric] for sample in samples["before"])
            after = statistics.median(sample[metric] for sample in samples["after"])
            result["workloads"][workload] = {
                "metric": metric,
                "before_median_ms": before,
                "after_median_ms": after,
                "speedup": before / after,
                "reduction_percent": 100 * (1 - after / before),
                "samples": samples,
            }
    args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
