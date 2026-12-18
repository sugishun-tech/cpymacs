#!/usr/bin/env python3
"""File identity and lexical state regressions, including 32 KiB seams."""
from pathlib import Path
import tempfile
import unittest

from test_integration import Session


class CoreRegressions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cpymacs-core-")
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

    def test_new_file_dot_alias_reuses_unsaved_buffer(self):
        target = self.directory / "new.txt"
        session = self.session()
        session.request("open", path=f"{self.directory}/./new.txt")
        original = session.pane["id"]
        session.set("unsaved text")
        session.request("open", path=str(target))
        self.assertEqual(session.pane["id"], original)
        self.assertEqual(session.text(), "unsaved text")
        session.request("save")
        self.assertEqual(target.read_text(), "unsaved text")
        session.request("open", path=str(target))
        self.assertEqual(session.pane["id"], original)

    def test_new_file_symlink_parent_reuses_unsaved_buffer(self):
        real = self.directory / "real"
        real.mkdir()
        alias = self.directory / "alias"
        alias.symlink_to(real, target_is_directory=True)
        session = self.session(alias / "new.py")
        original = session.pane["id"]
        session.set("value = 1\n")
        session.request("open", path=str(real / "new.py"))
        self.assertEqual(session.pane["id"], original)
        self.assertEqual(session.text(), "value = 1\n")

    def test_dangling_symlink_open_preserves_link(self):
        target = self.directory / "missing.txt"
        link = self.directory / "dangling.txt"
        link.symlink_to(target)
        session = self.session()
        original = session.pane["id"]
        response = session.request("open", path=str(link), expected=False)
        self.assertIn("symbolic link", response["error"])
        self.assertEqual(session.pane["id"], original)
        self.assertTrue(link.is_symlink())
        self.assertFalse(target.exists())

    def test_dangling_symlink_appearing_before_save_is_never_replaced(self):
        path = self.directory / "new.txt"
        target = self.directory / "missing.txt"
        session = self.session(path)
        session.set("keep this unsaved text")
        path.symlink_to(target)
        for force in (False, True):
            with self.subTest(force=force):
                response = session.request("save", force=force, expected=False)
                self.assertIn("symbolic link", response["error"])
                self.assertTrue(path.is_symlink())
                self.assertFalse(target.exists())
                self.assertEqual(session.text(), "keep this unsaved text")
                self.assertTrue(session.pane["modified"])
        self.assertEqual(list(self.directory.glob(".cpymacs-*")), [])

    def test_even_backslashes_do_not_extend_python_string(self):
        session = self.session(self.directory / "strings.py")
        # Unterminated single-line strings recover at EOL unless that newline
        # is escaped. Two literal backslashes escape each other.
        session.set('"unfinished' + "\\" * 2 + "\nreturn 42\n")
        spans = session.pane["lines"][1]["spans"]
        self.assertIn(5, [span[2] for span in spans])
        self.assertNotIn(4, [span[2] for span in spans])
        session.set('"continued' + "\\" + '\ninside"\nreturn 42\n')
        self.assertIn(4, [span[2] for span in session.pane["lines"][1]["spans"]])

    def test_raw_control_keys_cannot_insert_hidden_bytes_or_change_prompts(self):
        session = self.session("--no-python")
        controls = [chr(c) for c in range(1, 32)] + [chr(c) for c in range(127, 160)]
        for control in controls:
            with self.subTest(control=repr(control)):
                session.request("key", key=control, expected=False)
                # Validate the complete batch before executing its first key.
                session.request("keys", keys=["x", control], expected=False)
        self.assertEqual(session.text(), "")
        session.keys("日", "e", "\u0301", "RET", "TAB")
        self.assertEqual(session.text(), "日e\u0301\n    ")
        session.command("goto-line")
        session.request("key", key="\r", expected=False)
        self.assertEqual(session.state["prompt"], "Goto line: ")
        self.assertEqual(session.state["input"], "")
        session.keys("C-g")
        # Clipboard/programmatic text retains intentional control characters.
        session.request("insert", text="\x1b\t\r\n\u0085")
        self.assertTrue(session.text().endswith("\x1b\t\r\n\u0085"))

    def test_literal_bindings_and_prefixes_update_after_typing_and_rebinding(self):
        config = self.directory / "literal-keys.py"
        config.write_text(
            'from cpymacs import api\n'
            'def install(editor):\n'
            '    editor.bind_key("q", "end-of-line")\n'
            '    editor.bind_key("日 x", "beginning-of-line")\n'
            '    editor.bind_key("q", "backward-char", mode="fundamental-mode")\n'
            'def rebind(editor):\n'
            '    editor.bind_key("q", "forward-char", mode="fundamental-mode")\n'
            'api.add_command("install-literal-bindings", install)\n'
            'api.add_command("rebind-literal-key", rebind)\n'
        )
        session = self.session("--config", config)
        session.keys("q", "日")
        self.assertEqual(session.text(), "q日")
        session.command("install-literal-bindings")
        session.keys("q")
        self.assertEqual(session.pane["point"], 1)
        session.command("rebind-literal-key")
        session.keys("q")
        self.assertEqual(session.pane["point"], 4)
        session.keys("日", "x")
        self.assertEqual(session.pane["point"], 0)
        self.assertEqual(session.text(), "q日")

    def test_local_before_global_binding_survives_table_growth_and_prefixes(self):
        config = self.directory / "binding-order.py"
        config.write_text(
            'api.bind_key("C-c z", "beginning-of-line", mode="fundamental-mode")\n'
            'for n in range(600): api.bind_key(f"C-c z {n}", "end-of-line")\n'
            'api.bind_key("C-c z", "end-of-line")\n'
            'api.bind_key("C-c z", "forward-char", mode="python-mode")\n'
        )
        session = self.session("--config", config)
        session.keys("a", "b", "C-c", "z")
        self.assertEqual(session.pane["point"], 0)
        session.command("python-mode")
        session.keys("C-c", "z")
        self.assertEqual(session.pane["point"], 1)

    def test_cold_lexing_preserves_strings_across_mixed_eol_and_chunk_seams(self):
        session = self.session(self.directory / "large.py")
        # Exercise chunks ending before CR, between CR/LF, and inside UTF-8.
        for padding in (32765, 32766, 32767, 32768, 32769):
            with self.subTest(padding=padding):
                document = "#" + "x" * (padding - 1) + '\r\n"""日\rinside\n"""\r\nreturn 42\n'
                session.request("set_text", text=document, no_snapshot=True)
                session.request("point", byte=len(document.encode()) - len("return 42\n"), no_snapshot=True)
                session.request("snapshot", rows=6, cols=80)
                by_row = {line["line"]: line for line in session.pane["lines"]}
                self.assertIn(4, [span[2] for span in by_row[2]["spans"]])
                self.assertIn(5, [span[2] for span in by_row[4]["spans"]])


if __name__ == "__main__":
    unittest.main()
