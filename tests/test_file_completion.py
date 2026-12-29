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
        session.request("snapshot", rows=24, cols=80)
        return session

    def files(self, *names):
        for name in names:
            (self.root / name).write_text(name)

    def test_common_prefix_then_select_in_readonly_buffer(self):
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
        self.assertTrue(s.pane["readonly"])
        self.assertEqual(s.pane["mode"], "completion-list-mode")
        self.assertEqual(s.pane["name"], "*Completions*")
        self.assertTrue(s.text().endswith("2 possible completions:\nalpha.txt\nalphabet.txt"))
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

    def test_relative_tilde_choice_remains_literal(self):
        self.files("~")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "C-a", "C-k", "M-<up>")
        self.assertEqual(s.state["input"], "./~")
        s.keys("M-<up>", "M-<down>", "M-RET")
        self.assertEqual(s.text(), "~")
        (self.root / "~").unlink()
        (self.root / "~").mkdir()
        self.files("~/note")
        s.keys("C-x", "C-f", "C-a", "C-k", "M-<up>", "M-RET")
        self.assertEqual(s.state["input"], "./~/")
        s.keys("n", "TAB", "RET")
        self.assertEqual(s.text(), "~/note")

    def test_no_match_new_file_and_write_file(self):
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"not here", "TAB")
        self.assertEqual(s.state["message"], "No match")
        self.assertEqual(s.state["input"], self.prefix + "not here")
        s.keys("RET")
        self.assertEqual(s.pane["path"], self.prefix + "not here")
        s.keys("C-x", "C-w", "C-a", "C-k", "~", "/", "o", "TAB")
        self.assertEqual(s.state["input"], "~/original")
        s.keys("C-g")
        self.assertEqual(self.original.read_text(), "original buffer")

    def test_paging_resize_dismiss_and_cancel(self):
        self.files(*(f"files{i:03}" for i in range(220)))
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"files", "?")
        self.assertEqual(s.state["completion_total"], 220)
        self.assertEqual(s.state["completion_columns"], 7)
        self.assertEqual(s.state["panes"][-1]["height"], 18)
        self.assertEqual(s.state["completions"][-1], "files090")
        for start, top in [(0, 0), (77, 15), (182, 30), (0, 0)]:
            s.keys("TAB")
            self.assertEqual(s.state["completion_start"], start)
            self.assertEqual(s.state["panes"][-1]["top"], top)
            self.assertTrue(s.state["minibuffer_active"])
        s.keys("TAB", "M-v", "p")
        s.request("snapshot", rows=4, cols=8)
        self.assertEqual(s.state["completions"][s.state["completion_index"]], "files076")
        s.keys("q")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.state["input"], self.prefix + "files")
        s.request("snapshot", rows=24, cols=80)
        s.keys("TAB")
        s.request("insert", text="1")
        self.assertEqual(s.state["completion_total"], 220)
        s.keys("TAB")
        self.assertEqual(s.state["completion_total"], 100)
        s.keys("M-v", "C-g")
        self.assertEqual(s.state["prompt"], "Find file: ")
        s.keys("C-g")
        self.assertEqual(s.state["prompt"], "")
        self.assertNotIn("completions", s.state)
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(s.text(), "original buffer")

    def test_dired_mixed_listing_and_directory_only_creation(self):
        self.files("sample-file")
        (self.root / "sample-dir").mkdir()
        s = self.session()
        s.keys("C-x", "d", "s", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "sample-")
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["sample-dir/", "sample-file"])
        s.keys("C-g", "C-x", "d", "RET", "+", "s", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "sample-dir/")
        s.keys("C-g")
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
        self.assertEqual(s.state["prompt"], "File to save in: ")
        s.keys("C-g")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.text(), "keep this")
        self.assertEqual(self.original.read_text(), "original buffer")
        s.keys("C-x", "s", "y")
        s.request("insert", text=self.prefix + "scratch")
        s.keys("RET")
        self.assertEqual((self.root / "scratch").read_text(), "keep this")

    # Observed with GNU Emacs 30.1 -Q -nw under an 80x24 PTY.
    def test_consecutive_tab_on_exact_prefix_and_completed_directory(self):
        (self.root / "source").mkdir()
        self.files("source/apple", "source/banana", "alpha", "alpha2")
        s = self.session()
        s.keys("C-x", "C-f", "s", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "source/")
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["../", "./", "apple", "banana"])
        s.keys("C-g", "C-x", "C-f", *"alpha", "TAB")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.state["message"], "Complete, but not unique")
        # Don't reuse a stale scan for the second TAB.
        self.files("alpha3")
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["alpha", "alpha2", "alpha3"])
        s.keys("C-g", "C-x", "C-f", "a", "TAB", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "alpha")
        self.assertEqual(s.state["completions"], ["alpha", "alpha2", "alpha3"])

    def test_exact_directory_without_slash_and_empty_relative_input(self):
        (self.root / "app").mkdir()
        self.files("apple")
        s = self.session()
        s.keys("C-x", "C-f", *"app", "TAB")
        self.assertNotIn("completions", s.state)
        s.keys("TAB")
        self.assertEqual(s.state["completions"], ["app/", "apple"])
        s.keys("C-a", "C-k", "TAB")
        self.assertIn("original", s.state["completions"])
        s.keys("C-y", "RET")
        self.assertEqual(s.pane["mode"], "dired-mode")

    def test_partial_completion_uses_unique_parents_and_literal_priority(self):
        (self.root / "subfolder" / "deeper").mkdir(parents=True)
        self.files("subfolder/deeper/foo-bar.py", "subfolder/deeper/foo-baz.py")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"su/de/f-b", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "subfolder/deeper/foo-ba")
        s.keys("TAB", "M-v", "n", "RET")
        self.assertEqual(s.text(), "subfolder/deeper/foo-baz.py")
        self.files("subfolder/deeper/f-b.txt")
        s.keys("C-x", "C-f", *"f-b", "TAB")
        self.assertTrue(s.state["input"].endswith("/f-b.txt"))
        (self.root / "sugar").mkdir()
        s.keys("C-g", "C-x", "C-f")
        s.request("insert", text=self.prefix + "su/de/f-b")
        s.keys("TAB")
        self.assertEqual(s.state["input"], self.prefix + "su/de/f-b")
        self.assertNotIn("completions", s.state)

    def test_minibuffer_preview_replaces_directory_and_respects_tail(self):
        for name in ("project", "profile"):
            (self.root / name).mkdir()
        self.files("product", "project/target")
        s = self.session()
        s.keys("C-x", "C-f", *"pro", "M-<down>", "M-<down>")
        self.assertEqual(s.state["input"], self.prefix + "profile/")
        self.assertFalse(s.state["completion_focus"])
        s.keys("M-<down>", "M-RET")
        self.assertEqual(s.state["input"], self.prefix + "project/")
        self.assertNotIn("completions", s.state)
        s.keys("C-g", "C-x", "C-f", *"pro/target", *(["C-b"] * 7), "M-<up>")
        self.assertEqual(s.state["input"], self.prefix + "project/target")
        s.keys("M-<up>", "M-<down>", "M-RET", "RET")
        self.assertEqual(s.text(), "project/target")

    def test_missing_parent_expansion_respects_dangling_symlink(self):
        (self.root / "proj").symlink_to("missing")
        (self.root / "project").mkdir()
        self.files("project/note")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", *"proj/n", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "proj/n")
        self.assertNotIn("completions", s.state)
        (self.root / "proj").unlink()
        s.keys("TAB")
        self.assertEqual(s.state["input"], self.prefix + "project/note")

    def test_horizontal_grid_movement_and_focus_cancel(self):
        self.files(*(f"file{i}" for i in range(7)))
        s = self.session("--no-python")
        s.request("snapshot", rows=24, cols=80)
        s.keys("C-x", "C-f", *"file", "M-v")
        self.assertEqual(s.state["completion_columns"], 3)
        self.assertTrue(s.state["completion_focus"])
        s.keys("C-n", "TAB", "C-p")
        self.assertEqual(s.state["completion_index"], 1)
        s.keys("C-g")
        self.assertEqual(s.state["input"], self.prefix + "file")
        self.assertNotIn("completions", s.state)
        s.keys("?", "M-RET")
        self.assertEqual(s.state["message"], "No completion here")
        self.assertEqual(s.state["input"], self.prefix + "file")
        s.keys("M-v", "M->", "<backtab>", "RET")
        self.assertEqual(s.text(), "file6")

    def test_history_returns_to_utf8_draft_and_original_point(self):
        self.files("日本 語.txt")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "日", "TAB", "RET", "C-x", "C-f", *"草稿", "C-b", "M-p")
        self.assertEqual(s.state["input"], self.prefix + "日本 語.txt")
        s.keys("M-n")
        self.assertEqual(s.state["input"], self.prefix + "草稿")
        self.assertEqual(s.state["input_point"], len((self.prefix + "草").encode()))
        s.keys("<end>", "M-DEL")
        self.assertEqual(s.state["input"], self.prefix)
        s.keys("C-y", "M-b", "M-d")
        self.assertEqual(s.state["input"], self.prefix)
        s.keys("<up>", "RET")
        self.assertEqual(s.text(), "日本 語.txt")

    def test_relative_write_file_uses_same_base_as_tab(self):
        (self.root / "sibling").mkdir()
        s = self.session("--no-python")
        s.keys("C-x", "C-w", "C-a", "C-k", "s", "TAB")
        self.assertEqual(s.state["input"], "sibling/")
        s.keys(*"saved", "RET")
        self.assertEqual((self.root / "sibling/saved").read_text(), "original buffer")

    def test_name_prompts_share_selection_without_opening_paths(self):
        s = self.session("--no-python")
        for name in ("buf/one", "buf/two", "buf/three"):
            s.command("switch-to-buffer", name)
        s.keys("C-x", "b", *"buf/", "M-v", "n", "RET")
        self.assertEqual(s.pane["name"], "buf/three")
        s.keys("C-x", "b", *"two", "TAB", "RET")
        self.assertEqual(s.pane["name"], "buf/two")
        s.keys("M-x", *"forward-", "TAB", "TAB")
        self.assertEqual(s.state["completions"], ["forward-char", "forward-word"])
        s.keys("C-g", "M-x", *"g-l", "TAB")
        self.assertEqual(s.state["input"], "goto-line")

    def test_terminal_horizontal_preview_and_open(self):
        saved = sys.argv[:]
        try:
            sys.argv[:] = [sys.argv[0], BINARY]
            from test_terminal_colors import Session as Terminal, TerminalModel
        finally:
            sys.argv[:] = saved
        self.files("qa", "qb", "qc", "q日")
        t = Terminal(self.root, ("--no-python",), target=self.original, profile=False)
        self.addCleanup(t.close)
        t.keys(b"\x18\x06q\t")
        screen = TerminalModel().feed(bytes(t.output))
        self.assertIn("4 possible completions", screen.row_text(19))
        self.assertRegex(screen.row_text(20), r"qa +qb")
        self.assertRegex(screen.row_text(21), r"qc +q日")
        t.keys(b"\x1b[1;3A")
        screen = TerminalModel().feed(bytes(t.output))
        self.assertTrue(screen.row_text(23).rstrip().endswith("/q日"))
        self.assertEqual(screen.row, 23)
        t.keys(b"\x1bv")
        screen = TerminalModel().feed(bytes(t.output))
        self.assertEqual(screen.row, 21)
        t.keys(b"\x07\x07\x18\x06q\t\x1b[1;3B\x1b[1;3B\x1b\r")
        screen = TerminalModel().feed(bytes(t.output))
        self.assertIn("qb", screen.row_text(22))
        self.assertNotIn("*Completions*", screen.row_text(22))

    def test_abbreviated_and_quoted_names(self):
        self.files("hello world", "project_name.py", "foo-bar.txt", "where?.txt")
        s = self.session("--no-python")
        for prefix, name in (("h w", "hello world"), ("p_n", "project_name.py"),
                             ("f.t", "foo-bar.txt"), ("p*e.py", "project_name.py")):
            s.keys("C-x", "C-f", *prefix, "TAB")
            self.assertEqual(s.state["input"], self.prefix + name)
            s.keys("C-g")
        s.keys("C-x", "C-f", *"where", "C-q", "?", "TAB", "RET")
        self.assertEqual(s.text(), "where?.txt")

    def test_completion_window_keys_leave_real_splits_untouched(self):
        self.files("aa", "ab", "ac", "ad")
        for split in ("2", "3"):
            with self.subTest(split=split):
                s = self.session("--no-python")
                s.keys("C-x", split, "C-x", "o", "C-f")
                original = s.state["panes"]
                s.keys("C-x", "C-f", "a", "TAB")
                self.assertEqual(len(s.state["panes"]), 3)
                listing = s.state["panes"][-1]
                self.assertEqual((listing["x"], listing["y"], listing["width"], listing["height"]),
                                 (0, 16, 80, 7))
                self.assertEqual(listing["point"], 0)
                self.assertTrue(s.state["minibuffer_active"])
                for index in (0, 1, 2):
                    s.keys("C-x", "o")
                    self.assertFalse(s.state["minibuffer_active"])
                    self.assertEqual(s.pane["index"], index)
                self.assertEqual(s.pane["cursor_row"], 0)
                self.assertEqual(s.state["completion_index"], -1)
                s.keys("RET")
                self.assertEqual(s.state["message"], "No completion here")
                s.keys("TAB", "n")
                self.assertEqual((s.pane["cursor_col"], s.pane["cursor_row"]), (39, 4))
                s.keys("C-x", "o")
                self.assertTrue(s.state["minibuffer_active"])
                self.assertEqual(s.state["input"], self.prefix + "a")
                s.keys("M-v", "C-g")
                self.assertEqual(s.state["panes"], original)
                s.keys("M-v", "n", "RET")
                self.assertEqual(s.text(), "ab")
                self.assertEqual(s.pane["index"], 1)
                self.assertEqual(s.state["panes"][0]["id"], original[0]["id"])

    def test_bury_reopen_reuse_and_kill_list(self):
        self.files("apple", "apricot", "archive", "azalea")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "a", "TAB", "M-v", "n")
        saved = s.pane
        text = s.text()
        self.assertIn("apple \tapricot", text)
        s.keys("q", "C-g", "C-x", "b", *"*Completions*", "RET")
        self.assertEqual(s.pane["id"], saved["id"])
        self.assertEqual(s.pane["point"], saved["point"])
        self.assertEqual(s.text(), text)
        s.keys("n", "RET")
        self.assertEqual(s.state["message"], "Minibuffer is not active for completion")
        self.assertEqual(s.text(), "original buffer")
        s.keys("C-x", "C-f", "a", "TAB", "M-v")
        self.assertEqual(s.pane["id"], saved["id"])
        s.keys("z")
        self.assertFalse(s.state["minibuffer_active"])
        self.assertEqual(s.text(), "original buffer")
        s.keys("C-x", "o", "M-v")
        self.assertNotEqual(s.pane["id"], saved["id"])

    def test_stale_listing_uses_current_component_and_live_literal_names(self):
        self.files("apple", "apricot", "archive", "azalea")
        s = self.session()
        s.keys("C-x", "C-f", "a", "TAB", "z")
        self.assertEqual(s.state["completion_total"], 4)
        s.keys("M-v", "n", "RET")
        self.assertEqual(s.text(), "apricot")
        s.keys("C-x", "C-f", "a", "TAB", "z", "TAB")
        self.assertEqual(s.state["input"], self.prefix + "azalea")
        self.assertNotIn("completions", s.state)
        s.keys("C-g", "C-x", "C-f", "a", "TAB", "C-a", "C-k")
        s.request("terminal_paste", text="草稿")
        s.keys("M-v", "RET")
        self.assertEqual(s.text(), "apple")
        s.keys("C-x", "C-f", "a", "TAB", "x", "TAB")
        self.assertNotIn("completions", s.state)
        self.assertEqual(s.state["message"], "No match")

    def test_header_motion_candidate_motion_and_preview(self):
        self.files(*(f"entry{i}" for i in range(7)))
        s = self.session()
        s.keys("C-x", "C-f", *"entry", "M-v", "C-p")
        self.assertEqual(s.pane["cursor_row"], 3)
        self.assertEqual(s.state["completion_index"], -1)
        s.keys("n", "n", "<up>")
        self.assertEqual(s.state["completion_index"], 4)
        s.keys("<down>", "C-f")
        self.assertEqual(s.pane["cursor_col"], 27)
        s.keys("x")
        self.assertEqual(s.state["input"], self.prefix + "entry")
        self.assertTrue(s.state["completion_focus"])
        s.keys("M-<down>")
        self.assertTrue(s.state["completion_focus"])
        self.assertEqual(s.state["input"], self.prefix + "entry2")
        s.keys("M-<", "n", "M->", "RET")
        self.assertEqual(s.text(), "entry6")

    def test_body_editing_and_prompt_cancellation_are_independent(self):
        self.files("a1", "a2")
        s = self.session("--no-python")
        s.keys("C-x", "C-f", "a", "TAB", "C-x", "o", "C-e", "!", "C-g")
        self.assertEqual(s.text(), "original buffer!")
        self.assertEqual(s.state["input"], self.prefix + "a")
        s.keys("C-x", "o", "TAB")
        s.request("insert", text="!", expected=False)
        s.request("save", force=True, path=str(self.original), expected=False)
        s.request("set_text", text="!", expected=False)
        s.keys("C-x", "o", "C-g")
        self.assertEqual(s.text(), "original buffer!")
        self.assertEqual(self.original.read_text(), "original buffer")
        s.keys("C-/")
        self.assertEqual(s.text(), "original buffer")

    def test_name_collision_and_control_character_preservation(self):
        self.files("foo\t1", "foo\n2", "foo\x1b[31m")
        s = self.session("--no-python")
        s.command("switch-to-buffer", "*Completions*")
        s.set("keep")
        s.command("switch-to-buffer", "original")
        s.keys("C-x", "C-f", *"foo", "TAB", "M-v")
        self.assertEqual(s.pane["name"], "*Completions*<2>")
        self.assertEqual(s.pane["line_count"], 7)
        self.assertTrue(s.text().endswith("foo^I1\nfoo^J2\nfoo^[[31m"))
        s.keys("n", "RET")
        self.assertEqual(s.text(), "foo\n2")
        s.command("switch-to-buffer", "*Completions*")
        self.assertEqual(s.text(), "keep")

    def test_directory_candidate_then_dired(self):
        (self.root / "adir").mkdir()
        self.files("afile")
        s = self.session()
        s.keys("C-x", "C-f", "a", "TAB", "M-v", "RET")
        self.assertEqual(s.state["input"], self.prefix + "adir/")
        self.assertTrue(s.state["minibuffer_active"])
        self.assertNotIn("completions", s.state)
        s.keys("RET")
        self.assertEqual(s.pane["mode"], "dired-mode")

    def test_preview_anchor_survives_pure_minibuffer_motion(self):
        self.files("aa", "ab")
        s = self.session()
        s.keys("C-x", "C-f", "a", "TAB", "M-<down>", "C-a", "M-RET")
        self.assertEqual(s.text(), "aa")

    def test_page_motion_is_independent_of_request_batching(self):
        self.files(*(f"files{i:03}" for i in range(220)))
        selected = []
        for batch in (True, False):
            s = self.session("--no-python")
            s.keys("C-x", "C-f", *"files", "TAB", "<backtab>")
            self.assertEqual(s.state["completion_start"], 161)
            s.keys("<backtab>")
            self.assertEqual(s.state["completion_start"], 56)
            s.keys("C-g", "C-x", "C-f", *"files", "M-v")
            keys = ("M->", "M-v", "RET")
            if batch:
                s.keys(*keys)
            else:
                for key in keys:
                    s.keys(key)
            selected.append(s.text())
        self.assertEqual(selected, ["files126", "files126"])

    def test_window_changes_during_completion_are_temporary(self):
        self.files("aa", "ab")
        s = self.session("--no-python")
        s.keys("C-x", "3", "C-x", "o", "C-f")
        original = s.state["panes"]
        for change, count in (("0", 2), ("1", 1), ("2", 4), ("3", 4)):
            with self.subTest(change=change):
                s.keys("C-x", "C-f", "a", "TAB", "C-x", "o", "C-x", change)
                self.assertEqual(len(s.state["panes"]), count)
                for _ in range(count):
                    s.keys("C-x", "o")
                    if s.state["minibuffer_active"]:
                        break
                self.assertTrue(s.state["minibuffer_active"])
                s.keys("C-g")
                self.assertEqual(s.state["panes"], original)
        s.keys("C-x", "C-f", "a", "TAB", "M-v", "C-x", "1", "C-x", "o")
        self.assertTrue(s.state["minibuffer_active"])
        self.assertEqual(len(s.state["panes"]), 1)
        self.assertEqual(s.pane["name"], "*Completions*")
        s.keys("C-g")
        self.assertEqual(s.state["panes"], original)

    def test_tiny_resize_and_eight_editing_windows(self):
        self.files("aa", "ab")
        s = self.session("--no-python")
        s.request("snapshot", rows=80, cols=200)
        for _ in range(3):
            for _ in range(len(s.state["panes"])):
                s.keys("C-x", "3", "C-x", "o", "C-x", "o")
        before = s.state["panes"]
        self.assertEqual(len(before), 8)
        s.keys("C-x", "C-f", "a", "M-v")
        self.assertEqual(len(s.state["panes"]), 9)
        for rows in (4, 2, 1, 3, 10, 24):
            s.request("snapshot", rows=rows, cols=8)
            self.assertEqual(s.pane["name"], "*Completions*")
            self.assertTrue(all(0 <= p["y"] <= p["y"] + p["height"] < rows
                                for p in s.state["panes"]))
        s.keys("C-g", "C-g")
        s.request("snapshot", rows=80, cols=200)
        self.assertEqual(s.state["panes"], before)

    def test_parked_panes_track_utf8_edits(self):
        self.files("aa", "ab")
        s = self.session("--no-python")
        s.keys("C-x", "3", "C-x", "o", "C-f", "C-x", "C-f", "a", "TAB",
               "C-x", "o", "C-x", "1", "日", "C-x", "o", "C-g")
        self.assertEqual(s.text(), "日original buffer")
        self.assertEqual([p["point"] for p in s.state["panes"]], [3, 4])
        self.assertEqual(s.pane["index"], 1)

    def test_utf8_edit_before_first_temporary_window_change(self):
        self.files("aa", "ab")
        s = self.session("--no-python")
        s.keys("C-x", "3", "C-x", "o", "C-f", "C-x", "C-f", "a", "TAB",
               "C-x", "o", "日", "C-x", "1", "C-x", "o", "C-g")
        self.assertEqual([p["point"] for p in s.state["panes"]], [3, 4])
        self.assertEqual(s.pane["index"], 1)
        s.keys("!")
        self.assertEqual(s.text(), "日o!riginal buffer")

    def test_parked_panes_track_line_ending_undo_redo(self):
        self.files("aa", "ab")
        self.original.write_text("a\n日\nx")
        for key, text, points in (("C-/", "a\n日\nx", [2, 5]),
                                  ("C-?", "a\r\n日\r\nx", [3, 6])):
            with self.subTest(key=key):
                s = self.session("--no-python")
                s.request("point", byte=2)
                s.command("set-line-ending", "crlf")
                if key == "C-?":
                    s.command("undo")
                s.keys("C-x", "3", "C-x", "o", "C-f")
                s.keys("C-x", "C-f", "a", "TAB", "C-x", "o", "C-x", "1",
                       key, "C-x", "o", "C-g")
                self.assertEqual(s.text(), text)
                self.assertEqual([p["point"] for p in s.state["panes"]], points)
                self.assertEqual(s.pane["index"], 1)

    def test_reopened_list_is_readonly_from_python_and_cannot_be_saved(self):
        self.files("aa", "ab")
        config = self.root / "config.py"
        config.write_text("from cpymacs import api\n"
                          "api.add_command('unlock', lambda a: a.set_option('read_only', False))\n")
        s = self.session("--config", config)
        s.keys("C-x", "C-f", "a", "M-v", "C-g", "C-g")
        s.command("switch-to-buffer", "*Completions*")
        s.command("unlock", expected=False)
        s.command("toggle-read-only", expected=False)
        s.request("save", path=str(self.original), force=True, expected=False)
        self.assertTrue(s.pane["readonly"])
        self.assertEqual(self.original.read_text(), "original buffer")

    def test_cpydiff_replies_restore_original_panes_before_callbacks(self):
        self.files("ab-left", "ab-right")
        s = self.session()
        s.keys("M-x", *"ediff", "RET", "a", "M-v", "RET")
        self.assertIn("File B", s.state["prompt"])
        self.assertEqual(len(s.state["panes"]), 1)
        s.keys("a", "M-v", "n", "RET")
        self.assertIn("Ediff 1/1", s.state["message"])
        self.assertNotIn("completions", s.state)
        self.assertFalse(any(p["mode"] == "completion-list-mode" for p in s.state["panes"]))
        s.keys("q")
        self.assertEqual(s.text(), "original buffer")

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
        self.assertEqual((screen.row, screen.col), (21, 0))
        self.assertTrue(screen.row_text(21).startswith("plant"))
        terminal.keys(b"\x07")
        screen = TerminalModel().feed(bytes(terminal.output))
        self.assertNotIn("plant", screen.row_text(21))
        self.assertTrue(screen.row_text(23).rstrip().endswith("/pla"))
        terminal.keys(b"\x07")
        screen = TerminalModel().feed(bytes(terminal.output))
        self.assertIn("original", screen.row_text(22))


if __name__ == "__main__":
    unittest.main(verbosity=2)
