"""Focused regressions, run against either build with this same test file."""
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time
import unittest

from test_integration import BINARY, Session


class Audit(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.root = Path(td.name)
        self.addCleanup(td.cleanup)

    def session(self, *args, **kwargs):
        s = Session(*args, **kwargs)
        self.addCleanup(s.close)
        return s

    def test_cancel_negative_argument(self):
        s = self.session("--no-python")
        s.keys("M--", "C-g", "a")
        self.assertEqual(s.text(), "a")

    def test_failed_batch_keeps_error(self):
        s = self.session("--no-python")
        r = s.keys("C-/", "a", expected=False)
        self.assertIn("undo", r["error"])
        self.assertEqual(s.text(), "a")

    def test_switch_same_basename(self):
        first, second = self.root/"file", self.root/"sub"/"file"
        second.parent.mkdir()
        first.write_bytes(b"one")
        second.write_bytes(b"two")
        s = self.session("--no-python", first, second)
        self.assertNotEqual(s.pane["name"], first.name)
        s.command("switch-to-buffer", first.name)
        self.assertEqual(s.text(), "one")
        s.keys("C-x", "k", "RET")
        s.request("open", path=str(second))
        self.assertEqual(s.text(), "two")

    def test_mouse_click_expires_yank(self):
        s = self.session("--no-python")
        s.request("yank_external", text="old")
        s.request("yank_external", text="new")
        s.request("click", line=0, column=0)
        s.command("yank-pop", expected=False)
        self.assertEqual(s.text(), "oldnew")

    def test_undo_restores_mark_identity(self):
        s = self.session("--no-python")
        s.request("yank_external", text="x")
        s.command("undo")
        s.command("exchange-point-and-mark", expected=False)
        s.command("redo")
        s.command("exchange-point-and-mark")
        self.assertEqual(s.pane["point"], 0)

    def test_undo_selection_redo(self):
        s = self.session("--no-python")
        s.set("a日bc")
        s.request("click", line=0, column=1)
        s.request("click", line=0, column=3, extend=True)
        s.keys("x", "C-/")
        self.assertEqual(s.request("selection")["result"], "日")
        self.assertEqual(s.pane["selection_origin"], "mouse")
        s.keys("C-?")
        self.assertEqual(s.text(), "axbc")
        self.assertFalse(s.pane["mark_active"])

    def test_save_as_does_not_duplicate_live_buffer(self):
        target = self.root/"future"
        s = self.session("--no-python", target)
        s.keys("A")
        s.command("switch-to-buffer", "new")
        s.keys("B")
        s.request("save", path=str(target), expected=False)
        self.assertFalse(target.exists())
        self.assertEqual(s.text(), "B")
        s.request("open", path=str(target))
        self.assertEqual(s.text(), "A")

    def test_diagnostic_edits_get_recovery(self):
        d = self.root/"state"
        s = self.session("--safety", "--no-python",
                         env=dict(os.environ, CPYMACS_RECOVERY="1", CPYMACS_RECOVERY_DIR=str(d)))
        s.command("describe-bindings")
        s.command("toggle-read-only")
        s.keys("x")
        s.command("recovery-checkpoint")
        self.assertEqual(len(list(d.glob("*.cpr"))), 1)

    def test_close_confirmation_cannot_consume_changes_from_another_request(self):
        s = self.session("--no-python")
        s.keys("a", "C-x", "C-c", "n")
        s.request("replace", start=0, end=1, text="new", expected=False)
        s.keys("C-g")
        self.assertEqual(s.text(), "a")

    def test_no_python_on_path(self):
        s = self.session(self.root/"test.py", env=dict(os.environ, PATH=str(self.root)))
        self.assertEqual(s.pane["mode"], "python-mode")

    def test_stderr_diagnostics_are_plain_text(self):
        cfg = self.root/"bad.py"
        cfg.write_text("raise ValueError('bad\\x1b[31mtest')\n")
        r = subprocess.run([BINARY, "--batch", "-q", "--config", cfg],
                           input=b"", capture_output=True, timeout=10)
        self.assertIn(b"bad", r.stderr)
        self.assertNotIn(b"\x1b", r.stderr)

    def test_utf8_filename_required(self):
        file = os.fsencode(self.root)+b"/broken-\xff"
        with open(file, "wb") as f:
            f.write(b"keep")
        r = subprocess.run([BINARY, "--batch", "--no-python", file],
                           input=b'{"op":"hello"}\n', capture_output=True, timeout=10)
        self.assertIn(b"UTF-8", r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"]["panes"][0]["name"], "*scratch*")

    def test_limit_does_not_terminate_process(self):
        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
            resource.setrlimit(resource.RLIMIT_FSIZE, (4096,4096))
        for mode in ("--fast","--safety"):
            path = self.root/mode
            path.write_bytes(b"before")
            ops = [{"op":"insert","text":"a"*8192}, {"op":"save"}, {"op":"get_text"}]
            result = subprocess.run([BINARY, "--batch", mode, "--no-python", path],
                                   input=b"".join(json.dumps(op).encode()+b"\n" for op in ops),
                                   env=dict(os.environ, CPYMACS_RECOVERY="0"),
                                   capture_output=True, preexec_fn=limit, timeout=10)
            self.assertEqual(result.returncode, 0)
            _, failed, current = map(json.loads, result.stdout.splitlines())
            self.assertFalse(failed["ok"])
            self.assertTrue(failed["state"]["panes"][0]["modified"])
            self.assertEqual(current["result"], "a"*8192+"before")
            self.assertEqual(path.read_bytes(), b"before")
            self.assertFalse(list(self.root.glob(".cpymacs-*-*-*")))

    def test_sigkill_before_commit(self):
        # A trusted test hook pauses inside editor_save prior to touching disk.
        cfg = self.root/"pause.py"
        marker = self.root/"ready"
        cfg.write_text("import time\nfrom pathlib import Path\ndef pause(editor):\n"
                       f"    Path({str(marker)!r}).touch()\n    time.sleep(20)\n"
                       "api.on('before_save', pause)\n")
        for mode in ("--fast", "--safety"):
            marker.unlink(missing_ok=True)
            file = self.root/mode
            file.write_bytes(b"old")
            with subprocess.Popen([BINARY, "--batch", "-q", mode, "--config", cfg, file],
                                  stdin=-1, stdout=-1, env=dict(os.environ,CPYMACS_RECOVERY="0")) as p:
                try:
                    p.stdin.write(b'{"op":"insert","text":"new","no_snapshot":true}\n{"op":"save"}\n')
                    p.stdin.flush()
                    self.assertTrue(json.loads(p.stdout.readline())["ok"])
                    for _ in range(200):
                        if marker.exists():
                            break
                        time.sleep(0.01)
                    self.assertTrue(marker.exists())
                finally:
                    p.kill()
                    p.wait(timeout=5)
            self.assertEqual(file.read_bytes(), b"old")

    def test_excessive_parser_depth(self):
        s = self.session(self.root/"deep.py")
        source = "("*5000 + "]"*5000 + "\n  x"
        s.set(source, len(source))
        r = s.command("indent-for-tab-command", expected=False)
        self.assertIn("nesting", r["error"])
        self.assertEqual(s.text(), source)
        s.set("if True:\nx", 9)
        s.command("indent-for-tab-command")
        self.assertEqual(s.text(), "if True:\n    x")

    def test_prefetch_ends_on_split_crlf(self):
        s = self.session("--no-python")
        text = "x" * 8191 + "\r\n日\r次\n" + "a" * 8193 + "\nlast"
        s.set(text)
        rows = s.pane["lines"]
        self.assertEqual([r["text"] for r in rows[1:3]], ["日","次"])
        self.assertEqual(rows[4]["text"], "last")
        self.assertEqual(rows[1]["offset"], 8193)

    def test_save_conflict_between_sessions(self):
        for mode in ("--fast", "--safety"):
            f = self.root/mode
            f.write_text("old")
            a, b = (self.session(mode, "--no-python", f) for _ in range(2))
            a.set("one")
            b.set("two")
            a.request("save")
            b.request("save", expected=False)
            self.assertEqual(f.read_bytes(), b"one")
            self.assertTrue(b.pane["modified"])
            self.assertEqual(b.text(), "two")

    def test_unterminated_protocol_input_returns_failure(self):
        path = self.root / "protected"
        path.write_bytes(b"old")
        r = subprocess.run([BINARY, "--batch", "--no-python",path], capture_output=True, timeout=5,
                           input=b'{"op":"insert","text":"new"}\n{"op":"save"}',
                           env=dict(os.environ,CPYMACS_RECOVERY="0"))
        self.assertNotEqual(r.returncode,0)
        self.assertIn(b"backend input",r.stderr)
        self.assertEqual(path.read_bytes(), b"old")

    def test_saved_round_trips(self):
        for mode in ("--fast", "--safety"):
            s = self.session("--no-python",mode)
            for i, raw in enumerate([b"",b"\xef\xbb\xbf",b"\n",b"\r\n", b"\r",
                                     b"a \t\r\nb\rc\n  ", b"\xef\xbb\xbf\t"+ "e\u0301👩\u200d💻日".encode(),
                                     b"a"*4095+b"\r\n"*5+b"\x1b[31m\x7f", b"a"*1048576+b"z"]):
                file = self.root/f"{mode}{i}"
                file.write_bytes(raw)
                s.request("open",path=str(file))
                s.request("save")
                self.assertEqual(file.read_bytes(),raw)
                # Exercise a real write as well as the clean-save shortcut.
                s.request("replace",start=0,end=0,text="a")
                s.request("replace",start=0,end=1,text="")
                s.request("save")
                self.assertEqual(file.read_bytes(),raw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
