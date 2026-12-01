#!/usr/bin/env python3
"""Logical Python indentation, candidate order, and byte-preserving styles."""
from pathlib import Path
import tempfile
import unittest

from test_integration import Session


class IndentationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cpymacs-indent-")
        self.directory = Path(self.temporary.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temporary.cleanup()

    def session(self, suffix="py", config="", content=None):
        arguments = []
        if config:
            settings = self.directory / f"init-{len(self.sessions)}.py"
            settings.write_text("from cpymacs import api\n" + config)
            arguments += ["--config", settings]
        path = self.directory / f"test-{len(self.sessions)}.{suffix}"
        if content is not None:
            path.write_bytes(content.encode())
        session = Session(*arguments, path)
        self.sessions.append(session)
        return session

    def at_last_line(self, session, text):
        session.set(text, len(text.encode()))

    def last_indent(self, session):
        last = session.text().splitlines()[-1] if not session.text().endswith("\n") else ""
        return last[:len(last) - len(last.lstrip(" \t"))]

    def tab_last(self, session):
        session.keys("TAB")
        return session.text().rsplit("\n", 1)[-1]

    def test_required_first_statement_has_only_its_suite_level(self):
        session = self.session()
        self.at_last_line(session, "if ready:\n")
        for _ in range(4):
            self.assertEqual(self.tab_last(session), "    ")

    def test_first_choice_then_strictly_rightward_then_wrap(self):
        session = self.session()
        self.at_last_line(session, "def work():\n    if ready:\n        return 1\n")
        self.assertEqual([self.tab_last(session) for _ in range(5)],
                         ["    ", "        ", "", "    ", "        "])

    def test_existing_body_prefers_same_indent_then_wraps_to_module(self):
        session = self.session()
        self.at_last_line(session, "def work():\n    if ready:\n        value = 1\n")
        self.assertEqual([self.tab_last(session) for _ in range(4)],
                         ["        ", "", "    ", "        "])

    def test_motion_and_ordinary_edits_restart_first_choice(self):
        session = self.session()
        self.at_last_line(session, "def work():\n    if ready:\n        return 1\n")
        session.keys("TAB", "TAB", "C-a", "TAB")
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "    ")
        session.keys("TAB")
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "        ")
        session.keys("x", "TAB")
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "    x")

    def test_tab_reindents_whole_line_preserving_point_in_code(self):
        session = self.session()
        original = "def work():\nvalue = '日本'"
        start = original.index("value")
        session.set(original, start + 3)
        session.keys("TAB")
        self.assertEqual(session.text(), "def work():\n    value = '日本'")
        self.assertEqual(session.pane["point"], start + 4 + 3)
        session.command("undo")
        self.assertEqual(session.text(), original)
        self.assertEqual(session.pane["point"], start + 3)
        session.command("redo")
        self.assertEqual(session.pane["point"], start + 4 + 3)

    def test_elif_else_except_finally_and_case_use_matching_headers(self):
        session = self.session()
        examples = [
            ("if a:\n    if b:\n        work()\nelif c:", ["    elif c:", "elif c:"]),
            ("if a:\n    if b:\n        work()\nelse:", ["    else:", "else:"]),
            ("def f():\n    try:\n        work()\nexcept ValueError:", ["    except ValueError:"]),
            ("def f():\n    try:\n        work()\nfinally:", ["    finally:"]),
            ("match thing:\n    case 1:\n        work()\ncase 2:", ["    case 2:"]),
            ("try:\n    work()\nexcept ValueError:\n    recover()\nelse:\n    more()\nfinally:", ["finally:"]),
        ]
        for original, choices in examples:
            with self.subTest(original=original):
                self.at_last_line(session, original)
                self.assertEqual([self.tab_last(session) for _ in choices], choices)

    def test_unresolved_try_cannot_be_dedented_without_a_handler(self):
        session = self.session()
        self.at_last_line(session, "def f():\n    try:\n        work()\n")
        for _ in range(3):
            self.assertEqual(self.tab_last(session), "        ")

    def test_continuation_hanging_alignment_and_closing_bracket(self):
        session = self.session()
        self.at_last_line(session, "x = f(\n")
        self.assertEqual([self.tab_last(session) for _ in range(3)], ["    ", "      ", "    "])
        self.at_last_line(session, "x = f(first,\n")
        self.assertEqual([self.tab_last(session) for _ in range(3)], ["      ", "    ", "      "])
        self.at_last_line(session, "x = f(\n    first,\n)")
        self.assertEqual([self.tab_last(session) for _ in range(3)], [")", "     )", ")"])

    def test_multiline_header_and_explicit_backslash_continuation(self):
        session = self.session()
        self.at_last_line(session, "def work(\n    value,\n):\n")
        self.assertEqual(self.tab_last(session), "    ")
        self.at_last_line(session, "value = first + \\\n")
        self.assertEqual(self.tab_last(session), "    ")

    def test_comments_and_strings_cannot_create_fake_suites(self):
        session = self.session()
        for source in ("# if bogus:", "value = 'if bogus:'", "value = {'if': 'bogus:'}"):
            with self.subTest(source=source):
                self.at_last_line(session, source + "\n")
                self.assertEqual(self.tab_last(session), "")
        self.at_last_line(session, "if ready:\n    value = 1\n# misleading:\n")
        self.assertEqual(self.tab_last(session), "    ")

    def test_tab_inside_multiline_string_keeps_literal_value_exact(self):
        session = self.session()
        for quote in ('"""', "'''", 'r"""', 'f"""'):
            original = f"def f():\n    value = {quote}text\n  literal  "
            self.at_last_line(session, original)
            point = session.pane["point"]
            session.keys("TAB", "TAB")
            self.assertEqual(session.text(), original)
            self.assertEqual(session.pane["point"], point)

    def test_soft_keywords_can_still_be_identifiers(self):
        session = self.session()
        for line in ("case = 1", "match = 1", "case: int = 1", "match: int = 1", "case(1)", "match(1)",
                     "case += 1", "case, other = values", "case[0] = 1", "case - 1", "case | other"):
            with self.subTest(line=line):
                self.at_last_line(session, "def f():\n" + line)
                self.assertEqual(self.tab_last(session), "    " + line)

    def test_soft_keyword_tuple_patterns_guards_and_incomplete_headers(self):
        session = self.session()
        for original, indentation in (
            ("match a, b:", "    "),
            ("match x == 1:", "    "),
            ("match value:\n    case 1, 2:", "        "),
            ("match value:\n    case x if x == 1:", "        "),
            ("match value:\n    case x if x != 1:", "        "),
            ("match value:\n    case x if x >= 1:", "        "),
        ):
            self.at_last_line(session, original)
            session.keys("RET")
            self.assertEqual(session.text(), original + "\n" + indentation)
        for partial in ("case 2", "case name if ready", "case -1", "case (1, 2)"):
            self.at_last_line(session, "match value:\n    case 1:\n        work()\n" + partial)
            self.assertEqual(self.tab_last(session), "    " + partial)

    def test_handlers_cannot_follow_bare_except_or_mix_exception_groups(self):
        session = self.session()
        for inner, next_handler in (("except:", "except ValueError:"),
                                    ("except* ValueError:", "except TypeError:"),
                                    ("except ValueError:", "except* TypeError:")):
            original = f"try:\n    try:\n        work()\n    {inner}\n        recover()\n{next_handler}"
            self.at_last_line(session, original)
            self.assertEqual(self.tab_last(session), next_handler)
            self.assertEqual(self.tab_last(session), next_handler)

    def test_unconditional_case_excludes_unreachable_following_inner_case(self):
        session = self.session()
        for pattern in ("_", "captured", "_ as captured"):
            original = ("match outer:\n    case 1:\n        match inner:\n"
                        f"            case {pattern}:\n                work()\ncase 2:")
            self.at_last_line(session, original)
            self.assertEqual(self.tab_last(session), "    case 2:")
            self.assertEqual(self.tab_last(session), "    case 2:")
        self.at_last_line(session, "match value:\n    case _ if condition:\n        work()\ncase 2:")
        self.assertEqual(self.tab_last(session), "    case 2:")

    def test_return_yield_and_loop_controls_cannot_cycle_out_of_scope(self):
        session = self.session()
        for statement in ("return 1", "yield 1"):
            self.at_last_line(session, "def f():\n    if ready:\n        value = 1\n" + statement)
            self.assertEqual([self.tab_last(session) for _ in range(3)],
                             ["        " + statement, "    " + statement, "        " + statement])
        for statement in ("break", "continue"):
            self.at_last_line(session, "def f():\n    for x in xs:\n        if ready:\n            work()\n" + statement)
            self.assertEqual([self.tab_last(session) for _ in range(3)],
                             ["            " + statement, "        " + statement, "            " + statement])

    def test_nested_function_or_class_does_not_inherit_loop_control_scope(self):
        session = self.session()
        self.at_last_line(session, "for x in xs:\n    def inner():\n        work()\nbreak")
        self.assertEqual(self.tab_last(session), "    break")
        self.assertEqual(self.tab_last(session), "    break")

    def test_control_flow_cannot_leave_an_exception_group_handler(self):
        session = self.session()
        examples = [
            ("def f():\n    try:\n        work()\n    except* ValueError:\n        recover()\nreturn 1",
             ["    return 1", "    return 1"]),
            ("for x in xs:\n    try:\n        work()\n    except* ValueError:\n        recover()\nbreak",
             ["    break", "    break"]),
            ("for x in xs:\n    try:\n        work()\n    except* ValueError:\n        for y in ys:\n            work()\ncontinue",
             ["            continue", "    continue", "            continue"]),
            ("def f():\n    try:\n        work()\n    except* ValueError:\n        def g():\n            work()\nreturn 1",
             ["            return 1", "    return 1", "            return 1"]),
            ("def f():\n    try:\n        work()\n    except* ValueError:\n        recover()\nyield 1",
             ["        yield 1", "    yield 1", "        yield 1"]),
        ]
        for original, choices in examples:
            self.at_last_line(session, original)
            self.assertEqual([self.tab_last(session) for _ in choices], choices)

    def test_cython_suites_and_compile_time_conditionals(self):
        session = self.session("pyx")
        for header in ("cdef int f(int x):", "cpdef f(x):", "cdef extern from 'lib.h':", "cdef:", "IF ENABLED:"):
            self.at_last_line(session, header + "\n")
            self.assertEqual(self.tab_last(session), "    ")
        self.at_last_line(session, "IF ENABLED:\n    value = 1\nELSE:")
        self.assertEqual(self.tab_last(session), "ELSE:")

    def test_configured_space_width_and_literal_tabs(self):
        session = self.session(config="api.configure_mode('python-mode', indent_width=2)\n")
        self.at_last_line(session, "def f():\n  if ready:\n    return 1\n")
        self.assertEqual([self.tab_last(session) for _ in range(4)], ["  ", "    ", "", "  "])
        tabs = self.session(config="api.configure_mode('python-mode', indent_tabs_mode=True)\n")
        self.at_last_line(tabs, "def f():\n\tif ready:\n\t\treturn 1\n")
        self.assertEqual([self.tab_last(tabs) for _ in range(4)], ["\t", "\t\t", "", "\t"])
        self.at_last_line(tabs, "if ready:")
        tabs.keys("RET")
        self.assertEqual(tabs.text(), "if ready:\n\t")

    def test_non_python_modes_insert_configured_unit_without_cycling(self):
        plain = self.session("txt")
        plain.keys("TAB", "TAB")
        self.assertEqual(plain.text(), "        ")
        go = self.session("go", config="api.configure_mode('go-mode', indent_tabs_mode=True)\n")
        go.keys("TAB", "TAB")
        self.assertEqual(go.text(), "\t\t")
        shell = self.session("sh")
        self.at_last_line(shell, "if test:")
        shell.keys("C-j")
        self.assertEqual(shell.text(), "if test:\n")

    def test_newline_colons_in_comments_and_literals_and_inline_comments(self):
        session = self.session()
        examples = [("if ready: # explanation", "    "), ("# if ready:", ""),
                    ("value = 'colon:'", ""), ("value = {1: 2}", ""),
                    ("if ready: work()", ""), ("if ready:\n    ", "    ")]
        for original, indentation in examples:
            with self.subTest(original=original):
                self.at_last_line(session, original)
                session.keys("RET")
                self.assertEqual(session.text(), original + "\n" + indentation)

    def test_multiline_header_enter_uses_logical_header_indentation(self):
        session = self.session()
        for original, indentation in (
            ("if (ready\n        and more):", "    "),
            ("def f(\n    value\n    ):", "    "),
            ("def outer():\n    def inner(\n            value\n            ):", "        "),
            ("\tif (ready\n        and more):", "\t    "),
        ):
            with self.subTest(original=original):
                self.at_last_line(session, original)
                session.keys("RET")
                self.assertEqual(session.text(), original + "\n" + indentation)

    def test_tab_and_enter_agree_with_independent_tab_and_indent_widths(self):
        for width in (2, 4, 6):
            for tab_width in (4, 8):
                config = (f"api.configure_mode('python-mode', indent_width={width}, "
                          f"tab_width={tab_width}, indent_tabs_mode=True)\n")
                session = self.session(config=config)
                self.at_last_line(session, "if ready:")
                session.keys("RET")
                typed = session.text().rsplit("\n", 1)[-1]
                self.assertEqual(len(typed.expandtabs(tab_width)), width)
                self.at_last_line(session, "if ready:\n")
                self.assertEqual(self.tab_last(session), typed)
        config = ("def tabs(editor):\n"
                  "    editor.set_option('indent_tabs_mode', True)\n"
                  "    editor.set_option('indent_width', 2)\n"
                  "    editor.set_option('tab_width', 8)\n"
                  "api.on('after_open', tabs)\n")
        session = self.session(config=config)
        self.at_last_line(session, "if ready:")
        session.keys("RET")
        self.assertEqual(session.text(), "if ready:\n  ")

    def test_crlf_reindent_undo_redo_and_paste_preserve_bytes(self):
        original = "def f():\r\n    if ready:\r\n        return 1\r\n"
        session = self.session(content=original)
        session.request("point", byte=len(original))
        session.keys("TAB", "TAB")
        self.assertEqual(session.text(), original + "        ")
        session.command("undo")
        self.assertEqual(session.text(), original + "    ")
        session.command("redo")
        self.assertEqual(session.text(), original + "        ")
        session.request("terminal_paste", text="x:\n\t unchanged  ")
        self.assertEqual(session.text(), original + "        x:\r\n\t unchanged  ")

    def test_noop_tab_does_not_mark_saved_buffer_modified(self):
        original = "def f():\n    value = 1"
        session = self.session(content=original)
        session.request("point", byte=original.index("    "))
        session.keys("TAB")
        self.assertEqual(session.text(), original)
        self.assertFalse(session.pane["modified"])
        self.assertEqual(session.pane["point"], original.index("value"))

    def test_cache_is_invalidated_by_edit_above_and_undo(self):
        session = self.session()
        original = "if ready:\n    work()\n"
        self.at_last_line(session, original)
        session.keys("TAB")
        session.request("replace", start=0, end=len("if ready:"), text="value = 1")
        session.keys("M->", "TAB")
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "")
        session.command("undo")
        session.command("undo")
        session.keys("M->", "TAB")
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "    ")

    def test_numeric_argument_applies_candidate_steps_without_blind_spaces(self):
        session = self.session()
        self.at_last_line(session, "def f():\n    if ready:\n        return 1\n")
        session.command("indent-for-tab-command", count=2)
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "        ")
        session.command("indent-for-tab-command", count=2)
        self.assertEqual(session.text().rsplit("\n", 1)[-1], "    ")

    def test_readonly_indent_and_zero_count_leave_text_untouched(self):
        session = self.session()
        self.at_last_line(session, "if ready:\n")
        session.command("indent-for-tab-command", count=0)
        self.assertEqual(session.text(), "if ready:\n")
        session.command("toggle-read-only")
        session.keys("TAB", expected=False)
        self.assertEqual(session.text(), "if ready:\n")


if __name__ == "__main__":
    unittest.main()
