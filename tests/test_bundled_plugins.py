"""Bundled plugins activate before user configuration, including with -q."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


BINARY = Path(sys.argv.pop(1)).resolve()
COMMANDS = {"ediff", "ediff-files", "ediff-buffers", "ediff-directories", "ediff-merge", "dired", "python-format-buffer"}


class BundledPluginTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.config = self.home / "config" / "cpymacs" / "init.py"

    def run_editor(self, *args, requests=()):
        env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / "config"),
                   XDG_STATE_HOME=str(self.home / "state"), CPYMACS_RECOVERY="0")
        data = "".join(json.dumps(item) + "\n" for item in ({"op": "commands"}, *requests))
        proc = subprocess.run([BINARY, "--batch", *args], cwd=self.home, env=env, timeout=10,
                              input=data, encoding="utf-8", capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse(proc.stderr)
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(replies), 1 + len(requests))
        self.assertTrue(all(r["ok"] for r in replies), replies)
        return set(replies[0]["result"]), replies[1:]

    def test_no_setup_or_config_writes(self):
        # Visiting a directory must not load a namesake module from it.
        for name in ("dired", "cpydiff"):
            (self.home / f"{name}.py").write_text("raise RuntimeError('unexpected local plugin')\n")
        for args in ((), ("-q",)):
            commands, _ = self.run_editor(*args)
            self.assertFalse(COMMANDS - commands)
        commands, _ = self.run_editor("--no-python")
        self.assertFalse(COMMANDS & commands)
        self.assertFalse(self.config.parent.exists())

    def test_user_bindings_win_and_explicit_reload_is_harmless(self):
        self.config.parent.mkdir(parents=True)
        source = """\
api.add_command("ediff-files", lambda editor: editor.insert("custom"))
api.bind_key("C-x d", "ediff-files")
api.load_plugin("cpydiff")
api.load_plugin("dired")
"""
        self.config.write_text(source)
        commands, replies = self.run_editor(requests=(
            {"op": "keys", "keys": ["C-x", "d"]}, {"op": "get_text"},
        ))
        self.assertFalse(COMMANDS - commands)
        self.assertEqual(replies[-1]["result"], "custom")
        _, replies = self.run_editor("-q", requests=({"op": "command", "name": "ediff-files"},))
        self.assertEqual(replies[0]["state"]["panes"][0]["mode"], "cpydiff-input-mode")
        self.assertEqual(self.config.read_text(), source)


if __name__ == "__main__":
    unittest.main()
