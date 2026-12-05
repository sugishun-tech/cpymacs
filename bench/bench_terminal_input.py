#!/usr/bin/env python3
"""Measure frontend CPU consumption while a terminal key is fragmented.

Linux /proc process accounting is required. This uses the same real PTY and
public Python API fixture as the terminal-input regression suite. It measures
waiting CPU, not typing throughput, terminal display latency or backend work.
The two executables should remain unchanged during the run.

Example:
    python3 bench/bench_terminal_input.py --baseline /path/to/old/cpymacs \
        --candidate build/cpymacs --output input-cpu-comparison.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=0.5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.seconds <= 0:
        parser.error("--seconds must be positive")
    if not Path("/proc/self/stat").exists():
        parser.error("Linux /proc process CPU accounting is required")

    root = Path(__file__).resolve().parents[1]
    test_path = root / "tests/test_terminal_input.py"
    spec = importlib.util.spec_from_file_location("terminal_input_fixture", test_path)
    fixture = importlib.util.module_from_spec(spec)
    saved = sys.argv
    try:
        # The shared fixture consumes the executable argument on import.
        sys.argv = [str(test_path), str(args.candidate.resolve())]
        spec.loader.exec_module(fixture)
    finally:
        sys.argv = saved

    ticks = os.sysconf("SC_CLK_TCK")
    results = []
    for label, binary in (("before", args.baseline), ("after", args.candidate)):
        fixture.BINARY = str(binary.resolve())
        for name, partial, tail in (("csi", b"[", b"D"),
                                    ("ss3", b"O", b"D"),
                                    ("meta_utf8", b"\xe6", b"\x97\xa5")):
            session = fixture.TerminalInputTests(
                "test_fragmented_sequences_and_utf8_survive_slow_ssh_packets")
            try:
                session.setUp()
                session.seed("abc", point=2)
                session.write(b"\x1b")
                time.sleep(0.05)
                session.write(partial)
                stat = Path(f"/proc/{session.terminal.pid}/stat")

                def cpu_seconds():
                    fields = stat.read_text().rsplit(")", 1)[1].split()
                    return (int(fields[11]) + int(fields[12])) / ticks

                # Let the lone-ESC timeout expire before accounting begins.
                time.sleep(0.3)
                initial = cpu_seconds()
                start = time.monotonic()
                time.sleep(args.seconds)
                used = cpu_seconds() - initial
                wall = time.monotonic() - start
                session.write(tail)
                text = session.text()
                if text != "abc":
                    raise AssertionError(f"Unexpected buffer after {name}: {text!r}")
                results.append({
                    "version": label,
                    "scenario": name,
                    "wall_seconds": round(wall, 6),
                    "frontend_cpu_seconds": round(used, 6),
                    "cpu_fraction": round(used / wall, 4),
                    "text": text,
                })
            finally:
                session.doCleanups()

    report = {
        "benchmark": "fragmented-terminal-input-wait",
        "cpu_accounting_ticks_per_second": ticks,
        "notes": "Zero means below process-accounting resolution; CPU fraction can exceed 1 slightly due to tick rounding.",
        "results": results,
    }
    encoded = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded)
    print(encoded, end="")


if __name__ == "__main__":
    main()
