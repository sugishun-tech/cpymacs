"""Reproducible, non-interactive Linux benchmarks. Run from the project root."""
from bisect import bisect_left
from collections import defaultdict
from difflib import SequenceMatcher
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"tests")]
import cpydiff as cd
from support import Batch, EXE, environment


def summary(values):
    return {"median_ms": round(statistics.median(values), 4),
            "p95_ms": round(sorted(values)[math.ceil(len(values)*.95)-1], 4),
            "n": len(values)}


def timed(function, *args, **kwargs):
    start = perf_counter_ns()
    result = function(*args, **kwargs)
    return (perf_counter_ns() - start)/1e6, result


def rss(pid):
    data = Path(f"/proc/{pid}/status").read_text().splitlines()
    return {s.split(":")[0]: int(s.split()[1]) for s in data
            if s.startswith(("VmRSS:", "VmHWM:"))}


def editor(home):
    # Prepare all config files before the timed region. Separate warmup processes.
    import subprocess
    trials = {key: {"startup":[], "typing":[], "movement":[]}
              for key in ("base","installed","after_quit")}
    insert = list("napqvuUrjbxWef012345") * 200
    motion = ["C-b","C-f"]*1000
    for round_ in range(-2, 25):
        order = list(trials)
        if round_ % 2:
            order.reverse()
        for key in order:
            group = trials[key]
            e = Batch.__new__(Batch)
            env = environment(home, key != "base")
            start = perf_counter_ns()
            e.p = subprocess.Popen([EXE, "--batch","--fast"], env=env, cwd=home,
                                   stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                e.send("hello",no_snapshot=True)
                startup = (perf_counter_ns() - start)/1e6
                if key == "after_quit":
                    e.compare("a", "b")
                    assert "closed" in e.keys("q")["message"]
                e.send("keys",keys=["x","y"],no_snapshot=True)
                typing,_ = timed(e.send,"keys",keys=insert,no_snapshot=True)
                movement,_ = timed(e.send,"keys",keys=motion,no_snapshot=True)
                assert e.text() == "xy"+"".join(insert)
                if round_ >= 0:
                    group["startup"].append(startup)
                    group["typing"].append(typing)
                    group["movement"].append(movement)
            finally:
                e.close()
    return {name:{k: summary(v) for k,v in values.items()} for name,values in trials.items()}


def diff_editor(home, kind, a, b, repeats=7):
    (home/"a").write_text(a)
    (home/"b").write_text(b)
    samples = defaultdict(list)
    peaks = []
    for n in range(-1, repeats):
        e = Batch(home)
        try:
            e.send("hello")
            initial = rss(e.p.pid)["VmRSS"]
            duration, snapshot = timed(e.compare,"a","b")
            assert snapshot["panes"][0]["mode"] == "cpydiff-mode", snapshot["message"]
            message = snapshot["message"]
            if n >= 0:
                samples["open"].append(duration)
            for key in ("n","p","v","V",".","r","a","q"):
                duration, snap = timed(e.keys,key)
                if n >= 0:
                    samples[key].append(duration)
                if key == "a" and kind == "coarse":
                    assert "coarse" in snap["message"].lower()
            if n >= 0:
                peaks.append(rss(e.p.pid)["VmHWM"]-initial)
        finally:
            e.close()
    return {"case":kind, "bytes_A":len(a.encode()),"bytes_B":len(b.encode()),
            "message": message, "median_peak_delta_KiB": statistics.median(peaks),
            "measures": {k:summary(v) for k,v in samples.items()}}


def histogram(a,b):
    """Small histogram-style prototype, not a binding to Git's implementation.
    Recursively split around a long run with low-frequency lines, cap chains at 8.
    """
    positions = defaultdict(list)
    for i, x in enumerate(a):
        positions[x].append(i)
    pending = [(0,len(a),0,len(b))]
    while pending:
        i,j,k,l = cd._trim(a,b,*pending.pop())
        if i == j or k == l:
            if i != j or k != l:
                yield i,j,k,l,False
            continue
        best, span = (9,0), None
        for v in range(k,l):
            found = positions.get(b[v], ())
            start, stop = bisect_left(found,i), bisect_left(found,j)
            freq = stop-start
            if not freq or freq > min(8,best[0]):
                continue
            for u in found[start:stop]:
                if span and span[2] <= v < span[3] and u-v == span[0]-span[2]:
                    continue
                x,y,z,w = u,u+1,v,v+1
                while x>i and z>k and a[x-1]==b[z-1]:
                    x -= 1
                    z -= 1
                while y<j and w<l and a[y]==b[w]:
                    y += 1
                    w += 1
                if (freq,x-y)<best:
                    best,span = (freq,x-y),(x,y,z,w)
        if span is None:
            yield i,j,k,l,True
        else:
            x,y,z,w = span
            pending.extend([(y,j,w,l),(i,x,k,z)])


def from_runs(a,b,runs):
    i=k=0
    for x,y,length in runs:
        if i != x or k != y:
            yield i,x,k,y,False
        i,k = x+length,y+length
    if i!=len(a) or k!=len(b):
        yield i,len(a),k,len(b),False


def patience(a,b):
    pairs = cd._anchors(a,b,0,len(a),0,len(b))
    for gap in from_runs(a,b,((i,k,1) for i,k in pairs)):
        i,j,k,l = cd._trim(a,b,*gap[:4])
        if i!=j or k!=l:
            yield i,j,k,l, bool((j-i)*(l-k)>1)


def myers(a,b):
    runs = cd._myers(a,b,0,len(a),0,len(b),[600000])
    if runs is None:
        return [(0,len(a),0,len(b),True)]
    return list(from_runs(a,b,runs))


def algorithms():
    cases = {}
    for kind in ("unique","repeated","rewrite","shift"):
        a = [f"line {i}\n" for i in range(1500)]
        if kind == "repeated":
            a = ["same\n"]*1500
        b = a.copy()
        if kind == "rewrite":
            b = [f"word {i}\n" for i in range(len(a))]
        elif kind == "shift":
            b = a[120:]+a[:120]
        else:
            for i in (30,640,1320):
                b[i] = "X\n"
        cases[kind] = a,b
    out = {}
    for kind,(a,b) in cases.items():
        out[kind] = {}
        for name,fn in [
            ("SequenceMatcher",lambda a,b:[(i,j,k,l,False) for op,i,j,k,l in
                SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if op!="equal"]),
            ("Myers_capped",myers),("Patience_single_pass",lambda a,b:list(patience(a,b))),
            ("Histogram_prototype",lambda a,b:list(histogram(a,b))),
            ("cpydiff",cd._diff)]:
            values = []
            for trial in range(6):
                duration, changes = timed(fn,a,b)
                if trial:
                    values.append(duration)
                x = list(a)
                for i,j,k,l,_ in reversed(changes):
                    x[i:j] = b[k:l]
                assert x == b, (kind,name)
            out[kind][name] = dict(summary(values),hunks=len(changes),
                                   coarse=sum(c[-1] for c in changes),
                                   replaced_lines=sum(max(j-i,l-k) for i,j,k,l,_ in changes))
    return out


def main():
    results = {"os":platform.platform(), "python":sys.version.split()[0],
               "version":cd.__version__,
               "cpu":next((line.split(":")[-1].strip() for line in
               Path("/proc/cpuinfo").read_text().splitlines() if "model name" in line),"unknown")}
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        (home/"a").write_text("x\n")
        (home/"b").write_text("y\n")
        results["editor"] = editor(home)
        cases = results["comparison"] = []
        a = "".join(f"line {i:06d} 日本語\n" for i in range(100000))
        b = a.replace("line 000010", "A").replace("line 099990", "B")
        cases.append(diff_editor(home,"sparse",a,b))
        cases.append(diff_editor(home,"equal",a,a))
        cases.append(diff_editor(home,"tiny","foo\nbar\n","boo\nbar\n"))
        cases.append(diff_editor(home,"coarse","x\n"*50000+"y\n"*50000,
                                "y\n"*50000+"x\n"*50000))
    results["algorithms"] = algorithms()
    print(json.dumps(results,indent=2))


if __name__ == "__main__":
    main()
