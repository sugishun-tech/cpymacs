#!/usr/bin/env python3
"""Alternate two Release builds through the same edit + snapshot workload.

Usage: python bench/compare_protocol.py BASELINE_BUILD CURRENT_BUILD
Includes pipe IPC, native editing, snapshot generation and Python driver JSON;
excludes terminal/X11 painting. Both versions use the same default mode plugins.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import platform
import statistics
import tempfile

from measure import protocol_benchmark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("current", type=Path)
    parser.add_argument("--samples", type=int, default=3)
    args = parser.parse_args()
    if not 1 <= args.samples <= 20:
        parser.error("--samples must be between 1 and 20")
    builds = {"before": args.baseline.resolve(), "after": args.current.resolve()}
    output = {"environment": platform.platform(), "samples": args.samples,
              "conditions": "40x120 viewport; 300 key requests per run; same host and inputs", "results": {}}
    with tempfile.TemporaryDirectory(prefix="cpymacs-protocol-bench-") as directory:
        for mib in (1, 64):
            runs = {label: [] for label in builds}
            for repetition in range(args.samples):
                order = list(builds) if repetition % 2 == 0 else list(reversed(builds))
                for label in order:
                    runs[label].append(protocol_benchmark(builds[label] / "cpymacs", Path(directory), mib))
            names = ("median_key_roundtrip_ms", "p95_key_roundtrip_ms", "open_seconds_excluding_startup")
            medians = {name: {label: statistics.median(run[name] for run in values)
                              for label, values in runs.items()} for name in names}
            for values in medians.values():
                values["speedup"] = values["before"] / values["after"]
            output["results"][f"{mib}_MiB"] = {"runs": runs, "medians": medians}
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
