#!/usr/bin/env python3
"""Filename completion through both the JSON protocol and the terminal."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

from test_integration import BINARY, Session


class FilenameCompletion(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cpymacs-path-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.prefix = str(self.root) + "/"
        self.original = self.root / "original"
        self.original.write_text("original buffer")

    def session(self, *args):
        session = Session(*args, self.original, env=dict(os.environ, HOME=str(self.root)))
        self.addCleanup(session.close)
        return session

    def files(self, *names):
        for name in names:
            (self.root / name).write_text(name)

    def test_common_prefix_then_select_without_splitting(self):
        self.files("alpha.txt", "alphabet.txt")
        s = self.session("--no-python")
        s.keys("C-x", "C-f")
        self.assertEqual(s.state["input"], self.prefix)
        s.keys("a", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "alpha")
        self.assertNotIn("completions", s.state)
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["alpha.txt", "alphabet.txt"])
        self.assertEqual(s.state["completion_index"], -1)
        before = s.state["state_id"]
        s.keys("M-v", "n")
        self.assertEqual(s.state["completion_index"], 1)
        self.assertNotEqual(before, s.state["state_id"])
        self.assertEqual(s.text(), "original buffer")
        s.keys("RET")
        self.assertEqual(s.text(), "alphabet.txt")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.state["prompt"], "")
        self.assertEqual(len(s.state["panes"]), 1)

    def test_directory_selection_stays_in_prompt(self):
        (self.root / "archive").mkdir()
        self.files("archive/a b.txt", "apple")
        (self.root / "link").symlink_to("archive")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "a", "TAB", "M-v", "n", "RET")
        self.assertEqual(s.state["input"], self.prefix + "archive/")
        self.assertNotIn("completions", s.state)
        s.keys("a", " ", "TAB", "RET")
        self.assertEqual(s.text(), "archive/a b.txt")
        s.keys("C-x", "C-f", ".", ".", "TAB", "l", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "archive/../link/")
        s.keys("TAB")
        self.assertEqual(s.state["input"], self.prefix + "archive/../link/a b.txt")

    def test_unicode_boundaries_dotfiles_and_empty_prefix(self):
        self.files("éclair", "êta", ".hidden", ".helicopter", "日本 語")
        bad = os.fsencode(self.prefix) + b"a\xff"
        Path(os.fsdecode(bad)).touch()
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "TAB")
        self.assertEqual(s.state["input"], self.prefix)
        self.assertNotIn("completions", s.state)
        s.keys("TAB")
        self.assertEqual(s.state["completions"][:4], ["../", "./", ".helicopter", ".hidden"])
        self.assertEqual(s.state["completion_total"], 8)
        s.keys(".", "TAB")
        self.assertEqual(s.state["input"], self.prefix + ".h")
        s.keys("TAB")
        self.assertEqual(s.state["completions"], [".helicopter", ".hidden"])
        s.keys("C-g", "C-x", "C-f", "日", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "日本 語")
        self.assertEqual(s.state["input_point"], len(s.state["input"].encode()))

    def test_complete_component_around_point(self):
        self.files("fooAbar")
        (self.root / "subfolder").mkdir()
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"fobar", *(["C-b"] * 3), "TAB")
        self.assertEqual(s.state["input"], self.prefix + "fooAbar")
        self.assertEqual(s.state["input_point"], len(s.state["input"].encode()))
        s.keys("C-g", "C-x", "C-f", *"su/file", *(["C-b"] * 5), "TAB")
        self.assertEqual(s.state["input"], self.prefix + "subfolder/file")
        self.assertEqual(s.state["input_point"], len((self.prefix + "subfolder").encode()))

    def test_home_absolute_paste_and_ignored_extensions(self):
        self.files("demo.py", "demo.pyc", "demo.py~")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "~", "/", "d", "TAB")
        self.assertEqual(s.state["input"], "~/demo.py")
        s.keys("RET")
        self.assertEqual(s.text(), "demo.py")
        s.keys("C-x", "C-f", "/")
        self.assertEqual(s.state["input"], "/")
        s.keys("C-g", "C-x", "C-f")
        s.request("terminal_paste", text=self.prefix + "demo.pyc")
        s.keys("TAB", "RET")
        self.assertEqual(s.text(), "demo.pyc")

    def test_no_match_new_file_and_write_file(self):
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"not here", "TAB")
        self.assertEqual(s.state["message"], "No completions")
        self.assertEqual(s.state["input"], self.prefix + "not here")
        s.keys("RET")
        self.assertEqual(s.pane["path"], self.prefix + "not here")
        s.keys("C-x", "C-w", "C-a", "C-k", "~", "/", "o", "TAB")
        self.assertEqual(s.state["input"], "~/original")
        s.keys("C-g")
        self.assertEqual(self.original.read_text(), "original buffer")

    def test_paging_resize_dismiss_and_cancel(self):
        self.files(*(f"file{i:02}" for i in range(12)))
        s = self.session("--no-python")
        s.keys("C-x", "2", "C-x", "C-f", *"file", "?")
        self.assertEqual(s.state["completion_total"], 12)
        s.keys("TAB", "TAB")
        self.assertEqual(s.state["completions"], ["file10", "file11"])
        s.keys("M-v", "p")
        s.request("snapshot", rows=4, cols=8)
        self.assertEqual(s.state["completions"], ["file09"])
        s.keys("q")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.state["input"], self.prefix + "file")
        s.keys("TAB")
        s.request("insert", text="1")
        self.assertNotIn("completions", s.state)
        s.keys("TAB", "M-v", "C-g")
        self.assertEqual(s.state["prompt"], "")
        self.assertNotIn("completions", s.state)
        s.request("snapshot", rows=12, cols=90)
        self.assertEqual(len(s.state["panes"]), 2)
        self.assertEqual(s.text(), "original buffer")

    def test_dired_directory_prompt_filters_files(self):
        self.files("sample-file")
        (self.root / "sample-dir").mkdir()
        s = self.session()
        s.keys("C-x", "d", "s", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "sample-dir/")
        s.keys("RET")
        self.assertEqual(s.pane["mode"], "dired-mode")

    def test_relative_after_clearing_initial_directory(self):
        (self.root / "subdirectory").mkdir()
        self.files("subdirectory/target.txt")
        s = self.session()
        s.keys("C-x", "d", "C-a", "C-k", "s", "TAB")
        self.assertEqual(s.state["input"], "subdirectory/")
        s.keys("RET", "C-x", "C-f", "C-a", "C-k", "t", "TAB")
        self.assertEqual(s.state["input"], "target.txt")
        s.keys("RET")
        self.assertEqual(s.text(), "subdirectory/target.txt")

    def test_cancel_and_replace_a_save_prompt_without_stale_names(self):
        s = Session("--no-python")
        self.addCleanup(s.close)
        s.set("keep this")
        s.keys("C-x", "C-f")
        s.request("insert", text=self.prefix)
        s.keys("?")
        self.assertIn("completions", s.state)
        s.command("save-some-buffers")
        self.assertNotIn("completions", s.state)
        s.keys("y")
        s.request("insert", text=self.prefix)
        s.keys("?", "M-v", "C-g")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.text(), "keep this")
        self.assertEqual(self.original.read_text(), "original buffer")
        s.keys("C-x", "s", "y")
        s.request("insert", text=self.prefix + "scratch")
        s.keys("RET")
        self.assertEqual((self.root / "scratch").read_text(), "keep this")

    def test_terminal_list_and_redraw(self):
        # Both session helpers take the binary path from argv on import.
        saved = sys.argv[:]
        try:
            sys.argv[:] = [sys.argv[0], BINARY]
            from test_terminal_colors import Session as Terminal, TerminalModel
        finally:
            sys.argv[:] = saved
        self.files("place", "plant")
        terminal = Terminal(self.root, ("--no-python",), target=self.original, profile=False)
        self.addCleanup(terminal.close)
        terminal.keys(b"\x18\x06pla\t")
        screen = TerminalModel().feed(bytes(terminal.output))
        self.assertIn("*Completions*", screen.row_text(22))
        self.assertIn("place", screen.row_text(20))
        self.assertIn("plant", screen.row_text(21))
        self.assertTrue(screen.row_text(23).rstrip().endswith("/pla"))
        terminal.keys(b"\x1bvn")
        screen = TerminalModel().feed(bytes(terminal.output))
        self.assertIn("> plant", screen.row_text(21))
        terminal.keys(b"\x07")
        screen = TerminalModel().feed(bytes(terminal.output))
        self.assertNotIn("plant", screen.row_text(21))
        self.assertIn("original", screen.row_text(22))


if __name__ == "__main__":
    unittest.main(verbosity=2)
