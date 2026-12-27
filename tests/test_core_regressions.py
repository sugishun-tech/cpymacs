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

    def test_switch_default_and_kill_return_to_dired(self):
        (self.directory / "日本.txt").write_text("one")
        s = self.session(self.directory)
        listing = s.pane["id"], s.pane["point"]
        s.keys("RET")
        self.assertEqual(s.text(), "one")
        for _ in range(2):
            s.keys("C-x", "b", "RET")
            self.assertEqual((s.pane["id"], s.pane["point"]), listing)
            s.keys("C-x", "b", "RET")
            self.assertEqual(s.text(), "one")
        s.keys("C-x", "k", "RET")
        self.assertEqual((s.pane["id"], s.pane["point"]), listing)

    def test_kill_restores_each_window_and_skips_closed_buffers(self):
        s = self.session("--no-python")
        s.command("switch-to-buffer", "first")
        s.keys("C-x", "2")
        s.command("switch-to-buffer", "shared")
        s.keys("C-x", "o")
        s.command("switch-to-buffer", "second")
        s.command("switch-to-buffer", "shared")
        s.keys("C-x", "k", "RET")
        self.assertEqual([p["name"] for p in s.state["panes"]], ["first", "second"])
        s.command("switch-to-buffer", "third")
        s.command("kill-buffer", "second")
        s.keys("C-x", "k", "RET")
        self.assertEqual(s.pane["name"], "*scratch*")
        s.keys("C-x", "o")
        self.assertEqual(s.pane["name"], "first")

    def test_listing_refresh_preserves_other_window_by_name(self):
        for name in ("a", "b", "資料"):
            (self.directory / name).touch()
        s = self.session(self.directory)
        s.keys("C-x", "2", "C-x", "o", "n", "n", "C-x", "o")
        (self.directory / "c").touch()
        for key in ("m", "(", "g", "s"):
            s.keys(key, "C-x", "o")
            at = s.text().encode()[s.pane["point"]:].decode().splitlines()[0]
            self.assertEqual(at, "資料")
            s.keys("C-x", "o")

    def test_command_prefix_reaches_plugin_and_survives_nested_calls(self):
        config = self.directory / "prefix.py"
        config.write_text(
            'def prefix(api):\n'
            '    value = (api.argument_count, api.argument_explicit, api.argument_universal)\n'
            '    api.run_command("beginning-of-line")\n'
            '    assert value == (api.argument_count, api.argument_explicit, api.argument_universal)\n'
            '    api.status(str(value))\n'
            'api.add_command("test-prefix", prefix)\n'
            'api.bind_key("C-c p", "test-prefix")\n'
        )
        s = self.session("--config", config)
        for keys, expected in [
                ((), (1, False, False)), (("M-1",), (1, True, False)),
                (("M-4",), (4, True, False)), (("C-u",), (4, True, True)),
                (("C-u", "C-u"), (16, True, True)), (("C-u", "4"), (4, True, False)),
                (("M--",), (-1, True, False)), (("C-u", "M-x", "C-g"), (1, False, False))]:
            for command in (("C-c", "p"), ("M-x", *"test-prefix", "RET")):
                s.keys(*keys, *command)
                self.assertEqual(s.state["message"], str(expected), (keys, command))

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
