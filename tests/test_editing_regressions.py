#!/usr/bin/env python3
"""Configuration text, indentation, and explicit line-ending conversion."""
from pathlib import Path
import json
import random
import tempfile
import unittest

from test_integration import Session


def normalize(text, ending="\n"):
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", ending)


class EditingRegressions(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cpymacs-editing-")
        self.directory = Path(self.temporary.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temporary.cleanup()

    def session(self, *args):
        session = Session(*args)
        self.sessions.append(session)
        return session

    def test_randomized_edits_and_undo_match_an_independent_string_model(self):
        session = self.session("--no-python")
        rng = random.Random(0xC0DE2026)
        text = ""
        history = []
        history_pos = 0
        samples = ("a", "日", "🙂", "é", "e\u0301", "\r\n", "\r", "\n", "\t", "\u200b")
        for step in range(2500):
            operation = rng.randrange(8)
            previous = text
            if operation < 4:
                start = rng.randrange(len(text) + 1)
                end = rng.randrange(start, len(text) + 1)
                if operation == 0:
                    end = start
                inserted = "" if operation == 2 else "".join(rng.choices(samples, k=rng.randrange(9)))
                session.request("replace", start=len(text[:start].encode()),
                                end=len(text[:end].encode()), text=inserted, no_snapshot=True)
                text = text[:start] + inserted + text[end:]
                changed = start != end or bool(inserted)
            elif operation == 4:
                text = previous if step % 3 == 0 else "".join(rng.choices(samples, k=rng.randrange(20)))
                session.request("set_text", text=text, no_snapshot=True)
                changed = text != previous
            elif operation == 5:
                available = history_pos > 0
                session.command("undo", expected=available, no_snapshot=True)
                if available:
                    history_pos -= 1
                    text = history[history_pos][0]
                changed = False
            elif operation == 6:
                available = history_pos < len(history)
                session.command("redo", expected=available, no_snapshot=True)
                if available:
                    text = history[history_pos][1]
                    history_pos += 1
                changed = False
            else:
                encoded = text.encode()
                interior = [i for i, value in enumerate(encoded) if value & 0xC0 == 0x80]
                bad = rng.choice(interior) if interior else len(encoded) + 1
                session.request("replace", start=bad, end=bad, text="unchanged", expected=False,
                                no_snapshot=True)
                changed = False
            if changed:
                history[history_pos:] = [(previous, text)]
                history_pos += 1
            if step % 17 == 0 or step == 2499:
                self.assertEqual(session.text(), text, f"operation {step}")
                session.request("snapshot")
                point = session.pane["point"]
                self.assertLessEqual(point, len(text.encode()))
                text.encode()[:point].decode("utf-8")
                self.assertEqual(session.pane["modified"], history_pos != 0)
        # Walk every remaining branch entry in both directions. Failed edits
        # and identical set_text calls must not consume the redo branch.
        while history_pos:
            history_pos -= 1
            session.command("undo", no_snapshot=True)
            self.assertEqual(session.text(), history[history_pos][0])
        while history_pos < len(history):
            session.command("redo", no_snapshot=True)
            self.assertEqual(session.text(), history[history_pos][1])
            history_pos += 1

    def test_autoindent_keeps_tabs_and_mixed_indent_on_enter_and_control_j(self):
        for ending in ("\n", "\r\n", "\r"):
            for indentation in ("\t", " \t ", "\t\t  ", "    "):
                for key in ("RET", "C-j"):
                    with self.subTest(ending=repr(ending), indent=repr(indentation), key=key):
                        path = self.directory / "indent.py"
                        original = f"# file{ending}{indentation}value = 1"
                        path.write_bytes(original.encode())
                        session = self.session(path)
                        session.request("point", byte=len(original.encode()))
                        session.keys(key)
                        expected = original + ending + indentation
                        self.assertEqual(session.text(), expected)
                        session.request("save")
                        self.assertEqual(path.read_bytes(), expected.encode())
                        session.command("undo")
                        self.assertEqual(session.text(), original)
                        session.command("redo")
                        self.assertEqual(session.text(), expected)

    def test_autoindent_split_inside_whitespace_keeps_only_prefix(self):
        session = self.session(self.directory / "indent.py")
        session.set("\t  value", point=2)
        session.keys("RET")
        self.assertEqual(session.text(), "\t \n\t  value")

    def test_python_block_increase_keeps_existing_tab_bytes(self):
        session = self.session(self.directory / "indent.py")
        original = "\tif ready:"
        session.set(original, point=len(original))
        session.keys("RET")
        self.assertEqual(session.text(), original + "\n\t    ")

    def test_terminal_paste_preserves_non_eol_characters_and_missing_final_newline(self):
        # No stripping of trailing spaces, NBSP, combining marks, or Unicode
        # separators: these are data, not terminal newline encodings.
        payload = "\r\n\t日e\u0301\u00a0 = 3  \r\r\t\f\v\u2028\u2029tail\t "
        session = self.session("--safety", self.directory / "config.txt")
        session.request("terminal_paste", text=payload)
        self.assertEqual(session.text(), normalize(payload))
        session.request("save", expected=False)
        session.command("safety-check")
        session.command("safety-approve")
        session.request("save")
        self.assertEqual((self.directory / "config.txt").read_bytes(), normalize(payload).encode())
        session.command("undo")
        self.assertEqual(session.text(), "")
        session.command("redo")
        self.assertEqual(session.text(), normalize(payload))

    def test_mixed_eol_file_is_unchanged_except_new_paste(self):
        path = self.directory / "mixed.conf"
        original = b"\xef\xbb\xbfLF\nCRLF\r\nCR\rtail"
        path.write_bytes(original)
        session = self.session(path)
        session.request("point", byte=len(original) - 3)
        session.request("terminal_paste", text="\r\n\tinserted\r")
        session.request("save")
        self.assertEqual(path.read_bytes(), original + b"\n\tinserted\n")

    def test_query_replace_stops_without_restoring_stale_hook_coordinates(self):
        for key in ("y", "!"):
            for action, expected, point in (
                ("editor.set_text('日')", "日", 3),
                ("editor.run_command('undo')", "ab ab", 2),
                ("editor.point = 1", "0123456789 ab", 1),
            ):
                with self.subTest(key=key, action=action):
                    path = self.directory / "query.txt"
                    path.write_bytes(b"ab ab")
                    seen = self.directory / "query-hook.json"
                    config = self.directory / "query-hook.py"
                    config.write_text(
                        "from cpymacs import api\nimport json\nfrom pathlib import Path\n"
                        "calls = 0\n"
                        "def changed(editor):\n"
                        "    global calls\n"
                        "    calls += 1\n"
                        "    if calls == 1:\n"
                        f"        Path({str(seen)!r}).write_text(json.dumps([editor.get_text(), editor.point]))\n"
                        f"        {action}\n"
                        "api.on('text_changed', changed)\n"
                    )
                    session = self.session("--config", config, path)
                    session.command("query-replace")
                    session.request("insert", text="ab")
                    session.keys("RET")
                    session.request("insert", text="0123456789")
                    session.keys("RET")
                    session.keys(key, expected=False)
                    self.assertEqual(json.loads(seen.read_text()), ["0123456789 ab", 10])
                    self.assertEqual(session.text(), expected)
                    self.assertEqual(session.pane["point"], point)
                    self.assertEqual(session.state["prompt"], "")
                    self.assertIn("hook changed", session.state["message"])
                    # A following edit must start from the hook's valid point.
                    session.keys("x")
                    encoded = expected.encode()
                    self.assertEqual(session.text().encode(), encoded[:point] + b"x" + encoded[point:])

    def test_line_ending_conversion_undo_redo_and_future_enter(self):
        for source_ending in ("\n", "\r\n", "\r"):
            for target_ending, name in (("\n", "lf"), ("\r\n", "crlf"), ("\r", "cr")):
                if source_ending == target_ending:
                    continue
                with self.subTest(source=repr(source_ending), target=name):
                    path = self.directory / f"{name}.txt"
                    original = source_ending.join(["日\t ", "", " beta  ", "tail"])
                    path.write_bytes(b"\xef\xbb\xbf" + original.encode())
                    session = self.session("--no-python", path)
                    point = len(("日\t " + source_ending + source_ending + " beta").encode())
                    session.request("point", byte=point)
                    session.command("set-line-ending", name)
                    converted = normalize(original, target_ending)
                    self.assertEqual(session.text(), converted)
                    self.assertEqual(session.pane["point"], len(normalize(original.encode()[:point].decode(), target_ending).encode()))
                    self.assertIn(f"  {name.upper()}", session.pane["modeline"])
                    session.request("save")
                    self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf" + converted.encode())
                    session.command("undo")
                    self.assertEqual(session.text(), original)
                    self.assertEqual(session.pane["point"], point)
                    session.command("redo")
                    self.assertEqual(session.text(), converted)
                    session.keys("M->", "RET")
                    self.assertEqual(session.text(), converted + target_ending)

    def test_mixed_eol_conversion_is_single_undo_preserves_selection_text(self):
        session = self.session("--no-python")
        original = "a\r\n\t日\r\r\nb \nlast"
        session.set(original, point=3)
        session.keys("C-SPC", "M->")
        session.command("set-line-ending", "lf")
        self.assertEqual(session.text(), normalize(original))
        session.command("undo")
        self.assertEqual(session.text(), original)
        session.command("redo")
        self.assertEqual(session.text(), normalize(original))

    def test_line_ending_prompt_invalid_value_readonly_and_empty_file(self):
        session = self.session("--no-python")
        session.set("a\r\nb")
        session.command("set-line-ending", "lf\n", expected=False)
        self.assertEqual(session.text(), "a\r\nb")
        session.command("toggle-read-only")
        session.command("set-line-ending", "lf", expected=False)
        self.assertEqual(session.text(), "a\r\nb")
        session.command("toggle-read-only")
        session.command("set-line-ending")
        session.request("insert", text="lf")
        session.keys("RET")
        self.assertEqual(session.text(), "a\nb")
        empty = self.session("--no-python")
        empty.command("set-line-ending", "crlf")
        self.assertFalse(empty.pane["modified"])
        empty.keys("RET")
        self.assertEqual(empty.text(), "\r\n")

    def conversion_hook_session(self, action):
        path = self.directory / "hooked.txt"
        original = "first\r\n日本語\r\nlast"
        path.write_bytes(original.encode())
        observed = self.directory / "hook-observations.json"
        config = self.directory / "conversion-hook.py"
        config.write_text(
            "from cpymacs import api\nimport json\nfrom pathlib import Path\n"
            "observations = []\n"
            "def changed(editor):\n"
            "    observations.append({'text': editor.get_text(), 'point': editor.point})\n"
            f"    Path({str(observed)!r}).write_text(json.dumps(observations))\n"
            "    if len(observations) == 1:\n"
            + "".join(f"        {line}\n" for line in action.splitlines())
            + "api.on('text_changed', changed)\n"
        )
        session = self.session("--config", config, path)
        session.request("point", byte=len(original.encode()))
        return session, original, observed

    def test_conversion_hook_can_undo_the_first_history_entry(self):
        session, original, observed = self.conversion_hook_session("editor.run_command('undo')")
        session.command("set-line-ending", "lf")
        self.assertEqual(session.text(), original)
        self.assertEqual(session.pane["point"], len(original.encode()))
        self.assertFalse(session.pane["modified"])
        self.assertIn("  CRLF", session.pane["modeline"])
        self.assertEqual(len(json.loads(observed.read_text())), 1)
        session.command("undo", expected=False)
        session.command("redo")
        self.assertEqual(session.text(), normalize(original))
        self.assertIn("  LF", session.pane["modeline"])

    def test_conversion_hook_shortens_text_without_leaving_invalid_point(self):
        session, original, observed = self.conversion_hook_session("editor.set_text('日')")
        session.command("set-line-ending", "lf")
        self.assertEqual(session.text(), "日")
        self.assertEqual(session.pane["point"], len("日".encode()))
        self.assertEqual(len(json.loads(observed.read_text())), 1)
        session.command("undo")
        self.assertEqual(session.text(), original)
        self.assertIn("  CRLF", session.pane["modeline"])
        session.command("redo")
        self.assertEqual(session.text(), "日")
        self.assertEqual(session.pane["point"], len("日".encode()))

    def test_conversion_hook_sees_final_metadata_and_groups_nested_edits(self):
        session, original, observed = self.conversion_hook_session(
            "editor.run_command('newline')\neditor.insert('added')"
        )
        session.command("set-line-ending", "lf")
        converted = normalize(original)
        self.assertEqual(session.text(), converted + "\nadded")
        self.assertEqual(
            json.loads(observed.read_text()),
            [{"text": converted, "point": len(converted.encode())}],
        )
        session.command("undo")
        self.assertEqual(session.text(), original)
        self.assertIn("  CRLF", session.pane["modeline"])
        session.command("redo")
        self.assertEqual(session.text(), converted + "\nadded")

    def test_line_ending_undo_redo_preserves_other_pane_markers(self):
        session = self.session("--no-python")
        original = "a\r\nb\r\nc\r\nd"
        session.set(original, point=6)
        session.command("split-window-right")
        session.command("other-window")
        session.request("point", byte=3)
        session.command("other-window")
        session.command("set-line-ending", "lf")
        self.assertEqual([pane["point"] for pane in session.state["panes"]], [4, 2])
        session.command("undo")
        self.assertEqual(session.text(), original)
        self.assertEqual([pane["point"] for pane in session.state["panes"]], [6, 3])
        session.command("redo")
        self.assertEqual(session.text(), normalize(original))
        self.assertEqual([pane["point"] for pane in session.state["panes"]], [4, 2])

    def test_conversion_history_maps_panes_created_or_moved_after_edit(self):
        session = self.session("--no-python")
        original = "a\r\nb\r\nc\r\nd"
        session.set(original, point=6)
        session.command("set-line-ending", "lf")
        session.command("split-window-right")
        session.command("other-window")
        session.request("point", byte=2)
        session.command("other-window")
        session.command("undo")
        self.assertEqual(session.text(), original)
        self.assertEqual([pane["point"] for pane in session.state["panes"]], [6, 3])
        # A live marker moved after undo stays at that logical line/column;
        # redo must not restore the old position recorded during conversion.
        session.command("other-window")
        session.request("point", byte=7)
        session.command("other-window")
        session.command("redo")
        self.assertEqual(session.text(), normalize(original))
        self.assertEqual([pane["point"] for pane in session.state["panes"]], [4, 5])


if __name__ == "__main__":
    unittest.main()
