"""Bundled, offline-loadable cpymacs plugins."""
from pathlib import Path
import sys


def install_bundled(api):
    """Load shipped commands before user configuration, including under -q."""
    from . import modes, python_format
    modes.install(api)
    python_format.install(api)
    python_dir = Path(__file__).resolve().parents[1]
    for name in ("cpydiff", "dired"):
        # CMake puts the packages next to cpymacs.py. In a checkout their
        # parent directories also contain tests, examples and benchmarks.
        if (python_dir / name / "__init__.py").is_file():
            api.load_plugin(name)
            continue
        source = python_dir.parent / "plugins" / name
        if not (source / name / "__init__.py").is_file():
            raise ImportError(f"Missing bundled plugin: {name}")
        sys.path.insert(0, str(source))
        try:
            api.load_plugin(name)
        finally:
            sys.path.pop(0)
