#!/usr/bin/env python3
"""Regression checks for native Python callbacks and formatter coordinates."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from cpymacs_plugins.python_format import _map_position


class PythonAPITests(unittest.TestCase):
    def check_config(self, source):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "check.py"
            config.write_text("from cpymacs import api\n" + textwrap.dedent(source)
                              + '\napi.status("checks passed")\n', encoding="utf-8")
            result = subprocess.run(
                [BINARY, "--batch", "--no-user-config", "--config", str(config)],
                input=b'{"op":"hello"}\n', capture_output=True, timeout=15,
                env=dict(os.environ, LC_ALL="C.UTF-8"))
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertNotIn(b"runtime error:", result.stderr)
            self.assertNotIn(b"AddressSanitizer", result.stderr)
            state = json.loads(result.stdout)["state"]
            self.assertEqual(state["message"], "checks passed", result.stderr.decode())
            return state

    def test_boolean_option_errors_preserve_the_original_exception(self):
        state = self.check_config('''
            class InvalidBoolean:
                def __bool__(self):
                    raise ValueError("cannot convert boolean")
            for option in ("auto_indent", "indent_tabs_mode", "read_only", "line_numbers", "highlight"):
                api.set_option(option, True)
                try:
                    api.set_option(option, InvalidBoolean())
                except ValueError as exc:
                    assert str(exc) == "cannot convert boolean"
                else:
                    raise AssertionError("option conversion must fail")
        ''')
        pane = state["panes"][0]
        self.assertTrue(pane["auto_indent"])
        self.assertTrue(pane["readonly"])
        self.assertEqual(pane["gutter"], 8)

    def test_option_conversion_cannot_write_to_a_closed_or_replaced_buffer(self):
        self.check_config('''
            for option, initial, requested in (
                ("tab_width", 4, 7), ("indent_width", 4, 7),
                ("auto_indent", False, True), ("indent_tabs_mode", False, True),
                ("read_only", False, True),
            ):
                for close in (False, True):
                    api.run_command("switch-to-buffer", "conversion-victim")
                    api.set_option(option, initial)
                    def alter_buffer():
                        if close:
                            api.run_command("kill-buffer", "conversion-victim")
                        api.run_command("switch-to-buffer", "conversion-replacement")
                    class ChangingValue:
                        def __index__(self):
                            alter_buffer()
                            return requested
                        def __bool__(self):
                            alter_buffer()
                            return requested
                    try:
                        api.set_option(option, ChangingValue())
                    except RuntimeError as exc:
                        assert "buffer changed" in str(exc), str(exc)
                    else:
                        raise AssertionError("conversion must not redirect an option write")
                    assert api.get_option(option) == initial, (option, api.buffer)
                    if not close:
                        api.run_command("switch-to-buffer", "conversion-victim")
                        assert api.get_option(option) == initial
                        api.run_command("kill-buffer", "conversion-victim")
                    api.run_command("switch-to-buffer", "*scratch*")
                    api.run_command("kill-buffer", "conversion-replacement")
        ''')

    def test_option_getter_reads_every_supported_scope(self):
        self.check_config('''
            values = {"tab_width": 7, "indent_width": 3, "indent_tabs_mode": True, "auto_indent": True,
                      "read_only": True, "line_numbers": True, "highlight": False}
            for name, value in values.items():
                api.set_option(name, value)
                assert api.get_option(name) == value, name
            api.run_command("switch-to-buffer", "other")
            assert not api.get_option("read_only")
            assert api.get_option("line_numbers")
            assert not api.get_option("highlight")
            try:
                api.get_option("unknown")
            except RuntimeError:
                pass
            else:
                raise AssertionError("unknown option must fail")
        ''')

    def test_buffer_metadata_tracks_edits_without_visiting_buffers(self):
        self.check_config('''
            api.run_command("python-mode")
            original = api.buffer
            api.insert("変更")
            edited = api.buffer
            assert edited["revision"] > original["revision"]
            api.run_command("switch-to-buffer", "other")
            current = api.buffer
            by_id = {item["id"]: item for item in api.buffers()}
            for info in (edited, current):
                for key in ("name", "path", "modified", "mode", "revision"):
                    assert by_id[info["id"]][key] == info[key]
            assert api.buffer == current
        ''')

    def test_prefix_defaults_and_nested_callback_failure(self):
        self.check_config('''
            def inner(editor):
                assert not editor.argument_explicit and not editor.argument_universal
                raise ValueError("nested failure")
            def outer(editor):
                assert editor.argument_count == 1 and editor.argument_explicit
                assert not editor.argument_universal
                try:
                    editor.run_command("probe-inner")
                except RuntimeError as err:
                    assert "nested failure" in str(err)
                else:
                    raise AssertionError("missing nested error")
                assert editor.argument_explicit
            api.add_command("probe-inner", inner)
            api.add_command("probe-outer", outer)
            api.run_command("probe-outer", count=1)
            assert not api.argument_explicit
        ''')

    def test_replacing_diagnostic_log_resets_all_visible_positions(self):
        self.check_config('''
            api.log("*diagnostic*", "abcdef")
            api.run_command("switch-to-buffer", "*diagnostic*")
            api.point = 1
            api.run_command("split-window-below")
            api.run_command("switch-to-buffer", "*scratch*")
            api.log("*diagnostic*", "日本")
            api.run_command("other-window")
            assert api.point == 0
            api.set_option("read_only", False)
            api.insert("x")
            assert api.get_text() == "x日本"
        ''')

    def test_listing_ignores_invalid_inactive_window_offsets(self):
        self.check_config('''
            for offset in (-1, 1, 7, 1 << 100, None):
                api.log("*listing*", "ascii", directory="/tmp")
                api.run_command("switch-to-buffer", "*listing*")
                api.point = 1
                api.run_command("split-window-below")
                api.log("*listing*", "日本", directory="/tmp", line_points=(offset,))
                api.run_command("other-window")
                assert api.point == 0
                api.run_command("delete-other-windows")
        ''')

    def test_nested_commands_restore_outer_arguments_even_on_failure(self):
        self.check_config('''
            def inner(api):
                assert (api.argument_count, api.argument) == (2, "inner")
            def broken(api):
                assert (api.argument_count, api.argument) == (3, "failure")
                raise ValueError("nested failure")
            def outer(api):
                assert (api.argument_count, api.argument) == (7, "outer")
                api.run_command("inner-test", "inner", 2)
                assert (api.argument_count, api.argument) == (7, "outer")
                try:
                    api.run_command("broken-test", "failure", 3)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("nested command must fail")
                assert (api.argument_count, api.argument) == (7, "outer")
            api.add_command("inner-test", inner)
            api.add_command("broken-test", broken)
            api.add_command("outer-test", outer)
            api.run_command("outer-test", "outer", 7)
            assert (api.argument_count, api.argument) == (1, None)
        ''')

    def test_command_callbacks_keep_objects_alive_across_attribute_reentry(self):
        self.check_config('''
            original_api = api
            calls = []
            original_api.add_command("owned-command", lambda editor: calls.append("original"))
            class ReentrantAPI:
                argument = None
                @property
                def argument_count(self):
                    original_api.add_command("owned-command", lambda editor: calls.append("replacement"))
                    globals()["api"] = original_api
                    return 1
                @argument_count.setter
                def argument_count(self, value):
                    pass
                def __del__(self):
                    calls.append("released")
            api = ReentrantAPI()
            original_api.run_command("owned-command")
            assert calls == ["original", "released"], calls
            original_api.run_command("owned-command")
            assert calls == ["original", "released", "replacement"], calls
        ''')

    def test_hook_callbacks_keep_the_same_api_alive_for_the_entire_event(self):
        self.check_config('''
            original_api = api
            calls = []
            class TemporaryAPI:
                def __del__(self):
                    calls.append("released")
            def first(editor):
                assert isinstance(editor, TemporaryAPI)
                calls.append("first")
                globals()["api"] = original_api
            def second(editor):
                assert isinstance(editor, TemporaryAPI)
                calls.append("second")
            original_api.on("text_changed", first)
            original_api.on("text_changed", second)
            api = TemporaryAPI()
            original_api.insert("kept")
            assert calls == ["first", "second", "released"], calls
            assert original_api.get_text() == "kept"
        ''')

    def test_python_point_resets_vertical_motion_goal(self):
        self.check_config('''
            api.set_text("abcdef\\nabcdef\\nabcdef")
            api.point = 5
            api.run_command("next-line")
            assert api.point == 12
            api.point = 1
            api.run_command("next-line")
            assert api.point == 8
            api.goto_character(2)
            api.run_command("next-line")
            assert api.point == 9
        ''')

    def test_partial_undo_redo_reports_completed_changes_to_hooks(self):
        self.check_config('''
            changes = []
            api.on("text_changed", lambda api: changes.append(api.get_text()))
            api.insert("keep")
            assert changes == ["keep"]
            api.run_command("set-mark-command")
            for name, expected in (("undo", ""), ("redo", "keep")):
                try:
                    api.run_command(name, count=2)
                except RuntimeError as exc:
                    assert "No further" in str(exc)
                else:
                    raise AssertionError("history exhaustion must be reported")
                assert api.get_text() == expected
                assert changes[-1] == expected
                assert not api.buffer["mark_active"]
            assert changes == ["keep", "", "keep"]
            api.run_command("undo", count=0)
            assert changes == ["keep", "", "keep"]
        ''')

    def test_removed_gui_options_and_font_api_are_unavailable(self):
        self.check_config('''
            assert not hasattr(api, "set_font")
            for name, value in (("font", "fixed"), ("font_size", 20)):
                for operation in (lambda: api.set_option(name, value),
                                  lambda: api.get_option(name)):
                    try:
                        operation()
                    except RuntimeError:
                        pass
                    else:
                        raise AssertionError("GUI option must be unavailable")
            for name in ("text-scale-increase", "text-scale-decrease"):
                try:
                    api.run_command(name)
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("GUI command must be unavailable")
        ''')

    def test_hook_cannot_destroy_active_buffer_through_log(self):
        self.check_config('''
            def changed(api):
                try:
                    api.log(api.buffer["name"], "replacement")
                except RuntimeError:
                    return
                raise AssertionError("active log replacement must fail")
            api.on("text_changed", changed)
            api.insert("original")
            assert api.get_text() == "original"
            api.run_command("undo")
            assert api.get_text() == ""
        ''')

    def test_log_name_collision_cannot_discard_a_file_or_its_undo_history(self):
        self.check_config('''
            from pathlib import Path
            import tempfile
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "*Python formatter*"
                path.write_bytes(b"saved\\n")
                api.open_file(path)
                api.point = api.buffer["size"]
                api.insert("unsaved\\n")
                info = api.buffer
                try:
                    api.log("*Python formatter*", "formatter diagnostics")
                except RuntimeError as exc:
                    assert "editing buffer" in str(exc)
                else:
                    raise AssertionError("a log must not replace an open file")
                assert api.buffer == info
                assert api.get_text() == "saved\\nunsaved\\n"
                assert path.read_bytes() == b"saved\\n"
                api.run_command("undo")
                assert api.get_text() == "saved\\n"
                api.run_command("redo")
                assert api.get_text() == "saved\\nunsaved\\n"
        ''')

    def test_log_name_collision_cannot_discard_an_unsaved_named_buffer(self):
        self.check_config('''
            api.run_command("switch-to-buffer", "*diagnostic*")
            api.insert("important notes")
            api.run_command("switch-to-buffer", "*scratch*")
            try:
                api.log("*diagnostic*", "background log")
            except RuntimeError:
                pass
            else:
                raise AssertionError("a log must not replace an editing buffer")
            api.run_command("switch-to-buffer", "*diagnostic*")
            assert api.get_text() == "important notes"
            assert api.buffer["modified"]
            api.run_command("undo")
            assert api.get_text() == ""
        ''')

    def test_saving_a_diagnostic_buffer_protects_it_from_future_log_replacement(self):
        self.check_config('''
            from pathlib import Path
            import tempfile
            api.log("*diagnostic*", "retained log")
            api.run_command("switch-to-buffer", "*diagnostic*")
            api.set_option("read_only", False)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "*diagnostic*"
                api.save_file(path)
                try:
                    api.log("*diagnostic*", "new log")
                except RuntimeError:
                    pass
                else:
                    raise AssertionError("a file-backed log must be protected")
                assert api.get_text() == "retained log"
                assert path.read_text() == "retained log"
        ''')

    def test_modified_diagnostic_log_preserves_user_edits_and_undo(self):
        self.check_config('''
            api.log("*diagnostic*", "generated log")
            api.run_command("switch-to-buffer", "*diagnostic*")
            api.set_option("read_only", False)
            api.point = api.buffer["size"]
            api.insert(" with my notes")
            before = api.buffer
            try:
                api.log("*diagnostic*", "replacement")
            except RuntimeError as exc:
                assert "editing buffer" in str(exc)
            else:
                raise AssertionError("a modified log must retain user edits")
            assert api.buffer == before
            assert api.get_text() == "generated log with my notes"
            api.run_command("undo")
            assert api.get_text() == "generated log"
            assert not api.buffer["modified"]
            api.run_command("switch-to-buffer", "*scratch*")
            api.log("*diagnostic*", "replacement")
            api.run_command("switch-to-buffer", "*diagnostic*")
            assert api.get_text() == "replacement"
        ''')

    def test_edit_commands_notify_hooks_after_cursor_and_history_are_final(self):
        cases = (
            ("upcase-word", 0, "ABC", 3, ""),
            ("transpose-chars", 2, "acb", 3, ""),
            ("open-line", 2, "ab\nc", 2, ""),
            ("kill-line", 1, "a", 1, ""),
            ("yank", 0, "abcabc", 3,
             'api.run_command("mark-whole-buffer"); api.run_command("copy-region-as-kill")'),
        )
        for command, point, changed, final_point, setup in cases:
            for action in ('api.set_text("")', 'api.run_command("undo")'):
                with self.subTest(command=command, action=action):
                    self.check_config(f'''
                        api.insert("abc")
                        {setup or 'pass'}
                        api.point = {point}
                        seen = []
                        def changed(api):
                            seen.append((api.get_text(), api.point))
                            if len(seen) == 1:
                                {action}
                        api.on("text_changed", changed)
                        api.run_command({command!r})
                        assert seen == [({changed!r}, {final_point})], repr(seen)
                        expected = {'""' if 'set_text' in action else '"abc"'}
                        assert api.get_text() == expected
                        assert 0 <= api.point <= api.buffer["size"], repr(api.buffer)
                        assert api.point == {0 if 'set_text' in action else point}, repr(api.buffer)
                        if {command!r} == "yank":
                            try:
                                api.run_command("yank-pop")
                            except RuntimeError:
                                pass
                            else:
                                raise AssertionError("hook changed the text; yank range is stale")
                    ''')

    def test_unicode_theme_name_is_truncated_at_boundary(self):
        state = self.check_config('''
            api.set_theme("xy" + "🙂" * 20, [0x123456] * 21)
        ''')
        self.assertEqual(state["theme"], "xy" + "🙂" * 7)

    def test_unicode_status_modeline_buffer_list_and_long_key_sequence(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "unicode.py"
            token = "日" * 11
            config.write_text(
                'from cpymacs import api\n'
                'api.add_command("long-status", lambda api: api.status("日" * 1000))\n'
                'api.add_command("test-bound", lambda api: api.insert("bound"))\n'
                f'api.bind_key("C-c {token}", "test-bound")\n', encoding="utf-8")
            name = "x" + "日" * 50
            requests = [
                {"op": "command", "name": "long-status"},
                {"op": "command", "name": "switch-to-buffer", "argument": name},
                {"op": "command", "name": "list-buffers"},
                {"op": "get_text", "no_snapshot": True},
                {"op": "command", "name": "switch-to-buffer", "argument": name},
                {"op": "keys", "keys": ["C-c", token]},
                {"op": "get_text", "no_snapshot": True},
            ]
            result = subprocess.run(
                [BINARY, "--batch", "--no-user-config", "--config", str(config)],
                input="".join(json.dumps(item)+"\n" for item in requests).encode(),
                capture_output=True, timeout=15, env=dict(os.environ, LC_ALL="C.UTF-8"))
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertTrue(all(item["ok"] for item in responses), responses)
            self.assertEqual(responses[0]["state"]["message"], "日" * 682)
            self.assertIn("x" + "日" * 39, responses[1]["state"]["panes"][0]["modeline"])
            self.assertIn("x" + "日" * 33, responses[3]["result"])
            self.assertEqual(responses[-1]["result"], "bound")

    def test_missing_plugin_bootstrap_leaves_native_editor_usable(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, CPYMACS_PYTHON_DIR=directory, LC_ALL="C.UTF-8")
            requests = [{"op": "command", "name": "missing-command"},
                        {"op": "insert", "text": "still usable"},
                        {"op": "get_text", "no_snapshot": True}]
            result = subprocess.run(
                [BINARY, "--batch", "--no-user-config"], env=env, timeout=15,
                input="".join(json.dumps(item)+"\n" for item in requests).encode(),
                capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertIn(b"Plugin bootstrap failed", result.stderr)
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertFalse(responses[0]["ok"])
            self.assertTrue(responses[1]["ok"])
            self.assertEqual(responses[2]["result"], "still usable")

    def test_custom_syntax_keyword_precedence_and_mode_invalidation(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "syntax.py"
            keywords = "  alpha  shared écho " + " ".join(f"item{i}" for i in range(1000))
            config.write_text(
                'from cpymacs import api\n'
                f'api.add_command("first-mode", lambda api: api.set_mode("first", "custom", 2, {keywords!r}, "beta shared"))\n'
                'api.add_command("second-mode", lambda api: api.set_mode("second", "custom", 2, "beta", "alpha shared écho"))\n', encoding="utf-8")
            text = "alpha beta shared item267 écho missing"
            requests = [
                {"op": "set_text", "text": text, "no_snapshot": True},
                {"op": "point", "byte": 0, "no_snapshot": True},
                {"op": "command", "name": "first-mode"},
                {"op": "snapshot"},
                {"op": "command", "name": "second-mode"},
                {"op": "command", "name": "first-mode"},
            ]
            result = subprocess.run(
                [BINARY, "--batch", "--no-user-config", "--config", str(config)],
                input="".join(json.dumps(item)+"\n" for item in requests).encode(),
                capture_output=True, timeout=15, env=dict(os.environ, LC_ALL="C.UTF-8"))
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            self.assertTrue(all(item["ok"] for item in responses), responses)
            raw = text.encode()
            def word_faces(response):
                line = response["state"]["panes"][0]["lines"][0]
                self.assertEqual(line["text"], text)
                faces = [0] * len(raw)
                for start, end, face in line["spans"]:
                    faces[start:end] = [face] * (end-start)
                return [faces[raw.index(word.encode())] for word in text.split()]
            expected = [5, 11, 5, 5, 5, 0]
            self.assertEqual(word_faces(responses[2]), expected)
            self.assertEqual(word_faces(responses[3]), expected)
            self.assertEqual(word_faces(responses[4]), [11, 5, 11, 0, 11, 0])
            self.assertEqual(word_faces(responses[5]), expected)


class FormatterPositionTests(unittest.TestCase):
    def test_mixed_physical_line_endings(self):
        for sep in ("\n", "\r", "\r\n"):
            with self.subTest(separator=repr(sep)):
                before = "first" + sep + "second" + sep + "third"
                after = "longer first" + sep + "second" + sep + "third"
                self.assertEqual(_map_position(before, after, len("first"+sep)+3),
                                 len("longer first"+sep)+3)
        before = "a\r\nb\rc\nd"
        after = "long\r\nb\rc\nd"
        self.assertEqual(_map_position(before, after, before.index("d")), after.index("d"))

    def test_unicode_separator_and_form_feed_are_not_editor_newlines(self):
        for separator in ("\u2028", "\u2029", "\v", "\f", "\x85"):
            with self.subTest(separator=repr(separator)):
                before = "a\nleft" + separator + "right"
                after = "long\nleft" + separator + "right"
                point = before.index("right") + 2
                self.assertEqual(_map_position(before, after, point), point+3)

    def test_no_change_keeps_exact_point_and_final_empty_line(self):
        for text in ("", "a\r\n", "a\rb\r", "a\n\u2028b", "e\u0301"):
            for position in range(len(text)+1):
                self.assertEqual(_map_position(text, text, position), position)
        self.assertEqual(_map_position("a\r", "long\r", 2), 5)
        self.assertEqual(_map_position("abc", "abcd\n", 3), 3)
        self.assertEqual(_map_position("abc", "abcd", 3), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
