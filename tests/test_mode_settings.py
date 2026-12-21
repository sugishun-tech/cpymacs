#!/usr/bin/env python3
"""Persistent per-mode settings across detection, profiles and manual switches."""
from pathlib import Path
import tempfile
import textwrap
import unittest

from test_integration import Session


class ModeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cpymacs-modes-")
        self.directory = Path(self.temporary.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temporary.cleanup()

    def session(self, source="", *paths):
        config = self.directory / f"init-{len(self.sessions)}.py"
        config.write_text("from cpymacs import api\n" + textwrap.dedent(source),
                          encoding="utf-8")
        session = Session("--config", str(config), *map(str, paths))
        self.sessions.append(session)
        return session

    def check(self, source):
        session = self.session(textwrap.dedent(source) + '\napi.status("checks passed")\n')
        self.assertEqual(session.state["message"], "checks passed")
        return session

    def test_default_options_are_preserved_for_every_bundled_mode(self):
        self.check('''
            from cpymacs_plugins.modes import SUFFIX_MODES
            from cpymacs_plugins.dotemacs import WEB_MODES
            names = set(SUFFIX_MODES.values()) | WEB_MODES | {"python-ts-mode", "fundamental-mode"}
            for mode in sorted(names):
                api.run_command(mode)
                assert api.get_option("indent_width") == 4, mode
                assert api.get_option("tab_width") == 4, mode
                assert api.get_option("indent_tabs_mode") is (mode == "tsv-mode"), mode
                assert api.get_option("auto_indent") == (mode in {"python-mode", "python-ts-mode", "cython-mode"}), mode
        ''')

    def test_defaults_are_reset_when_leaving_a_configured_mode(self):
        self.check('''
            api.configure_mode("python-mode", indent_width=2, tab_width=8, indent_tabs_mode=True)
            api.run_command("python-mode")
            assert api.get_option("indent_width") == 2
            assert api.get_option("indent_tabs_mode") is True
            api.run_command("c-mode")
            assert api.get_option("indent_width") == 4
            assert api.get_option("tab_width") == 4
            assert api.get_option("indent_tabs_mode") is False
            api.run_command("python-mode")
            assert api.get_option("indent_width") == 2
            assert api.get_option("tab_width") == 8
        ''')

    def test_tsv_tab_separators(self):
        session = self.session()
        for suffix, separator in (("tsv", "\t"), ("TSV", "\t"), ("txt", "    ")):
            with self.subTest(suffix=suffix):
                session.request("open", path=str(self.directory / f"data.{suffix}"))
                session.set("ab", point=1)
                session.keys("TAB", "TAB")
                self.assertEqual(session.text(), "a" + separator * 2 + "b")

    def test_file_detection_and_normal_mode_use_registered_settings(self):
        session = self.session('''
            api.configure_mode("python-mode", indent_width=2)
            api.configure_mode("cython-mode", indent_width=3)
            api.configure_mode("js2-mode", indent_width=5)
            api.configure_mode("go-mode", indent_tabs_mode=True)
        ''')
        for suffix, width, tabs in (("py", 2, False), ("pyx", 3, False),
                                    ("js", 5, False), ("go", 4, True)):
            with self.subTest(suffix=suffix):
                session.request("open", path=str(self.directory / f"sample.{suffix}"))
                self.assertEqual(session.pane["indent_width"], width)
                self.assertEqual(session.pane["indent_tabs_mode"], tabs)
                session.command("fundamental-mode")
                session.command("normal-mode")
                self.assertEqual(session.pane["indent_width"], width)
                self.assertEqual(session.pane["indent_tabs_mode"], tabs)

    def test_python_alias_shares_configuration(self):
        self.check('''
            api.configure_mode("python-ts-mode", indent_width=3)
            for mode in ("python-mode", "python-ts-mode"):
                api.run_command(mode)
                assert api.get_option("indent_width") == 3
            api.configure_mode("python-mode", indent_tabs_mode=True)
            assert api.buffer["indent_tabs_mode"] is True
            assert api.get_option("indent_width") == 3
            api.configure_mode("python-mode", indent_width=None)
            assert api.get_option("indent_width") == 3
        ''')

    def test_profile_defaults_and_user_precedence_in_either_order(self):
        for profile_first in (True, False):
            with self.subTest(profile_first=profile_first):
                install = "from cpymacs_plugins import dotemacs\ndotemacs.install(api)\n"
                settings = 'api.configure_mode("web-mode", indent_width=3, tab_width=3, indent_tabs_mode=True)\n'
                session = self.check((install + settings if profile_first else settings + install) + '''
api.run_command("web-mode")
assert api.get_option("indent_width") == 3
assert api.get_option("tab_width") == 3
assert api.get_option("indent_tabs_mode") is True
api.run_command("css-mode")
assert api.get_option("indent_width") == 2
assert api.get_option("tab_width") == 2
assert api.get_option("indent_tabs_mode") is False
api.run_command("web-mode")
''')
                session.keys("TAB", "C-u", "TAB")
                self.assertEqual(session.text(), "\t\t")

    def test_every_web_profile_mode_uses_configured_spaces(self):
        session = self.session('''
            from cpymacs_plugins import dotemacs
            dotemacs.install(api)
            for mode in dotemacs.WEB_MODES:
                api.configure_mode(mode, indent_width=3)
        ''')
        from_modes = ("web-mode", "html-mode", "mhtml-mode", "css-mode", "css-ts-mode",
                      "js-mode", "js2-mode", "js-ts-mode", "typescript-mode",
                      "typescript-ts-mode", "tsx-ts-mode", "php-mode", "jinja2-mode")
        for mode in from_modes:
            with self.subTest(mode=mode):
                session.command(mode)
                session.set("")
                session.keys("TAB")
                self.assertEqual(session.text(), "   ")

    def test_generic_mode_tab_inserts_a_literal_tab(self):
        session = self.session('''
            api.configure_mode("c-mode", indent_tabs_mode=True, tab_width=8)
            api.run_command("c-mode")
        ''')
        session.set("ab", point=1)
        session.keys("TAB")
        self.assertEqual(session.text(), "a\tb")
        self.assertEqual(session.pane["tab_width"], 8)
        session.command("undo")
        self.assertEqual(session.text(), "ab")

    def test_current_buffer_settings_apply_immediately(self):
        self.check('''
            api.run_command("python-mode")
            api.configure_mode("python-mode", indent_width=2, indent_tabs_mode=True,
                               tab_width=2, auto_indent=False)
            assert api.buffer["indent_width"] == 2
            assert api.buffer["indent_tabs_mode"] is True
            assert api.get_option("auto_indent") is False
        ''')

    def test_invalid_configuration_is_atomic(self):
        self.check('''
            api.run_command("python-mode")
            for values in ({"indent_width": 0}, {"indent_width": 65},
                           {"indent_width": True}, {"tab_width": 1.5},
                           {"indent_tabs_mode": "yes"}, {"auto_indent": 1},
                           {"indent_width": 2, "tab_width": 0}):
                before = api.buffer
                try:
                    api.configure_mode("python-mode", **values)
                except (ValueError, TypeError):
                    pass
                else:
                    raise AssertionError(values)
                assert api.buffer == before
            for mode in ("", "bad\\0mode", "x" * 80, "日" * 27):
                try:
                    api.configure_mode(mode, indent_width=2)
                except ValueError:
                    pass
                else:
                    raise AssertionError(mode)
            api.run_command("python-mode")
            assert api.get_option("indent_width") == 4
        ''')

    def test_custom_modes_receive_overrides(self):
        self.check('''
            api.configure_mode("custom-mode", indent_width=2, indent_tabs_mode=True)
            api.set_mode("custom-mode", "text", 0)
            assert api.get_option("indent_width") == 2
            assert api.get_option("indent_tabs_mode") is True
        ''')

    def test_existing_and_pasted_text_is_not_reindented_by_configuration(self):
        session = self.session('''
            api.configure_mode("python-mode", indent_width=2, indent_tabs_mode=True)
            api.run_command("python-mode")
        ''')
        source = "def example():\n    value = 1\n\t# keep these bytes\n"
        session.request("terminal_paste", text=source)
        self.assertEqual(session.text(), source)
        session.command("normal-mode")
        self.assertEqual(session.text(), source)


if __name__ == "__main__":
    unittest.main()
