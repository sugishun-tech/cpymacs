#!/usr/bin/env python3
"""Compare two built cpymacs versions through real local PTYs.

The timed workload is a burst of keystrokes followed by save. This deliberately
measures input batching and rendering overhead, not human typing or SSH latency.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import statistics
import struct
import subprocess
import tempfile
import termios
import threading
import time

TEXT = "abcdefghijklmnopqrstuvwxyz0123456789\n" * 80


def one_run(binary: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="cpymacs-tui-bench-") as directory:
        target = Path(directory) / "sample.txt"
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        process = subprocess.Popen(
            [str(binary), "--nox", "--no-python", "--no-user-config", str(target)],
            stdin=slave, stdout=slave, stderr=subprocess.PIPE,
            env=dict(os.environ, TERM="putty-256color", LC_ALL="C.UTF-8"),
        )
        done = threading.Event()
        received = [0]

        def drain():
            while not done.is_set():
                try:
                    if select.select([master], [], [], 0.03)[0]:
                        chunk = os.read(master, 65536)
                        if not chunk:
                            return
                        received[0] += len(chunk)
                except OSError:
                    return

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        try:
            deadline = time.monotonic() + 5
            while received[0] < 100 and time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Editor exited before rendering")
                time.sleep(0.005)
            if received[0] < 100:
                raise RuntimeError("Editor did not render before timeout")
            time.sleep(0.3)
            initial = received[0]
            time.sleep(1)
            idle_bytes = received[0] - initial
            initial = received[0]
            start = time.perf_counter()
            payload = memoryview(TEXT.replace("\n", "\r").encode() + b"\x18\x13")
            while payload:
                payload = payload[os.write(master, payload):]
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if target.exists() and target.read_bytes() == TEXT.encode():
                    break
                if process.poll() is not None:
                    raise RuntimeError("Editor exited before saving")
                time.sleep(0.001)
            else:
                raise RuntimeError("Saved bytes did not match before timeout")
            seconds = time.perf_counter() - start
            time.sleep(0.05)
            output_bytes = received[0] - initial
            os.write(master, b"\x18\x03")
            if process.wait(timeout=5):
                raise RuntimeError("Editor failed on exit")
            errors = process.stderr.read().decode(errors="replace")
            if errors:
                raise RuntimeError(errors)
            return {"seconds": seconds, "output_bytes": output_bytes,
                    "idle_bytes_per_second": idle_bytes}
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            done.set()
            reader.join(timeout=2)
            os.close(master)
            os.close(slave)
            process.stderr.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    result = {}
    for label, binary in (("before", args.before), ("after", args.after)):
        runs = [one_run(binary.resolve()) for _ in range(args.runs)]
        result[label] = {
            "runs": runs,
            "median_seconds": statistics.median(r["seconds"] for r in runs),
            "median_output_bytes": statistics.median(r["output_bytes"] for r in runs),
            "median_idle_bytes_per_second": statistics.median(r["idle_bytes_per_second"] for r in runs),
        }
    result["workload"] = {
        "typed_characters": len(TEXT), "rows": 24, "columns": 80,
        "TERM": "putty-256color", "plugins": False, "runs_each": args.runs,
        "measurement": "PTY typing burst through actual editor to atomically saved matching file; local IPC, not SSH",
    }
    result["speedup"] = result["before"]["median_seconds"] / result["after"]["median_seconds"]
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    print(rendered, end="")


if __name__ == "__main__":
    main()
