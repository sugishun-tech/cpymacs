"""Run a real editor against an isolated XDG tree, without the user's config."""
import os
import json
from pathlib import Path
import subprocess
import shutil

ROOT = Path(__file__).resolve().parents[1]
# Resolve an explicit path before switching to a disposable working directory.
# A bare default command should use PATH, including for installed-package tests.
EXE = str(Path(os.environ["CPYMACS"]).resolve()) if os.getenv("CPYMACS") else "cpymacs"


def environment(home, plugin=True, extra=""):
    config = home/".config"/"cpymacs"
    config.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(config.parent),
               XDG_STATE_HOME=str(home/".local"/"state"), LC_ALL="C.UTF-8",
               TERM="xterm-256color")
    for key in list(env):
        if key.startswith("CPYMACS"):
            del env[key]
    if not (config/"cpydiff").exists():
        shutil.copytree(ROOT/"cpydiff", config/"cpydiff",
                        ignore=shutil.ignore_patterns("__pycache__"))
    init = (ROOT/"examples"/"init.py").read_text() if plugin else ""
    (config/"init.py").write_text(init + "\n" + extra)
    return env


class Batch:
    def __init__(self, home, mode="fast", plugin=True, extra=""):
        self.p = subprocess.Popen([EXE, "--batch", "--"+mode],
                                  cwd=home, env=environment(home, plugin, extra),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE)

    def send(self, op, **params):
        self.p.stdin.write(json.dumps(dict(op=op, **params)).encode()+b"\n")
        self.p.stdin.flush()
        response = self.p.stdout.readline()
        if not response:
            raise RuntimeError("backend disconnected: " + self.p.stderr.read().decode())
        obj = json.loads(response)
        if not obj["ok"]:
            raise AssertionError((op, params, obj.get("error")))
        return obj

    def command(self, name, argument=None):
        req = dict(name=name)
        if argument is not None:
            req["argument"] = argument
        return self.send("command", **req)["state"]

    def compare(self, *values, name="ediff-files"):
        return self.command(name, json.dumps(list(map(str, values))))

    def keys(self, *keys):
        return self.send("keys", keys=keys)["state"]

    def mx(self, name, *answers):
        keys = ["M-x", *name, "RET"]
        for value in answers:
            keys += [*str(value), "RET"]
        return self.keys(*keys)

    def text(self):
        return self.send("get_text", no_snapshot=True)["result"]

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=15)
        self.p.stdout.close()
        errors = self.p.stderr.read().decode()
        self.p.stderr.close()
        if self.p.returncode or "Configuration failed" in errors or "Sanitizer" in errors:
            raise AssertionError((self.p.returncode, errors))
