#!/usr/bin/env python3
"""Linux, warm page cache. Times include IPC unless marked core. No third-party modules."""
import argparse
import json
import math
import os
import platform
import pty
import random
import resource
import select
import statistics
import subprocess
import tempfile
import termios
import time
from pathlib import Path

CLOCK = time.perf_counter_ns
SIZES = [1024, 102400, 2**20, 10*2**20, 100*2**20, 2**30]


def summary(a):
    x = sorted(a)
    def pct(n):
        return x[math.ceil(n * len(x) / 100) - 1]
    return dict(n=len(x), mean=statistics.mean(x), median=statistics.median(x),
                p95=pct(95), p99=pct(99), maximum=x[-1], samples=x)


def run(exe, mode, path, size, out, trial):
    env = dict(os.environ, HOME=str(path.parent), LC_ALL="C.UTF-8", TERM="xterm-256color",
               CPYMACS_MODE=mode, CPYMACS_RECOVERY="0", PYTHONDONTWRITEBYTECODE="1")
    env.pop("CPYMACS_PYTHON_DIR", None)
    env.pop("CPYMACS_PASTE_EOL", None)
    args = [str(exe), "--" + mode, "-q"]
    samples = {}

    def record(metric, value):
        samples.setdefault(metric, []).append(value)

    def timed(name, fn):
        start = CLOCK()
        result = fn()
        record(name, (CLOCK()-start)/1e6)
        return result

    def until(tail):
        deadline = time.monotonic()+60
        buf = b""
        while not buf.endswith(tail):
            if not select.select([master], [], [], max(0, deadline-time.monotonic()))[0]:
                raise TimeoutError((tail, buf[-200:]))
            buf = (buf+os.read(master, 65536))[-1024:]

    def send(data):
        while data:
            data = data[os.write(master, data):]

    def frame(key, end):
        send(key)
        until(end)

    def request(op, metric=None, render=False, **fields):
        payload = json.dumps(dict(op=op, no_snapshot=not render, **fields),
                             ensure_ascii=False).encode()+b"\n"
        def call():
            p.stdin.write(payload)
            p.stdin.flush()
            return p.stdout.readline()
        raw = timed(metric, call) if metric else call()
        response = json.loads(raw)
        if not response["ok"]:
            raise RuntimeError(response)
        return response

    def stats():
        u = resource.getrusage(resource.RUSAGE_CHILDREN)
        return u.ru_utime + u.ru_stime

    count = 1 if size >= 2**30 else 3 if size >= 100*2**20 else 5 if size >= 10*2**20 else 9
    rng = random.Random(8910)
    for _ in range(count):
        info = json.loads(subprocess.check_output([exe.parent/"bench_open", path], env=env))
        assert info["input_bytes"] == size
        record("open_core_ms", info["open_ms"])
        record("open_ru_maxrss_KiB", info["peak_rss_kib"])
    for _ in range(count):
        start = CLOCK()
        with subprocess.Popen(args+["--batch"], env=env, stdin=-1, stdout=-1) as p:
            request("hello")
            record("startup_hello_ms", (CLOCK()-start)/1e6)
            p.stdin.close()
            assert p.wait(timeout=10) == 0
    for i in range(count):
        master, slave = pty.openpty()
        termios.tcsetwinsize(slave, (32, 120))
        start = CLOCK()
        with subprocess.Popen(args+[str(path)], env=env, stdin=slave, stdout=slave) as tui:
            try:
                until(b"\033[1;1H")
                record("startup_first_frame_ms", (CLOCK()-start)/1e6)
                if i == 0:
                    for j in range(110):
                        metric = "key_frame_ms" if j >= 10 else "warm_key_ms"
                        timed(metric, lambda: frame(b"x", b"\033[1;2H"))
                        timed(metric, lambda: frame(b"\x7f", b"\033[1;1H"))
                    paste = b"\033[200~" + (b"aa\tbc   \n" * 116508) + b"\033[201~"
                    timed("pty_paste_1048572B_ms", lambda: frame(paste, b"\033[30;1H"))
                send(b"\033xkill-emacs\r")
                assert tui.wait(timeout=10) == 0
            finally:
                if tui.poll() is None:
                    tui.kill()
                os.close(master)
                os.close(slave)

    start = CLOCK()
    cpu = stats()
    with subprocess.Popen(args+["--batch", str(path)], env=env, stdin=-1, stdout=-1) as p:
        request("hello", rows=32, cols=120)
        for _ in range(100):
            at = rng.randrange(size)
            request("replace", "random_insert_ms", start=at, end=at, text="日")
            request("replace", "random_delete_ms", start=at, end=at+3, text="")
        for _ in range(100):
            request("command", "undo_ms", name="undo")
            request("command", "redo_ms", name="redo")
        for _ in range(count if size>=10*2**20 else 25):
            request("point", byte=0)
            request("command", "search_miss_ms", name="isearch-forward", argument="missing!")
            request("key", key="C-g")
        for i in range(100):
            request("command", "scroll_snapshot_ms", True,
                    name="scroll-down-command" if i%2 else "scroll-up-command")
        request("command", name="split-window-right")
        for i in range(100):
            request("key", "split_snapshot_ms", True, key="C-b" if i%2 else "C-f")
        request("point", byte=0)
        chunk = "abc\t  x\n" * 131072
        for _ in range(5):
            request("terminal_paste", "paste_1MiB_ms", text=chunk)
            request("command", name="undo")
        for _ in range(16):
            request("command", "redo_1MiB_ms", name="redo")
            request("command", "undo_1MiB_ms", name="undo")
        status = Path(f"/proc/{p.pid}/status").read_text()
        record("after_replay_RSS_KiB", int(status.split("VmRSS:")[1].split()[0]))
        for j in range(count):
            request("replace", start=0, end=1, text="B" if j%2==0 else "A")
            request("save", "dirty_save_ms")
            with path.open("rb") as f:
                assert f.read(1)==(b"B" if j%2==0 else b"A") and path.stat().st_size==size
        status = Path(f"/proc/{p.pid}/status").read_text()
        record("backend_peak_KiB", int(status.split("VmHWM:")[1].split()[0]))
        p.stdin.close()
        assert p.wait(timeout=10) == 0
    seconds = (CLOCK()-start)/1e9
    record("workload_wall_s", seconds)
    record("workload_cpu_s", stats()-cpu)
    record("workload_cpu_pct", samples["workload_cpu_s"][0]*100/seconds)
    print(json.dumps(dict(trial=trial, variant=exe.parent.name, mode=mode, size=size,
                          host=platform.platform(), metrics={k: summary(v) for k,v in samples.items()})),
          file=out, flush=True)


def first_edit(exe, mode, path, size, out, trial):
    """Separate first edit with default recovery, including the synchronous checkpoint."""
    recovery = path.parent/"recovery"
    env = dict(os.environ, HOME=str(path.parent), LC_ALL="C.UTF-8", TERM="xterm-256color",
               CPYMACS_RECOVERY="1", CPYMACS_RECOVERY_DIR=str(recovery), PYTHONDONTWRITEBYTECODE="1")
    env.pop("CPYMACS_PYTHON_DIR", None)
    env.pop("CPYMACS_PASTE_EOL", None)
    args = [str(exe), "--"+mode, "-q", "--batch", str(path)]
    with subprocess.Popen(args, env=env, stdin=-1, stdout=-1) as p:
        p.stdin.write(b'{"op":"hello","no_snapshot":true}\n')
        p.stdin.flush()
        assert json.loads(p.stdout.readline())["execution_mode"] == mode
        start = CLOCK()
        p.stdin.write(b'{"op":"key","key":"x","no_snapshot":true}\n')
        p.stdin.flush()
        line = p.stdout.readline()
        elapsed = (CLOCK()-start)/1e6
        response = json.loads(line)
        assert response["ok"] and "recovery_warning" not in response, response
        snapshots = list(recovery.glob("*.cpr"))
        if mode == "safety":
            assert len(snapshots) == 1
            with snapshots[0].open("rb") as saved, path.open("rb") as source:
                assert saved.readline() == b"CPYMACS-RECOVERY-1\n"
                assert json.loads(saved.readline())["bytes"] == size+1
                assert saved.read(1) == b"x"
                while block := source.read(2**20):
                    assert saved.read(len(block)) == block
                assert not saved.read(1)
        else:
            assert not snapshots
        p.stdin.close()
        assert p.wait(timeout=30) == 0
    print(json.dumps(dict(trial=trial, variant=exe.parent.name, mode=mode, size=size,
                          host=platform.platform(), metrics={"first_edit_default_ms":summary([elapsed])})),
          file=out, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path, nargs="+")
    parser.add_argument("--sizes", type=int, nargs="+", default=SIZES)
    parser.add_argument("--modes", nargs="+", default=["fast", "safety"])
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--out", required=True)
    parser.add_argument("--first-edit", action="store_true", help="measure first edit with recovery enabled")
    if not __debug__:
        parser.error("run without -O so that workload validation is active")
    a = parser.parse_args()
    block = (b"A"*79+b"\n")*13107+b"A"*16
    assert len(block) == 2**20
    with tempfile.TemporaryDirectory() as directory, open(a.out, "w") as out:
        for trial in range(a.rounds):
            for size in a.sizes:
                for mode in a.modes:
                    for binary in a.binary[::1 if trial%2==0 else -1]:
                        with tempfile.TemporaryDirectory(dir=directory) as tmp:
                            path = Path(tmp)/"work.txt"
                            with path.open("wb") as f:
                                for _ in range(size//len(block)):
                                    f.write(block)
                                f.write(block[:size%len(block)])
                            print(trial, size, mode, binary, flush=True)
                            measure = first_edit if a.first_edit else run
                            measure(binary.resolve(), mode, path, size, out, trial)


if __name__ == "__main__":
    main()
