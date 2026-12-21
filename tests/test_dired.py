#!/usr/bin/env python3
"""Exercise the bundled Dired through real backend commands and keystrokes."""
import os
from pathlib import Path
import tempfile
import unittest

from test_integration import Session


class DiredTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cpymacs-dired-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "作業 dir"
        self.root.mkdir()
        self.first = self.root / "a.txt"
        self.second = self.root / "b.txt"
        self.first.write_text("one")
        self.second.write_text("two")
        self.child = self.root / "子 dir"
        self.child.mkdir()
        (self.child / "日本 語.py").write_text("print(1)")

    def start(self, *args):
        self.s = s = Session(*(args or [self.root]))
        self.addCleanup(s.close)
        return s

    def at(self):
        return self.s.text().encode()[self.s.pane["point"]:].decode().split("\n")[0]

    def marks(self):
        return [line[0] for line in self.s.text().splitlines()[4:]]

    def test_command_line_and_find_file_roundtrip(self):
        s = self.start()
        self.assertEqual(s.pane["mode"], "dired-mode")
        self.assertTrue(s.pane["readonly"])
        self.assertFalse(s.pane["modified"])
        self.assertEqual(self.at(), "a.txt")
        s.request("insert", text="!", expected=False)
        s.command("toggle-read-only", expected=False)
        s.command("force-save-buffer", str(self.root/"listing"), expected=False)
        self.assertFalse((self.root/"listing").exists())
        parent = s.pane["id"]
        s.keys("C-x", "C-f", "子", "TAB")
        self.assertEqual(s.state["input"], str(self.child) + "/")
        s.keys("RET")
        self.assertEqual(self.at(), "日本 語.py")
        s.keys("RET")
        self.assertEqual(s.pane["mode"], "python-mode")
        s.keys("C-x", "C-j", "^")
        self.assertEqual(s.pane["id"], parent)
        self.assertEqual(self.at(), "子 dir")
        s.keys("q")
        self.assertEqual(self.at(), "日本 語.py")

    def test_interactive_directory_only_tab_and_jump(self):
        (self.root / "子 file").touch()
        s = self.start(self.second)
        s.keys("C-x", "d", "子", "TAB")
        self.assertEqual(s.state["input"], str(self.child) + "/")
        s.keys("C-g", "C-x", "C-j")
        self.assertEqual(self.at(), "b.txt")
        s.keys("q")
        self.assertEqual(s.text(), "two")
        s.keys("M-x", *"dired", "RET", "RET")
        self.assertEqual(s.pane["mode"], "dired-mode")
        s.keys("j", "子", " ", "d", "TAB", "RET")
        self.assertEqual(self.at(), "子 dir")

    def test_ediff_two_marks_or_one_prompt(self):
        s = self.start()
        s.keys("m", "m", "=")
        self.assertEqual(s.pane["mode"], "cpydiff-mode")
        s.keys("q")
        self.assertEqual(s.pane["mode"], "dired-mode")
        s.keys("U", "j", "a", "TAB", "RET", "=", "b", "TAB", "RET")
        self.assertEqual(s.pane["mode"], "cpydiff-mode")
        s.keys("q")
        self.assertEqual(s.pane["mode"], "dired-mode")
        self.assertEqual(self.first.read_text(), "one")
        self.assertEqual(self.second.read_text(), "two")

    def test_no_nameless_buffer_or_save_prompt_for_a_directory(self):
        s = self.start()
        s.keys("C-x", "C-f", *"absent/", "RET", expected=False)
        self.assertIn("does not exist", s.state["message"])
        self.assertEqual(s.pane["mode"], "dired-mode")
        s.keys("C-x", "C-s", expected=False)
        self.assertFalse(s.state["prompt"])
        s.keys("n", "n", "o")
        self.assertEqual(len(s.state["panes"]), 2)
        s.keys("q")
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(self.at(), self.child.name)

    def test_other_window_preview_and_quit(self):
        s = self.start(self.first)
        s.request("insert", text="unsaved ")
        s.keys("C-x", "4", "d", "RET")
        self.assertEqual(len(s.state["panes"]), 2)
        s.keys("v")
        self.assertTrue(s.pane["readonly"])
        self.assertEqual(s.text(), "unsaved one")
        s.keys("q")
        self.assertEqual(self.at(), "a.txt")
        s.keys("n", "C-o")
        self.assertEqual(self.at(), "b.txt")
        self.assertEqual(s.state["panes"][0]["path"], str(self.second))
        s.keys("o")
        self.assertEqual(s.text(), "two")
        s.keys("C-x", "o", "q")
        self.assertEqual(len(s.state["panes"]), 1)
        s.keys("C-x", "4", "f", "a", "TAB", "RET")
        self.assertEqual(s.text(), "unsaved one")
        self.assertTrue(s.pane["modified"])

    def test_preview_on_disk_does_not_visit_or_edit(self):
        s = self.start()
        s.keys("v")
        self.assertEqual(s.text(), "one")
        s.request("insert", text="!", expected=False)
        s.keys("q", "D")
        self.assertIn("Delete a.txt", s.state["prompt"])
        s.keys("C-g")
        self.assertEqual(self.first.read_text(), "one")

    def test_sort_details_mark_undo_and_refresh(self):
        s = self.start()
        s.keys("m", "d")
        self.assertEqual(self.marks(), ["*", "D", " "])
        s.keys("t")
        self.assertEqual(self.marks(), [" ", "D", "*"])
        s.keys("C-/")
        self.assertEqual(self.marks(), ["*", "D", " "])
        s.keys("DEL")
        self.assertEqual(self.at(), "b.txt")
        self.assertEqual(self.marks(), ["*", " ", " "])
        s.keys("(", "s", "g")
        self.assertIn("* a.txt", s.text().splitlines())
        self.assertEqual(self.at(), "b.txt")
        s.keys("s", "U", "p", "C-u", "2", "m")
        self.assertEqual(self.marks(), ["*", "*", " "])
        s.keys("U", "*", "/")
        self.assertEqual(self.marks(), [" ", " ", "*"])
        s.keys("U", "M-2", "p", "C-SPC", "n", "m")
        self.assertEqual(self.marks(), ["*", "*", " "])

    def test_regex_mark_multiple_copy_and_kill_ring(self):
        s = self.start()
        s.keys("%", "m", *r"\.txt$", "RET", "C")
        self.assertIn("2 files", s.state["prompt"])
        s.keys("子", "TAB", "RET")
        self.assertEqual((self.child / self.first.name).read_text(), "one")
        self.assertEqual((self.child / self.second.name).read_text(), "two")
        s.keys("w", "q", "C-y")
        self.assertEqual(s.text(), "a.txt b.txt")
        s.keys("C-x", "b", "RET", "U", "C-u", "w", "q", "C-y")
        self.assertIn(str(self.first), s.text())

    def test_rename_copy_mkdir_and_link(self):
        s = self.start()
        s.keys("R", *"あ い", "RET")
        self.assertEqual(self.at(), "あ い")
        self.assertFalse(self.first.exists())
        renamed = self.root / "あ い"
        s.keys("C", *"b.txt", "RET")
        self.assertIn("already exists", s.state["message"])
        self.assertEqual(self.second.read_text(), "two")
        s.keys("C", *"copy", "RET")
        self.assertEqual((self.root / "copy").read_text(), "one")
        self.assertEqual(self.at(), "copy")
        s.keys("S", *"symbol", "RET")
        self.assertEqual((self.root / "symbol").resolve(), self.root / "copy")
        s.keys("j", "あ", "TAB", "RET", "H", *"hard", "RET")
        self.assertTrue(renamed.samefile(self.root / "hard"))
        s.keys("+", *"empty", "RET")
        self.assertTrue((self.root / "empty").is_dir())
        self.assertEqual(self.at(), "empty")
        self.assertFalse(s.pane["modified"])

    def test_flagged_confirm_cancel_and_delete(self):
        s = self.start()
        s.keys("m", "d", "x")
        self.assertIn("Delete b.txt", s.state["prompt"])
        s.request("terminal_paste", text="yes", expected=False)
        s.request("open", path=str(self.first), expected=False)
        s.request("point", byte=0, expected=False)
        s.keys("C-g")
        self.assertFalse(s.state["prompt"])
        s.keys("x", "y", "RET")
        self.assertTrue(self.second.exists())
        s.keys("x", *"yes", "RET")
        self.assertFalse(self.second.exists())
        self.assertTrue(self.first.exists())
        s.keys("D", *"yes", "RET")
        self.assertFalse(self.first.exists())
        self.assertTrue(self.child.exists())

    def test_delete_tree_requires_second_confirmation_and_preserves_link_target(self):
        (self.child / "outside").symlink_to(self.first)
        s = self.start()
        s.keys("n", "n", "D", *"yes", "RET")
        self.assertIn("Recursively", s.state["prompt"])
        s.keys("C-g")
        self.assertTrue(self.child.exists())
        s.keys("D", *"yes", "RET", *"yes", "RET")
        self.assertFalse(self.child.exists())
        self.assertEqual(self.first.read_text(), "one")

    def test_stale_flags_and_visited_buffers(self):
        s = self.start()
        s.keys("d", "x")
        self.second.replace(self.first)
        s.keys(*"yes", "RET")
        self.assertIn("changed", s.state["message"])
        self.assertEqual(self.first.read_text(), "two")
        s.keys("g", "x")
        self.assertEqual(s.state["message"], "No deletions requested")
        s.request("open", path=str(self.first))
        s.request("insert", text="unsaved")
        s.keys("C-x", "C-j", "D")
        self.assertIn("visited", s.state["message"])
        s.keys("R", *"move", "RET")
        self.assertIn("visited", s.state["message"])
        self.assertEqual(self.first.read_text(), "two")
        s.keys("RET")
        self.assertEqual(s.text(), "unsavedtwo")

    def test_escaped_names_and_dangling_symlinks(self):
        special = self.root / "-a\nD  fake\x1b"
        special.write_text("original")
        dangling = self.root / "broken"
        dangling.symlink_to("missing")
        raw = os.fsencode(self.root) + b"/bad-\xff"
        Path(os.fsdecode(raw)).touch()
        s = self.start()
        self.assertEqual(len(s.text().splitlines()), 10)
        self.assertIn(r"-a\nD  fake\x1b", self.at())
        self.assertIn("broken -> missing", s.text())
        s.keys("R", *"normal", "RET")
        self.assertEqual((self.root / "normal").read_text(), "original")
        s.keys("*", "@", "D", *"yes", "RET")
        self.assertFalse(dangling.is_symlink())
        self.assertTrue(os.path.exists(raw))

    def test_empty_directory_and_protected_dot_entries(self):
        empty = self.root / "empty"
        empty.mkdir()
        s = self.start(empty)
        s.keys("*", "s", "D")
        self.assertFalse(s.state["prompt"])
        s.keys("^")
        self.assertEqual(self.at(), "empty")
        s.keys("RET", "C-x", "C-j")
        self.assertEqual(self.at(), "empty")


if __name__ == "__main__":
    unittest.main()
