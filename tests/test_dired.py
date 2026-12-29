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

    def test_interactive_mixed_tab_and_jump(self):
        (self.root / "子 file").touch()
        s = self.start(self.second)
        s.request("snapshot", rows=24, cols=80)
        s.keys("C-x", "d", "子", "TAB")
        self.assertEqual(s.state["input"], str(self.root / "子 "))
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["子 dir/", "子 file"])
        s.keys("d", "TAB")
        self.assertEqual(s.state["input"], str(self.child) + "/")
        s.keys("C-g", "C-x", "C-j")
        self.assertEqual(self.at(), "b.txt")
        s.keys("q")
        self.assertEqual(s.text(), "two")
        s.keys("M-x", *"dired", "RET", "RET")
        self.assertEqual(s.pane["mode"], "dired-mode")
        s.keys("j", "子", " ", "d", "TAB", "RET")
        self.assertEqual(self.at(), "子 dir")
        s.keys("+", "子", "TAB")
        self.assertEqual(s.state["input"], str(self.child) + "/")
        s.keys("C-g", "M-2", "p", "m", "m", "C", "子", "TAB")
        self.assertEqual(s.state["input"], str(self.child) + "/")
        s.keys("C-g")

    def test_single_file_dired_has_private_marks_and_jump_target(self):
        s = self.start()
        full = s.pane["id"]
        s.keys("d", "C-x", "d", "b", "TAB", "RET")
        single = s.pane["id"]
        self.assertNotEqual(full, single)
        self.assertEqual(self.marks(), [" "])
        self.assertEqual(self.at(), "b.txt")
        s.keys("x")
        self.assertFalse(s.state["prompt"])
        s.keys("m", "g", "^")
        self.assertEqual(s.pane["id"], full)
        self.assertEqual(self.at(), "b.txt")
        self.assertEqual(self.marks(), ["D", " ", " "])
        s.keys("q")
        self.assertEqual(s.pane["id"], single)
        self.assertEqual(self.marks(), ["*"])
        s.keys("C-x", "C-j")
        self.assertEqual(s.pane["id"], full)
        self.assertEqual(self.at(), "b.txt")

    def test_glob_refresh_delete_and_dotfiles(self):
        hidden = self.root / ".secret.txt"
        hidden.write_text("private")
        extra = self.root / "c.txt"
        unrelated = self.root / "notes.py"
        unrelated.write_text("unrelated")
        s = self.start()
        full = s.pane["id"]
        s.keys("d", "C-x", "4", "d", *"*.txt", "RET")
        self.assertEqual(len(s.state["panes"]), 2)
        self.assertEqual(self.marks(), [" ", " "])
        self.assertNotIn(hidden.name, s.text())
        self.assertNotIn(unrelated.name, s.text())
        extra.touch()
        s.keys("m", "g")
        self.assertEqual(self.marks(), ["*", " ", " "])
        s.keys("*", "s", "D")
        self.assertIn("3 files", s.state["prompt"])
        s.keys(*"yes", "RET", "g", "M-2", "D")
        self.assertEqual(self.marks(), [])
        self.assertFalse(s.state["prompt"])
        for path in (self.first, self.second, extra):
            self.assertFalse(path.exists())
        self.assertEqual(hidden.read_text(), "private")
        self.assertEqual(unrelated.read_text(), "unrelated")
        self.assertTrue(self.child.is_dir())
        s.keys("q")
        self.assertEqual(s.pane["id"], full)
        self.assertEqual(len(s.state["panes"]), 1)
        s.keys("C-x", "d", *".*.txt", "RET")
        self.assertEqual(self.marks(), [" "])
        self.assertEqual(self.at(), hidden.name)

    def test_literal_precedes_glob_even_after_removal(self):
        literal = self.root / "*.txt"
        literal.write_text("literal")
        s = self.start()
        s.keys("C-x", "d", *"*.txt", "RET")
        single = s.pane["id"]
        self.assertEqual(self.at(), literal.name)
        self.assertEqual(self.marks(), [" "])
        s.keys("m", "R", *"renamed", "RET", "g", "*", "s", "D")
        self.assertFalse(s.state["prompt"])
        self.assertEqual(self.marks(), [])
        self.assertEqual((self.root / "renamed").read_text(), "literal")
        s.keys("C-x", "d", *"*.txt", "RET")
        self.assertNotEqual(s.pane["id"], single)
        self.assertEqual(self.marks(), [" ", " "])

    def test_literal_dangling_link_and_empty_glob(self):
        broken = self.root / "link*"
        broken.symlink_to("missing")
        (self.root / "link2").touch()
        s = self.start()
        s.keys("C-x", "d", *"link*", "RET")
        self.assertEqual(self.marks(), [" "])
        self.assertEqual(self.at(), "link* -> missing")
        s.keys("C-x", "d", *"*.csv", "RET")
        self.assertEqual(self.marks(), [])
        s.keys("*", "s", "D")
        self.assertFalse(s.state["prompt"])
        (self.root / "new.csv").touch()
        s.keys("g")
        self.assertEqual(self.marks(), [" "])
        self.assertIn("new.csv", s.text())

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

    def test_replacement_after_confirmation_aborts_whole_batch(self):
        # Reproduce the gap between the UI's last check and batch preflight
        # without relying on a timing-sensitive background writer.
        config = self.root.parent / "writer.py"
        config.write_text("""\
from dired import operations
def replace_last(func):
    def wrapped(paths, *args, **kwargs):
        victim = paths[-1]
        (victim.parent / "replacement").replace(victim)
        return func(paths, *args, **kwargs)
    return wrapped
for name in ("delete", "transfer", "links"):
    setattr(operations, name, replace_last(getattr(operations, name)))
""")
        s = self.start("--config", config, self.root)
        for action in "DRCHSY":
            with self.subTest(action=action):
                (self.root / "replacement").write_text("new")
                s.keys("g", "U", "j", *self.first.name, "RET", "m", "m", action)
                s.keys(*("yes" if action == "D" else self.child.name), "RET")
                self.assertIn("changed", s.state["message"])
                self.assertEqual(self.first.read_text(), "one")
                self.assertEqual(self.second.read_text(), "new")
                self.assertEqual([p.name for p in self.child.iterdir()], ["日本 語.py"])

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

    def test_directory_motion_focus_and_other_window(self):
        (self.child / "a").touch()
        s = self.start()
        s.keys(">")
        self.assertEqual(self.at(), self.child.name)
        s.keys("<")
        self.assertEqual(self.at(), "..")
        s.keys(">", "e", "n")
        self.assertEqual(self.at(), "日本 語.py")
        s.keys("M-2", "p", "RET")
        self.assertEqual(self.at(), self.child.name)
        s.keys("RET")
        self.assertEqual(self.at(), "..")
        s.keys("n", "n", "C-u", "^")
        self.assertEqual(len(s.state["panes"]), 2)
        self.assertEqual(self.at(), self.child.name)
        s.keys("q")
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(self.at(), "日本 語.py")
        s.keys("C-u", "C-x", "C-j", *"../b", "TAB", "RET")
        self.assertEqual(self.at(), "b.txt")

    def test_find_file_other_window_missing_directory(self):
        s = self.start()
        s.keys("C-x", "4", "f", *"missing/", "RET")
        self.assertIn("does not exist", s.state["message"])
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(self.at(), "a.txt")
        s.keys("C-x", "4", "f", "子", "TAB", "RET", "q")
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(self.at(), "a.txt")

    def test_alternate_directory_preserves_quit_target(self):
        s = self.start(self.first)
        s.keys("C-x", "4", "d", "RET", ">", "a")
        self.assertEqual(self.at(), "日本 語.py")
        s.keys("q")
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(s.text(), "one")

    def test_marked_motion_wrap_count_and_unmark(self):
        s = self.start()
        s.keys("m", "m", "*", "N")
        self.assertIn("2 marked files (6 bytes)", s.state["message"])
        s.keys("*", "C-n")
        self.assertEqual(self.at(), "a.txt")
        s.keys("M-{")
        self.assertEqual(self.at(), "b.txt")
        s.keys("n", "M-2", "*", "C-p")
        self.assertEqual(self.at(), "a.txt")
        s.keys("M--", "M-{")
        self.assertEqual(self.at(), "b.txt")
        s.keys("d", "*", "?", "D", "RET")
        self.assertEqual(self.marks(), ["*", " ", " "])
        s.keys("*", "DEL", "*", "DEL")
        self.assertEqual(self.marks(), [" ", " ", " "])

    def test_region_filters_regexp_delete_and_prefix(self):
        backup = self.root / "tmp~"
        backup.touch()
        autosave = self.root / "#tmp#"
        autosave.touch()
        s = self.start()
        s.keys("#", "~", "%", "d", *r"^b\.txt$", "RET")
        self.assertEqual(self.marks(), ["D", " ", "D", "D", " "])
        s.keys("C-u", "#", "C-u", "~")
        self.assertEqual(self.marks(), [" ", " ", "D", " ", " "])
        s.keys("C-SPC", "n", "t")
        self.assertEqual(self.marks(), ["*", "*", "D", " ", " "])
        s.keys("C-u", "%", "m", *r"\.txt$", "RET")
        self.assertEqual(self.marks(), ["*", " ", " ", " ", " "])
        s.keys("*", "/", "C-u", "*", "/")
        self.assertEqual(self.marks(), ["*", " ", " ", " ", " "])
        self.assertTrue(backup.exists() and autosave.exists())

    def test_regexp_repeat_overflow_leaves_flags_and_input_usable(self):
        s = self.start()
        s.keys("m", "%", "d", *"b{99999999999}", "RET")
        self.assertFalse(s.state["prompt"])
        self.assertTrue(s.state["message"])
        self.assertEqual(self.marks(), ["*", " ", " "])
        s.keys("%", "d", "^", "b", "RET")
        self.assertEqual(self.marks(), ["*", "D", " "])

    def test_prefix_overrides_marks_including_explicit_one(self):
        s = self.start()
        s.keys("m", "M-1", "D")
        self.assertIn("Delete b.txt", s.state["prompt"])
        s.keys("C-g", "C-u", "D")
        self.assertIn("Delete b.txt", s.state["prompt"])
        s.keys("C-g", "M--", "D")
        self.assertIn("Delete a.txt", s.state["prompt"])
        s.keys("C-g", "M-0", "D")
        self.assertFalse(s.state["prompt"])
        s.keys("p", "M-2", "C", "子", "TAB", "RET")
        self.assertEqual((self.child / self.first.name).read_text(), "one")
        self.assertEqual((self.child / self.second.name).read_text(), "two")
        s.keys("D")
        self.assertIn("Delete a.txt", s.state["prompt"])
        s.keys("C-g")
        self.assertTrue(self.first.exists() and self.second.exists())

    def test_kill_lines_undo_and_selective_redisplay(self):
        s = self.start()
        s.keys("k")
        self.assertEqual(self.at(), "a.txt")
        s.keys("m", "m", "k")
        self.assertEqual(self.at(), self.child.name)
        self.assertNotIn("a.txt", s.text())
        self.assertNotIn("b.txt", s.text())
        self.assertTrue(self.first.exists() and self.second.exists())
        s.keys("C-/")
        self.assertEqual(self.marks(), ["*", "*", " "])
        s.keys("U", "p", "M-1", "k")
        extra = self.root / "new"
        extra.touch()
        self.first.unlink()
        s.keys("p", "l")
        self.assertNotIn("a.txt", s.text())
        self.assertNotIn("b.txt", s.text())
        self.assertNotIn("new", s.text())
        s.keys("g")
        self.assertIn("b.txt", s.text())
        self.assertIn("new", s.text())

    def test_kill_lines_undo_never_retargets_flag_after_replacement(self):
        s = self.start()
        s.keys("d", "p", "M-1", "k")
        self.second.replace(self.first)
        s.keys("C-/", "x")
        self.assertIn("changed", s.state["message"])
        self.assertFalse(s.state["prompt"])
        self.assertEqual(self.first.read_text(), "two")

    def test_relative_symlinks_with_multiple_files(self):
        s = self.start()
        s.keys("m", "m", "Y", "子", "TAB", "RET")
        for source in [self.first, self.second]:
            target = self.child / source.name
            self.assertEqual(target.readlink(), Path("..") / source.name)
            self.assertEqual(target.resolve(), source)

    def test_multi_name_kill_ring_quotes_spaces(self):
        s = self.start()
        s.keys("*", "s", "w", "q", "C-y")
        self.assertEqual(s.text(), 'a.txt b.txt "子 dir"')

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
