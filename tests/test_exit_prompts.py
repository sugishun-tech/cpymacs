#!/usr/bin/env python3
"""Emacs-compatible save/close decisions and loss-prevention regressions."""
from pathlib import Path
import tempfile
import unittest

from test_integration import Session


CHOICES = "(y, n, !, ., q, C-r, C-f, d or C-h) "
FINAL = "Modified buffers exist; exit anyway? (yes or no) "


class ExitPrompts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cpymacs-close-")
        self.directory = Path(self.temp.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temp.cleanup()

    def session(self, *args):
        session = Session(*args)
        self.sessions.append(session)
        return session

    def file(self, name="sample.txt", content="old\n"):
        path = self.directory / name
        path.write_text(content)
        return path

    def changed_file(self, name="sample.txt", content="new\n"):
        path = self.file(name)
        session = self.session(path)
        session.set(content)
        return session, path

    def quit_prompt(self, session, path):
        session.keys("C-x", "C-c")
        self.assertEqual(session.state["prompt"], f"Save file {path}? {CHOICES}")
        self.assertFalse(session.state["quit"])

    def test_save_prompt_and_all_yes_aliases(self):
        for index, key in enumerate(("y", "Y", " ", "SPC", "!", ".")):
            with self.subTest(key=key):
                session, path = self.changed_file(f"yes-{index}.txt")
                self.quit_prompt(session, path)
                session.keys(key)
                self.assertTrue(session.state["quit"])
                self.assertEqual(path.read_text(), "new\n")

    def test_all_skip_aliases_require_full_discard_confirmation(self):
        for index, key in enumerate(("n", "N", "DEL", "q", "RET")):
            with self.subTest(key=key):
                session, path = self.changed_file(f"skip-{index}.txt")
                self.quit_prompt(session, path)
                session.keys(key)
                self.assertEqual(session.state["prompt"], FINAL)
                self.assertFalse(session.state["quit"])
                session.keys("y", "RET")
                self.assertFalse(session.state["quit"])
                self.assertEqual(session.state["message"], "Please answer yes or no.")
                session.keys("y", "e", "s", "RET")
                self.assertTrue(session.state["quit"])
                self.assertEqual(path.read_text(), "old\n")

    def test_no_and_control_g_cancel_without_changing_text(self):
        session, path = self.changed_file()
        for keys in (("n", "o", "RET"), ("C-g",)):
            with self.subTest(keys=keys):
                self.quit_prompt(session, path)
                session.keys("n")
                session.keys(*keys)
                self.assertEqual(session.state["prompt"], "")
                self.assertFalse(session.state["quit"])
                self.assertEqual(session.text(), "new\n")
                self.assertTrue(session.pane["modified"])
        self.quit_prompt(session, path)
        session.keys("C-g")
        self.assertEqual(session.state["message"], "Quit")

    def test_skip_then_save_keeps_final_confirmation_for_skipped_file(self):
        session, first = self.changed_file("first.txt", "first new\n")
        second = self.file("second.txt")
        session.request("open", path=str(second))
        session.set("second new\n")
        self.quit_prompt(session, second)
        session.keys("n")
        self.assertEqual(session.state["prompt"], f"Save file {first}? {CHOICES}")
        session.keys("y")
        self.assertEqual(session.state["prompt"], FINAL)
        self.assertFalse(session.state["quit"])
        self.assertEqual(first.read_text(), "first new\n")
        self.assertEqual(second.read_text(), "old\n")
        session.keys("n", "o", "RET")
        self.assertEqual(session.pane["path"], str(second))

    def test_save_all_and_dot_have_distinct_multi_buffer_effects(self):
        for key in ("!", "."):
            with self.subTest(key=key):
                session, first = self.changed_file(f"first-{ord(key)}.txt", "first new\n")
                second = self.file(f"second-{ord(key)}.txt")
                session.request("open", path=str(second))
                session.set("second new\n")
                self.quit_prompt(session, second)
                session.keys(key)
                self.assertEqual(second.read_text(), "second new\n")
                if key == "!":
                    self.assertTrue(session.state["quit"])
                    self.assertEqual(first.read_text(), "first new\n")
                else:
                    self.assertEqual(session.state["prompt"], FINAL)
                    self.assertFalse(session.state["quit"])
                    self.assertEqual(first.read_text(), "old\n")
                    session.keys("C-g")

    def test_unnamed_save_resumes_query_and_cancel_preserves_buffer(self):
        session = self.session()
        session.set("scratch text\n")
        session.keys("C-x", "C-c", "y")
        self.assertEqual(session.state["prompt"], "File to save in: ")
        session.keys("C-g")
        self.assertFalse(session.state["quit"])
        self.assertEqual(session.text(), "scratch text\n")
        session.keys("C-x", "C-c", "y")
        path = self.directory / "scratch.py"
        session.request("insert", text=str(path))
        session.keys("RET")
        self.assertTrue(session.state["quit"])
        self.assertEqual(path.read_text(), "scratch text\n")

    def test_save_error_cancels_exit_and_preserves_unsaved_changes(self):
        session, path = self.changed_file()
        path.write_text("external edit\n")
        self.quit_prompt(session, path)
        session.keys("y", expected=False)
        self.assertFalse(session.state["quit"])
        self.assertEqual(session.state["prompt"], "")
        self.assertTrue(session.pane["modified"])
        self.assertIn("externally changed", session.state["message"])
        self.assertEqual(path.read_text(), "external edit\n")
        self.assertEqual(session.text(), "new\n")

    def test_view_help_diff_keep_same_question_and_accept_answers_immediately(self):
        session, path = self.changed_file(content="new\nsecond line\n")
        for key in ("C-r", "C-h", "?", "d"):
            with self.subTest(key=key):
                self.quit_prompt(session, path)
                session.keys(key)
                self.assertEqual(session.state["prompt"], f"Save file {path}? {CHOICES}")
                session.request("snapshot", rows=50, cols=110)
                if key == "d":
                    pane = next(p for p in session.state["panes"] if p["name"] == "*Diff*")
                    self.assertTrue(pane["readonly"])
                    shown = "\n".join(line["text"] for line in pane["lines"])
                    self.assertIn("-old\n", shown)
                    self.assertIn("+new\n", shown)
                    self.assertIn("+second line\n", shown)
                if key in ("C-h", "?"):
                    pane = next(p for p in session.state["panes"] if p["name"] == "*Save Help*")
                    self.assertTrue(pane["readonly"])
                    shown = "\n".join(line["text"] for line in pane["lines"])
                    self.assertIn("C-f", shown)
                session.keys("x")
                self.assertEqual(session.text(), "new\nsecond line\n")
                session.request("insert", text="yes\n", expected=False)
                session.keys("q")
                self.assertEqual(session.state["prompt"], FINAL)
                self.assertEqual(len(session.state["panes"]), 1)
                session.keys("n", "o", "RET")
                self.assertFalse(session.pane["readonly"])
                self.assertEqual(session.text(), "new\nsecond line\n")

    def test_view_preserves_existing_readonly_and_control_f_visits_target(self):
        session, first = self.changed_file("first.txt")
        session.command("toggle-read-only")
        second = self.file("second.txt")
        session.request("open", path=str(second))
        session.keys("C-x", "C-c")
        self.assertEqual(session.state["prompt"], f"Save file {first}? {CHOICES}")
        session.keys("C-r")
        self.assertEqual(session.pane["path"], str(second))
        preview = next(p for p in session.state["panes"] if p["path"] == str(first))
        self.assertTrue(preview["readonly"])
        session.keys("C-f")
        self.assertEqual(session.pane["path"], str(first))
        self.assertTrue(session.pane["readonly"])
        self.assertEqual(session.state["prompt"], "")
        self.assertFalse(session.state["quit"])

    def test_cancel_restores_nested_layout_points_and_scroll(self):
        document = "".join(f"line {index:03d}\n" for index in range(100))
        session, path = self.changed_file(content=document)
        session.request("snapshot", rows=49, cols=120)
        session.keys("C-x", "3", "C-x", "2", "C-x", "o")
        session.request("point", byte=document.index("line 030"))
        session.command("recenter-top-bottom")
        session.keys("C-x", "o")
        session.request("point", byte=document.index("line 060"))
        session.command("recenter-top-bottom")
        fields = ("index", "id", "x", "y", "width", "height", "point", "top", "left", "active")
        original = [{key: p[key] for key in fields} for p in session.state["panes"]]
        for preview in ("C-h", "d", "C-r"):
            with self.subTest(preview=preview):
                self.quit_prompt(session, path)
                session.keys(preview)
                selected_point = session.pane["point"]
                session.keys("C-M-v")
                self.assertEqual(session.pane["point"], selected_point)
                # ESC followed by C-v arrives with this modifier spelling.
                session.keys("M-C-v")
                self.assertEqual(session.pane["point"], selected_point)
                session.keys("C-g")
                self.assertEqual([{key: p[key] for key in fields} for p in session.state["panes"]], original)
                self.assertEqual(session.text(), document)

    def test_save_hook_relocates_points_in_parked_layout(self):
        config = self.directory / "save-hook.py"
        config.write_text(
            "from cpymacs import api\n"
            "def before_save(editor):\n"
            "    editor.replace(0, 0, 'prefix\\n')\n"
            "api.on('before_save', before_save)\n"
        )
        path = self.file(content="one\ntwo\nthree\n")
        session = self.session("--config", config, path)
        session.set("one\nTWO\nthree\n", point=4)
        session.keys("C-x", "3", "C-x", "o")
        session.request("point", byte=8)
        points = [p["point"] for p in session.state["panes"]]
        session.keys("C-x", "s", "y")
        self.assertEqual([p["point"] for p in session.state["panes"]], [p + 7 for p in points])
        self.assertEqual(session.text(), "prefix\none\nTWO\nthree\n")
        self.assertEqual(path.read_text(), session.text())

    def test_save_hook_eol_conversion_preserves_each_parked_point(self):
        config = self.directory / "save-hook.py"
        config.write_text(
            "from cpymacs import api\n"
            "api.on('before_save', lambda editor: editor.run_command('set-line-ending', 'crlf'))\n"
        )
        path = self.file()
        session = self.session("--config", config, path)
        session.set("a\n日\n本\nx", point=2)
        session.keys("C-x", "3", "C-x", "o")
        session.request("point", byte=6)
        session.keys("C-x", "s", "y")
        self.assertEqual(path.read_bytes(), "a\r\n日\r\n本\r\nx".encode())
        self.assertEqual([p["point"] for p in session.state["panes"]], [3, 8])

    def test_write_file_prompt_cannot_be_redirected_to_another_buffer(self):
        session = self.session("--no-python")
        session.set("unsaved original")
        target = self.directory / "copy"
        session.command("write-file")
        session.request("insert", text=str(target))
        session.command("switch-to-buffer", "other", expected=False)
        session.request("open", path=str(self.file()), expected=False)
        self.assertFalse(target.exists())
        session.keys("RET")
        self.assertEqual(target.read_text(), "unsaved original")

    def test_replace_prompt_keeps_the_buffer_that_started_it(self):
        session = self.session("--no-python")
        session.set("first first")
        session.command("replace-string")
        session.request("insert", text="first")
        session.command("switch-to-buffer", "other", expected=False)
        session.keys("RET", "x")
        session.request("open", path=str(self.file()), expected=False)
        session.keys("RET")
        self.assertEqual(session.text(), "x x")

    def test_tiny_terminal_preview_failure_keeps_editing_buffer(self):
        session, path = self.changed_file()
        session.request("snapshot", rows=2, cols=1)
        buffer_id = session.pane["id"]
        self.quit_prompt(session, path)
        session.keys("C-h", expected=False)
        self.assertEqual(session.pane["id"], buffer_id)
        self.assertEqual(session.text(), "new\n")
        self.assertEqual(session.state["prompt"], f"Save file {path}? {CHOICES}")
        session.keys("C-g")
        session.request("snapshot", rows=24, cols=80)
        self.assertEqual(session.pane["id"], buffer_id)

    def test_paste_cannot_answer_confirmation(self):
        session, path = self.changed_file()
        self.quit_prompt(session, path)
        for operation in ("insert", "terminal_paste"):
            session.request(operation, text="y", expected=False)
            self.assertFalse(session.state["quit"])
        session.keys("n")
        session.request("insert", text="yes\n", expected=False)
        self.assertFalse(session.state["quit"])
        session.keys("C-g")

    def test_kill_buffer_long_answers_and_save_choice(self):
        session, path = self.changed_file()
        name = path.name
        session.command("kill-buffer", name)
        self.assertEqual(session.state["prompt"], f"Buffer {name} modified; kill anyway? (yes/no/save and then kill) ")
        session.keys("n", "o", "RET")
        self.assertEqual(session.text(), "new\n")
        session.command("kill-buffer", name)
        session.keys("s", "TAB")
        self.assertEqual(session.state["input"], "save and then kill")
        session.keys("RET")
        self.assertEqual(path.read_text(), "new\n")
        self.assertNotEqual(session.pane["name"], name)
        self.assertFalse(session.state["quit"])

    def test_kill_buffer_yes_discards_only_selected_target(self):
        session, path = self.changed_file()
        session.command("switch-to-buffer", "keep")
        session.set("keep me")
        session.command("kill-buffer", path.name)
        session.keys("y", "e", "s", "RET")
        self.assertEqual(session.text(), "keep me")
        self.assertEqual(path.read_text(), "old\n")

    def test_kill_buffer_unique_prefixes_and_empty_return_match_emacs(self):
        for index, keys in enumerate((("y", "RET"), ("n", "RET"), ("s", "RET"), ("RET",))):
            with self.subTest(keys=keys):
                session, path = self.changed_file(f"complete-{index}.txt")
                session.command("kill-buffer", path.name)
                session.keys(*keys)
                self.assertEqual(session.state["prompt"], "")
                self.assertFalse(session.state["quit"])
                if keys[0] == "n":
                    self.assertEqual(session.pane["path"], str(path))
                    self.assertTrue(session.pane["modified"])
                else:
                    self.assertNotEqual(session.pane["path"], str(path))
                self.assertEqual(path.read_text(), "old\n" if keys[0] in ("y", "n") else "new\n")

    def test_user_edits_to_a_generated_buffer_still_need_confirmation(self):
        session = self.session()
        session.command("describe-bindings")
        session.command("toggle-read-only")
        session.set("my notes\n")
        session.keys("C-x", "C-c")
        self.assertEqual(session.state["prompt"], f"Save buffer *Help*? {CHOICES}")
        session.keys("C-g")
        path = self.directory / "notes.txt"
        session.request("save", path=str(path))
        session.set("more notes\n")
        self.quit_prompt(session, path)
        session.keys("C-g")

    def test_editing_after_save_hook_prevents_silent_close(self):
        config = self.directory / "after-save.py"
        config.write_text('api.on("after_save", lambda editor: editor.insert("after-save edit"))\n')
        for close_name in ("save-buffers-kill-terminal", "kill-buffer"):
            with self.subTest(command=close_name):
                path = self.file(f"{close_name}.txt")
                session = self.session("--config", config, path)
                session.set("new\n")
                if close_name == "kill-buffer":
                    session.command(close_name, path.name)
                    session.keys("s", "RET", expected=False)
                    self.assertEqual(session.state["prompt"], "")
                    self.assertIn("modified again", session.state["message"])
                else:
                    session.command(close_name)
                    session.keys("y")
                    self.assertEqual(session.state["prompt"], FINAL)
                    session.keys("C-g")
                self.assertFalse(session.state["quit"])
                self.assertTrue(session.pane["modified"])
                self.assertIn("after-save edit", session.text())

    def test_save_reports_hook_edits_and_cancel_restores_dirty_buffers(self):
        config = self.directory / "annotate.py"
        config.write_text('api.on("after_save", lambda editor: editor.insert("hook "))\n')
        for mode in ("fast", "safety"):
            with self.subTest(mode=mode):
                first = self.file(f"one-{mode}.txt")
                second = self.file(f"two-{mode}.txt")
                session = self.session(f"--{mode}", "--config", config, first)
                session.set("first draft")
                session.keys("C-x", "C-s")
                self.assertIn("unsaved", session.state["message"])
                self.assertTrue(session.pane["modified"])
                self.assertEqual(first.read_text(), "first draft")
                session.request("open", path=str(second))
                session.set("second draft")
                self.quit_prompt(session, second)
                session.keys("n", "C-g")
                self.assertFalse(session.state["quit"])
                self.assertEqual(session.text(), "second draft")
                self.assertTrue(session.pane["modified"])
                session.request("open", path=str(first))
                self.assertEqual(session.text(), "hook first draft")
                self.assertTrue(session.pane["modified"])

    def test_save_some_buffers_does_not_quit(self):
        session, path = self.changed_file()
        session.keys("C-x", "s", "y")
        self.assertFalse(session.state["quit"])
        self.assertEqual(session.state["prompt"], "")
        self.assertEqual(path.read_text(), "new\n")
        session.keys("C-x", "s")
        self.assertEqual(session.state["message"], "(No files need saving)")

    def test_long_unicode_file_prompt_is_complete(self):
        directory = self.directory
        for index in range(4):
            directory /= "日本語" * 12 + str(index)
            directory.mkdir()
        path = directory / "編集.txt"
        path.write_text("old")
        session = self.session(path)
        session.set("new")
        self.quit_prompt(session, path)
        session.keys("C-g")

    def test_help_and_diff_names_cannot_clobber_editing_buffers(self):
        for name, key in (("*Save Help*", "C-h"), ("*Diff*", "d"), ("*Help*", None)):
            with self.subTest(name=name):
                session, path = self.changed_file(f"collision-{len(self.sessions)}.txt")
                session.command("switch-to-buffer", name)
                session.set("valuable editing buffer")
                session.request("open", path=str(path))
                if key:
                    self.quit_prompt(session, path)
                    session.keys(key, expected=False)
                    self.assertIn("editing buffer", session.state["message"])
                    session.keys("C-g")
                else:
                    session.command("describe-bindings", expected=False)
                session.command("switch-to-buffer", name)
                self.assertEqual(session.text(), "valuable editing buffer")

    def test_diff_works_without_python_and_marks_missing_newline(self):
        path = self.file(content="old")
        session = self.session("--no-python", path)
        session.set("new")
        self.quit_prompt(session, path)
        session.keys("d")
        session.keys("C-g")
        session.command("switch-to-buffer", "*Diff*")
        self.assertIn("\\ No newline at end of file", session.text())


if __name__ == "__main__":
    unittest.main()
