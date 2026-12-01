"""Behavioral port of the supplied dotemacs.el, using bundled Python plugins.

The base editor uses four-space indentation. This optional profile defaults to
two spaces in web modes, disables their automatic indentation, and enables
Python/Cython formatting on C-c C-r. Explicit configure_mode settings take
precedence. See docs/migration.html for explicit limits.
"""
from . import modes, cyberpunk, python_format

WEB_MODES = {
    "web-mode", "html-mode", "mhtml-mode", "css-mode", "css-ts-mode",
    "js-mode", "js2-mode", "js-ts-mode", "typescript-mode", "typescript-ts-mode",
    "tsx-ts-mode", "php-mode", "jinja2-mode",
}


def editing_setup(api):
    mode = api.buffer["mode"]
    if mode in WEB_MODES:
        api._configure_mode_defaults(mode, tab_width=2, indent_width=2,
                                     indent_tabs_mode=False, auto_indent=False)


def insert_two_spaces(api):
    api.insert("  ")  # The supplied interactive Lisp function ignores its prefix.


def insert_mode_indent(api):
    # Preserve the profile's one-unit TAB behavior, including with a prefix,
    # while allowing each language's configured tabs/spaces to be used.
    api.run_command("indent-for-tab-command")


def install(api):
    if getattr(api, "_dotemacs_installed", False):
        return
    api._dotemacs_installed = True
    cyberpunk.install(api)
    python_format.install(api)
    api.add_command("my/insert-two-spaces", insert_two_spaces)
    api.add_command("my/insert-mode-indent", insert_mode_indent)
    for mode in WEB_MODES:
        api._configure_mode_defaults(mode, tab_width=2, indent_width=2,
                                     indent_tabs_mode=False, auto_indent=False)
        api.bind_key("TAB", "my/insert-mode-indent", mode=mode)
        api.bind_key("RET", "newline", mode=mode)
    modes.detect(api)
