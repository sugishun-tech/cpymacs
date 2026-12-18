"""Compare local PTY startup, key-to-redraw, scrolling and exact large paste.

The hardware cursor reappears once at the end of each changed frame. Wait for
that marker before sending the next key. Timings include scheduling, PTY,
frontend, Python-enabled backend and IPC. They exclude terminal emulation/SSH.
"""
import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import pty
import select
import statistics
import struct
import subprocess
import tempfile
import termios
import time

END = b"\x1b[?25h"
ORIGINAL = b"".join(f"line {i:04d} sample text\n".encode() for i in range(512))
PASTE = "  日本語\tword   \r\n\n".encode() * 120000 + b"tail  "


def frame(master, payload=b"", expected=b""):
    start = time.perf_counter_ns()
    pending = memoryview(payload)
    while pending:
        pending = pending[os.write(master, pending):]
    output = bytearray()
    while not (output.endswith(END) and expected in output):
        if not select.select([master], [], [], 8)[0]:
            raise TimeoutError(f"frame did not complete: {output[-200:]!r}")
        output.extend(os.read(master, 65536))
    return round((time.perf_counter_ns() - start) / 1000, 2), output


def one(binary, directory):
    target = directory / "sample.txt"
    target.write_bytes(ORIGINAL)
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
    env = dict(os.environ, LC_ALL="C.UTF-8", TERM="putty-256color", HOME=str(directory),
               XDG_CONFIG_HOME=str(directory), CPYMACS_PASTE_EOL="literal")
    args = [binary, "--fast", "-q", "--tui-cursor=terminal", "--tui-colors=256", target]
    result = {}
    start = time.perf_counter_ns()
    proc = subprocess.Popen(args, env=env, cwd=directory, stdin=slave, stdout=slave, stderr=subprocess.PIPE)
    try:
        _, initial = frame(master, expected=b"sample.txt")
        result["startup_us"] = round((time.perf_counter_ns() - start) / 1000, 2)
        result["startup_bytes"] = len(initial)
        for name, key, count in (("key", b"x", 64), ("scroll", b"\x0e", 128)):
            samples, stream = [], bytearray()
            for _ in range(count):
                usec, output = frame(master, key)
                samples.append(usec)
                stream.extend(output)
            result[name + "_us"] = samples
            result[name + "_bytes"] = len(stream)
            result[name + "_sha256"] = hashlib.sha256(stream).hexdigest()
        frame(master, b"\x1b<")
        frame(master, b"\x1b[200~", b"Receiving paste")
        elapsed, output = frame(master, PASTE + b"\x1b[201~")
        result["paste_us"] = elapsed
        result["paste_bytes_out"] = len(output)
        result["save_us"], _ = frame(master, b"\x18\x13", b"Wrote ")
        saved = target.read_bytes()
        if saved != PASTE + b"x"*64 + ORIGINAL:
            raise AssertionError("unexpected saved text")
        result["file_sha256"] = hashlib.sha256(saved).hexdigest()
        os.write(master, b"\x18\x03")
        if proc.wait(timeout=5) or proc.stderr.read():
            raise AssertionError("unexpected exit or stderr")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)
        proc.stderr.close()
        os.close(master)
        os.close(slave)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--runs", type=int, default=8)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("runs must be positive")
    binaries = {label: getattr(args, label).resolve() for label in ("baseline", "candidate")}
    data = {"conditions": "100x24, --fast -q, Python, 256 colors, local PTY. First pair separate.",
            "paste_input_bytes": len(PASTE), "first": {}, "runs": [], "summary": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for number in range(args.runs + 1):
            order = list(binaries)
            if number % 2:
                order.reverse()
            pair = {label: one(binaries[label], Path(tmp)) for label in order}
            for key in ("key_sha256", "scroll_sha256", "file_sha256"):
                if pair["baseline"][key] != pair["candidate"][key]:
                    raise AssertionError(f"{key} mismatch")
            if number:
                data["runs"].append(pair)
            else:
                data["first"] = pair
    for label in binaries:
        summary = data["summary"][label] = {}
        for key, value in data["first"][label].items():
            if key.endswith("_sha256"):
                continue
            values = [r[label][key] for r in data["runs"]]
            if isinstance(value, list):
                values = sorted(x for seq in values for x in seq)
                summary[key] = {"n": len(values), **{
                    f"p{p}": values[math.ceil(len(values)*p/100)-1] for p in (50, 95, 99)}}
            else:
                summary[key] = {"median": statistics.median(values), "min": min(values), "max": max(values)}
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
