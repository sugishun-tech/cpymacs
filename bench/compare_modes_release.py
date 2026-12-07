#!/usr/bin/env python3
"""Compare previous 0.2.9, revised fast mode and revised safety mode.

Uses immutable copies of existing Release binaries. Native timers exclude
startup; protocol timers exclude startup/fixtures and include round-trip IPC.
All save measurements keep file/directory fsync enabled. Recovery overhead is
measured separately, outside the save comparison.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile

from compare_safety_release import (
    fixture, native, numbers, protocol_keys, recovery_edit, saves, unicode_paste,
)


def summarize(samples):
    keys = numbers(next(iter(samples.values()))[0])
    medians = {key: {label: statistics.median(numbers(sample)[key] for sample in values)
                     for label, values in samples.items()} for key in keys}
    return {"medians": medians, "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="Previous 0.2.9 Release build directory")
    parser.add_argument("after", type=Path, help="Revised 0.2.9 Release build directory")
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 3 <= args.runs <= 20:
        parser.error("runs must be between 3 and 20")
    labels = ("previous_0_2_9", "fast", "safety")
    report = {
        "schema": 1, "version": "0.2.9", "benchmark": "Startup policy and performance revision",
        "environment": {"platform": platform.platform(), "python": platform.python_version(),
                        "cpu_count": os.cpu_count()},
        "runs_per_variant": args.runs,
        "conditions": [
            "Previous 0.2.9 always enables save guards; revised binary uses CPYMACS_MODE=fast or safety.",
            "Copies of Release/LTO executables are fixed for the duration and identified by SHA-256.",
            "Order rotates among three variants and reverses on alternating repetitions.",
            "Native key dispatch: 100,000 keys, no Python, IPC, display, save or recovery.",
            "Native open: 16 MiB ASCII, internal timer includes read/UTF-8/index and mode-dependent checks.",
            "Protocol: no Python/config/snapshots; startup, file fixtures and result verification excluded.",
            "Paste: 32 requests of 64 KiB Unicode, raw UTF-8 and escaped JSON measured separately.",
            "Save: 1 MiB and 16 MiB; warmup followed by three modified and three saved-state saves per run.",
            "CPYMACS_RECOVERY=0 in the main comparison. All remaining mode-specific save work is enabled.",
            "File and directory fsync remain enabled in every mode. Host uses a warm-cache temporary filesystem.",
            "Recovery subsection compares revised safety mode with recovery off/on; first dirty request includes checkpoint creation.",
            "Small timing differences do not establish a universal improvement; SSH/display/storage latency is not modeled.",
        ],
        "executables": {}, "results": {},
    }
    with tempfile.TemporaryDirectory(prefix="cpymacs-mode-compare-") as temporary:
        root = Path(temporary)
        binaries = {}
        environments = {}
        for label in labels:
            tree = args.before.resolve() if label == labels[0] else args.after.resolve()
            mode = "safety" if label == labels[0] else label
            environments[label] = dict(os.environ, CPYMACS_MODE=mode, CPYMACS_RECOVERY="0",
                                       CPYMACS_RECOVERY_DIR=str(root / "disabled-recovery"),
                                       XDG_STATE_HOME=str(root / "state"), LC_ALL="C.UTF-8")
            report["executables"][label] = {}
            for name in ("cpymacs", "bench_keys", "bench_open"):
                target = root / f"{label}-{name}"
                shutil.copy2(tree / name, target)
                binaries[label, name] = target
                report["executables"][label][name] = {
                    "source": str(tree / name), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
            report["executables"][label]["version"] = subprocess.check_output(
                [str(binaries[label, "cpymacs"]), "--version"], text=True,
                env=environments[label]).strip()
        open_file = root / "open.txt"
        fixture(open_file, 16 * 1024 * 1024)
        open_file.read_bytes()
        workloads = [
            ("native_keys", lambda label, run: native(binaries[label, "bench_keys"], [], environments[label])),
            ("native_open_16m", lambda label, run: native(binaries[label, "bench_open"], [str(open_file)], environments[label])),
            ("protocol_ascii_keys", lambda label, run: protocol_keys(binaries[label, "cpymacs"], environments[label])),
            ("protocol_unicode_raw", lambda label, run: unicode_paste(binaries[label, "cpymacs"], environments[label], False, 32)),
            ("protocol_unicode_escaped", lambda label, run: unicode_paste(binaries[label, "cpymacs"], environments[label], True, 32)),
            ("save_1m", lambda label, run: saves(binaries[label, "cpymacs"], environments[label], 1024 * 1024, root / f"save1-{label}-{run}")),
            ("save_16m", lambda label, run: saves(binaries[label, "cpymacs"], environments[label], 16 * 1024 * 1024, root / f"save16-{label}-{run}")),
        ]
        for name, workload in workloads:
            print("Measuring " + name, file=sys.stderr, flush=True)
            samples = {label: [] for label in labels}
            for label in labels:
                workload(label, "warmup")
            for run in range(args.runs):
                order = list(labels[run % 3:] + labels[:run % 3])
                if run % 2:
                    order.reverse()
                for label in order:
                    samples[label].append(workload(label, run))
            report["results"][name] = summarize(samples)
            args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        report["recovery"] = {}
        for size in (1024 * 1024, 16 * 1024 * 1024):
            name = f"recovery_{size // (1024 * 1024)}m"
            print("Measuring " + name, file=sys.stderr, flush=True)
            samples = {"off": [], "on": []}
            for run in range(args.runs):
                for enabled in ((False, True) if run % 2 == 0 else (True, False)):
                    label = "on" if enabled else "off"
                    samples[label].append(recovery_edit(
                        binaries["safety", "cpymacs"], environments["safety"], size,
                        root / f"{name}-{label}-{run}", enabled))
            report["recovery"][name] = summarize(samples)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({name: result["medians"] for name, result in report["results"].items()}, indent=2))


if __name__ == "__main__":
    main()
