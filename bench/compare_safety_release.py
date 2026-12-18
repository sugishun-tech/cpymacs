#!/usr/bin/env python3
"""Compare existing Release binaries before/after integrity protections.

This two-way helper selects safety mode in the revised candidate. To compare
both modes on two mode-aware releases, use compare_modes_release.py.

No build or installation is performed. Each executable is copied to a private
location before measurement so later relinking cannot invalidate a run.

Example:
  python3 bench/compare_safety_release.py /path/to/0.2.8/build build \
      --runs 7 --output docs/performance-0.2.9.json

Native timings exclude process startup and use the binaries' internal clocks.
Protocol timings include client/server IPC and JSON handling, but exclude
startup, fixture creation, buffer seeding and verification. Disk results are
warm-cache results for the local filesystem, not a portable latency guarantee.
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
import time


class Session:
    def __init__(self, binary: Path, environment: dict[str, str], path: Path | None = None):
        self.errors = tempfile.TemporaryFile()
        command = [str(binary), "--batch", "--no-python", "--no-user-config"]
        if path is not None:
            command.append(str(path))
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=self.errors,
                                        env=environment)
        self.request("hello")

    @staticmethod
    def frame(op: str, *, ensure_ascii: bool = False, **fields) -> bytes:
        return json.dumps({"op": op, "no_snapshot": True, **fields},
                          ensure_ascii=ensure_ascii, separators=(",", ":")).encode() + b"\n"

    def send(self, frame: bytes):
        self.process.stdin.write(frame)
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        if not line:
            self.errors.seek(0)
            raise RuntimeError(f"Backend disconnected: {self.errors.read().decode(errors='replace')}")
        answer = json.loads(line)
        if not answer.get("ok"):
            raise RuntimeError(f"Rejected benchmark request: {answer}")
        return answer

    def request(self, op: str, **fields):
        return self.send(self.frame(op, **fields))

    def close(self):
        if not self.process.stdin.closed:
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise
        self.process.stdout.close()
        self.errors.seek(0)
        error = self.errors.read().decode(errors="replace")
        self.errors.close()
        if code or "AddressSanitizer" in error or "runtime error:" in error:
            raise RuntimeError(f"Backend exited {code}: {error}")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def numbers(value: dict, prefix: str = "") -> dict[str, float]:
    result = {}
    for key, child in value.items():
        name = prefix + key
        if isinstance(child, dict):
            result.update(numbers(child, name + "."))
        elif isinstance(child, (int, float)) and (
            key.endswith(("_ms", "_seconds", "_microseconds", "_per_character"))
            or key == "peak_rss_kib"
        ):
            result[name] = child
    return result


def comparison(samples: dict[str, list[dict]]) -> dict:
    keys = numbers(samples["before"][0]).keys()
    medians = {}
    for key in keys:
        before, after = (statistics.median(numbers(sample)[key] for sample in samples[label])
                         for label in ("before", "after"))
        medians[key] = {"before": before, "after": after,
                        "after_over_before": after / before if before else None,
                        "change_percent": (after / before - 1) * 100 if before else None}
    return {"medians": medians, "samples": samples}


def fixture(path: Path, size: int):
    line = b"value = 1  # reproducible ASCII fixture\n"
    block = (line * ((1024 * 1024 + len(line) - 1) // len(line)))[:1024 * 1024]
    with path.open("wb") as stream:
        while size:
            take = min(size, len(block))
            stream.write(block[:take])
            size -= take


def native(binary: Path, arguments: list[str], environment: dict[str, str]):
    result = subprocess.run([str(binary), *arguments], check=True, capture_output=True,
                            text=True, env=environment, timeout=90)
    return json.loads(result.stdout)


def protocol_keys(binary: Path, environment: dict[str, str]):
    frames, count = 128, 128
    frame = Session.frame("keys", keys=["a"] * count)
    with Session(binary, environment) as session:
        session.send(frame)
        session.request("set_text", text="")
        start = time.perf_counter_ns()
        for _ in range(frames):
            session.send(frame)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        actual = session.request("get_text")["result"]
        if actual != "a" * frames * count:
            raise AssertionError("Key workload produced incorrect text")
    return {"frames": frames, "keys_per_frame": count, "wire_bytes_per_frame": len(frame),
            "total_ms": elapsed, "microseconds_per_character": elapsed * 1000 / frames / count}


def unicode_paste(binary: Path, environment: dict[str, str], escaped: bool, repeats: int):
    size = 64 * 1024
    unit = "日🙂a\n"
    payload = unit * (size // len(unit.encode()))
    payload += "x" * (size - len(payload.encode()))
    frame = Session.frame("insert", text=payload, ensure_ascii=escaped)
    with Session(binary, environment) as session:
        session.send(frame)
        session.request("set_text", text="")
        start = time.perf_counter_ns()
        for _ in range(repeats):
            session.send(frame)
        elapsed = (time.perf_counter_ns() - start) / 1e6
        size_out = size * repeats
        for at in range(0, size_out, size):
            text = session.request("get_text", start=at, end=at + size)["result"]
            if text != payload:
                raise AssertionError("Unicode paste did not preserve exact text")
    return {"frames": repeats, "payload_bytes_per_frame": size,
            "wire_bytes_per_frame": len(frame), "ensure_ascii": escaped,
            "total_ms": elapsed, "paste_ms": elapsed / repeats}


def saves(binary: Path, environment: dict[str, str], size: int, directory: Path):
    directory.mkdir()
    path = directory / "source.txt"
    fixture(path, size)
    expected = b"B" + path.read_bytes()[1:]
    with Session(binary, environment, path) as session:
        # Create the first backup / populate caches outside steady-state timing.
        session.request("replace", start=0, end=1, text="A")
        session.request("save")
        modified, unchanged = [], []
        for index in range(3):
            session.request("replace", start=0, end=1, text="B" if index % 2 == 0 else "C")
            start = time.perf_counter_ns()
            session.request("save")
            modified.append((time.perf_counter_ns() - start) / 1e6)
        for _ in range(3):
            start = time.perf_counter_ns()
            session.request("save")
            unchanged.append((time.perf_counter_ns() - start) / 1e6)
        if path.read_bytes() != expected:
            raise AssertionError("Save workload wrote incorrect contents")
    shutil.rmtree(directory)
    return {"input_bytes": size, "modified_save_ms": statistics.median(modified),
            "noop_save_ms": statistics.median(unchanged),
            "modified_save_samples_ms": modified, "noop_save_samples_ms": unchanged}


def recovery_edit(binary: Path, environment: dict[str, str], size: int,
                  directory: Path, enabled: bool):
    directory.mkdir()
    path = directory / "source.txt"
    fixture(path, size)
    recovery = directory / "recovery"
    environment = dict(environment, CPYMACS_MODE="safety", CPYMACS_RECOVERY="1" if enabled else "0",
                       CPYMACS_RECOVERY_DIR=str(recovery))
    first = Session.frame("replace", start=0, end=1, text="A")
    second = Session.frame("replace", start=0, end=1, text="B")
    with Session(binary, environment, path) as session:
        start = time.perf_counter_ns()
        session.send(first)
        first_ms = (time.perf_counter_ns() - start) / 1e6
        start = time.perf_counter_ns()
        session.send(second)
        following_ms = (time.perf_counter_ns() - start) / 1e6
        snapshots = [p for p in recovery.glob("*") if p.is_file()]
        if bool(snapshots) != enabled:
            raise AssertionError("Recovery checkpoint mode did not match benchmark configuration")
        if enabled:
            snapshot = snapshots[0].read_bytes()
            header, metadata, content = snapshot.split(b"\n", 2)
            if header != b"CPYMACS-RECOVERY-1" or len(content) != size or content[:1] != b"A":
                raise AssertionError("Recovery checkpoint did not preserve the first edit")
            if json.loads(metadata)["sha256"] != hashlib.sha256(content).hexdigest():
                raise AssertionError("Recovery checkpoint hash mismatch")
        if path.read_bytes()[:1] != b"v":
            raise AssertionError("Unsaved editing changed the original disk file")
    shutil.rmtree(directory)
    return {"input_bytes": size, "recovery_enabled": enabled,
            "first_edit_ms": first_ms, "following_edit_ms": following_ms}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path, help="Baseline Release build directory")
    parser.add_argument("after", type=Path, help="Candidate Release build directory")
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument("--open-mib", type=int, default=16)
    parser.add_argument("--paste-repeats", type=int, default=32)
    parser.add_argument("--skip-recovery", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.runs <= 20 or not 1 <= args.open_mib <= 256 or not 1 <= args.paste_repeats <= 32:
        parser.error("runs: 1..20, open-mib: 1..256, paste-repeats: 1..32")
    trees = {"before": args.before.resolve(), "after": args.after.resolve()}
    report = {
        "schema": 1, "benchmark": "cpymacs integrity protection Release comparison",
        "environment": {"platform": platform.platform(), "python": platform.python_version(),
                        "machine": platform.machine(), "cpu_count": os.cpu_count()},
        "runs_per_version": args.runs,
        "execution_order": "Alternating before/after and after/before within each workload",
        "conditions": [
            "Existing Release/LTO binaries, copied once to immutable per-run executable paths.",
            "CPYMACS_RECOVERY=0 for version comparisons; optional recovery results compare candidate-only off/on separately.",
            "Native key dispatch: 100,000 ASCII and 100,000 Japanese keys, no Python, IPC, display or file writes.",
            "Native text: 8 MiB, 5,000 random insert/delete pairs and seeks, 25,000 sequential typed characters.",
            f"Open: {args.open_mib} MiB ASCII, warm filesystem cache; native reading/indexing includes new integrity scanning.",
            "Protocol: --batch --no-python --no-user-config, no_snapshot:true; startup/setup/verification excluded.",
            f"Unicode paste: {args.paste_repeats} x 64 KiB of 日🙂a/newline text; raw UTF-8 and escaped JSON measured independently.",
            "ASCII protocol keys: 128 frames x 128 keys; timings include request/reply IPC and client JSON decoding.",
            "Save: 1 MiB and 16 MiB existing ASCII files; one warmup save then three modified and three unchanged saves.",
            "Save medians include all enabled safety checks, byte verification, backups and fsync, except recovery.",
            "All file I/O uses this host's warm-cache temporary filesystem; durability latency is host-dependent.",
            "Ratio after_over_before > 1 means more time or memory; no overall editor speedup claim is implied.",
        ],
        "executables": {}, "results": {},
    }
    with tempfile.TemporaryDirectory(prefix="cpymacs-safety-compare-") as temporary:
        root = Path(temporary)
        environment = dict(os.environ, CPYMACS_MODE="safety", CPYMACS_RECOVERY="0", LC_ALL="C.UTF-8")
        environment["XDG_STATE_HOME"] = str(root / "state")
        environment["CPYMACS_RECOVERY_DIR"] = str(root / "recovery-disabled")
        executables = {}
        for label, tree in trees.items():
            report["executables"][label] = {}
            for name in ("cpymacs", "bench_keys", "bench_text", "bench_open"):
                source = tree / name
                target = root / f"{label}-{name}"
                shutil.copy2(source, target)
                report["executables"][label][name] = {
                    "source": str(source), "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}
                executables[label, name] = target
            report["executables"][label]["version"] = subprocess.check_output(
                [str(executables[label, "cpymacs"]), "--version"], text=True, env=environment).strip()
        open_file = root / "open.txt"
        fixture(open_file, args.open_mib * 1024 * 1024)
        # Ensure the open benchmark begins with populated page cache.
        with open_file.open("rb") as stream:
            while stream.read(1024 * 1024):
                pass
        workloads = [
            ("native_keys", lambda label, run: native(executables[label, "bench_keys"], [], environment)),
            ("native_text_8m", lambda label, run: native(executables[label, "bench_text"], ["8", "5000"], environment)),
            (f"native_open_{args.open_mib}m", lambda label, run: native(executables[label, "bench_open"], [str(open_file)], environment)),
            ("protocol_ascii_keys", lambda label, run: protocol_keys(executables[label, "cpymacs"], environment)),
            ("protocol_unicode_raw", lambda label, run: unicode_paste(executables[label, "cpymacs"], environment, False, args.paste_repeats)),
            ("protocol_unicode_escaped", lambda label, run: unicode_paste(executables[label, "cpymacs"], environment, True, args.paste_repeats)),
            ("save_1m", lambda label, run: saves(executables[label, "cpymacs"], environment, 1024 * 1024, root / f"save1-{label}-{run}")),
            ("save_16m", lambda label, run: saves(executables[label, "cpymacs"], environment, 16 * 1024 * 1024, root / f"save16-{label}-{run}")),
        ]
        for name, workload in workloads:
            print(f"Measuring {name}", file=sys.stderr, flush=True)
            samples = {"before": [], "after": []}
            for label in samples:
                workload(label, "warmup")
            for run in range(args.runs):
                order = ("before", "after") if run % 2 == 0 else ("after", "before")
                for label in order:
                    samples[label].append(workload(label, run))
            report["results"][name] = comparison(samples)
            if args.output:
                args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        if not args.skip_recovery:
            report["recovery"] = {
                "binary": "after", "labels": {"before": "disabled", "after": "enabled"},
                "conditions": [
                    "Candidate-only first modified-buffer request, followed immediately by another edit.",
                    "Each process uses a fresh private recovery directory; first edit includes directory creation, hashing, verification and fsync.",
                    "File open and startup occur before the timer; original file remains unchanged.",
                    "The following edit occurs within the 30-second checkpoint interval.",
                ], "results": {},
            }
            for size in (1024 * 1024, 16 * 1024 * 1024):
                name = f"recovery_{size // (1024 * 1024)}m"
                print(f"Measuring {name}", file=sys.stderr, flush=True)
                samples = {"before": [], "after": []}
                for run in range(args.runs):
                    order = ("before", "after") if run % 2 == 0 else ("after", "before")
                    for label in order:
                        samples[label].append(recovery_edit(
                            executables["after", "cpymacs"], environment, size,
                            root / f"{name}-{label}-{run}", label == "after"))
                report["recovery"]["results"][name] = comparison(samples)
    encoded = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(encoded)
    print(encoded, end="")


if __name__ == "__main__":
    main()
