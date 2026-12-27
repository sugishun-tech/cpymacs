"""Public customization API. All text storage, commands and rendering are native C.

Positions are zero-based UTF-8 byte offsets unless explicitly documented otherwise.
Configuration files execute trusted Python, not sandboxed Python.
"""
from __future__ import annotations
import importlib
from pathlib import Path
from typing import Callable, Any
import _cpymacs as _native


class EditorAPI:
    argument_count: int = 1
    argument: str | None = None

    @property
    def argument_explicit(self) -> bool:
        """True for a supplied prefix, including M-1 and bare C-u."""
        return _native.argument_explicit()

    @property
    def argument_universal(self) -> bool:
        """True for one or more bare C-u keys with no numeric argument."""
        return _native.argument_universal()

    def __init__(self) -> None:
        self._mode_options: dict[str, dict[str, Any]] = {}
        self._mode_defaults: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _mode_name(mode: str) -> str:
        if not isinstance(mode, str) or not mode or "\0" in mode:
            raise ValueError("Mode must be a nonempty name")
        if len(mode.encode("utf-8")) >= 80:
            raise ValueError("Mode name is too long")
        return "python-mode" if mode == "python-ts-mode" else mode

    @staticmethod
    def _editing_options(**options: Any) -> dict[str, Any]:
        values = {name: value for name, value in options.items() if value is not None}
        for name, value in values.items():
            if name in {"indent_width", "tab_width"}:
                if isinstance(value, bool) or not isinstance(value, int):
                    raise TypeError(f"{name} must be an integer")
                if not 1 <= value <= 64:
                    raise ValueError(f"{name} must be between 1 and 64")
            elif name in {"indent_tabs_mode", "auto_indent"}:
                if not isinstance(value, bool):
                    raise TypeError(f"{name} must be a bool")
            else:
                raise ValueError(f"Unknown mode option: {name}")
        return values

    def configure_mode(self, mode: str, *, indent_width: int | None = None,
                       indent_tabs_mode: bool | None = None,
                       tab_width: int | None = None,
                       auto_indent: bool | None = None) -> None:
        """Remember per-mode editing options and update the active matching buffer.

        Options are applied whenever that mode is activated, including file
        detection and M-x mode commands. None leaves an existing setting alone.
        The Python tree-sitter command is an alias of python-mode.
        """
        name = self._mode_name(mode)
        values = self._editing_options(indent_width=indent_width,
                                       indent_tabs_mode=indent_tabs_mode,
                                       tab_width=tab_width, auto_indent=auto_indent)
        self._mode_options.setdefault(name, {}).update(values)
        if self._mode_name(self.buffer["mode"]) == name:
            for option, value in values.items():
                self.set_option(option, value)

    def _configure_mode_defaults(self, mode: str, **options: Any) -> None:
        """Bundled profiles supply defaults below explicit user overrides."""
        name = self._mode_name(mode)
        values = self._editing_options(**options)
        self._mode_defaults.setdefault(name, {}).update(values)
        if self._mode_name(self.buffer["mode"]) == name:
            explicit = self._mode_options.get(name, {})
            for option, value in values.items():
                self.set_option(option, explicit.get(option, value))

    @property
    def buffer(self) -> dict[str, Any]:
        return _native.info()

    @property
    def path(self) -> Path | None:
        value = self.buffer["path"]
        return Path(value) if value else None

    @property
    def point(self) -> int:
        return self.buffer["point"]

    @point.setter
    def point(self, value: int) -> None:
        _native.set_point(value)

    def get_text(self, start: int = 0, end: int = -1) -> str:
        return _native.get_text(start, end)

    def set_text(self, text: str) -> None:
        _native.set_text(text)

    def insert(self, text: str) -> None:
        _native.insert(text)

    def replace(self, start: int, end: int, text: str) -> None:
        """Replace the half-open byte range [start, end), in one undo group."""
        if end < start:
            raise ValueError("end precedes start")
        _native.replace(start, end - start, text)

    def get_selection(self) -> str:
        info = self.buffer
        if not info["mark_active"]:
            return ""
        start, end = sorted((info["point"], info["mark"]))
        return self.get_text(start, end)

    def replace_selection(self, text: str) -> bool:
        info = self.buffer
        if not info["mark_active"]:
            return False
        start, end = sorted((info["point"], info["mark"]))
        self.replace(start, end, text)
        return True

    def goto_character(self, position: int) -> None:
        """Move to a zero-based Unicode code-point offset, not a byte offset."""
        _native.set_point(position, True)

    def add_command(self, name: str, callback: Callable[[EditorAPI], Any]) -> None:
        _native.register(name, callback)

    def run_command(self, name: str, argument: str | None = None, count: int | None = None) -> None:
        if count is None:
            _native.command(name, argument)
        else:
            _native.command(name, argument, count)

    def bind_key(self, sequence: str, command: str, *, mode: str | None = None) -> None:
        """Bind canonical tokens, for example 'C-c C-r', 'M-x', or '<f5>'."""
        _native.bind(sequence, command, mode)

    def on(self, event: str, callback: Callable[[EditorAPI], Any]) -> None:
        _native.on(event, callback)

    def set_option(self, name: str, value: Any) -> None:
        _native.set_option(name, value)

    def get_option(self, name: str) -> Any:
        return _native.get_option(name)

    def set_theme(self, name: str, colors: list[int]) -> None:
        _native.set_theme(name, colors)

    def set_mode(self, name: str, syntax: str, kind: int,
                 keywords: str = "", builtins: str = "", *,
                 tab_width: int = 4, indent_width: int = 4,
                 indent_tabs_mode: bool = False, auto_indent: bool = False) -> None:
        """Activate syntax and editing defaults, then apply mode configuration."""
        canonical = self._mode_name(name)
        options = self._editing_options(tab_width=tab_width, indent_width=indent_width,
                                        indent_tabs_mode=indent_tabs_mode,
                                        auto_indent=auto_indent)
        _native.set_mode(name, syntax, kind, keywords, builtins)
        options.update(self._mode_defaults.get(canonical, {}))
        options.update(self._mode_options.get(canonical, {}))
        for option, value in options.items():
            self.set_option(option, value)

    def status(self, message: str) -> None:
        _native.message(message)

    def open_file(self, path: str | Path) -> None:
        _native.open_file(str(path))

    def save_file(self, path: str | Path | None = None, *, force: bool = False) -> None:
        _native.save_file(str(path) if path is not None else None, force)

    def copy(self, text: str) -> None:
        """Put nonempty text on the kill ring without editing any buffer."""
        _native.copy(text)

    def buffers(self) -> list[dict[str, Any]]:
        """Return IDs, display names, visited paths, dirty flags, modes and revisions."""
        return _native.buffers()

    def prompt(self, label: str, callback: Callable[[str], Any], initial: str = "",
               *, kind: str = "text") -> None:
        """Read one minibuffer response. RET calls callback(text), C-g discards it."""
        if kind not in {"file", "directory", "buffer", "text", "confirm"}:
            raise ValueError("Unknown minibuffer kind")
        _native.prompt(label, callback, initial, "plugin-" + kind)

    def log(self, name: str, text: str, *, directory: str | Path | None = None,
            line_points: tuple[int, ...] | None = None) -> None:
        """Refresh a listing, optionally mapping old rows to new byte positions."""
        _native.log(name, text, str(directory) if directory is not None else None, line_points)

    def load_plugin(self, module_name: str) -> None:
        """Import a trusted Python module and call its install(api) function."""
        importlib.import_module(module_name).install(self)


api = EditorAPI()
