"""Copy to ~/.config/cpymacs/init.py. This example is frontend-independent."""
from datetime import datetime
from cpymacs_plugins import dotemacs

dotemacs.install(api)
api.set_option("line_numbers", True)

# Per-language indentation. Explicit settings override the dotemacs profile.
# Leave these commented out to preserve the existing defaults.
# api.configure_mode("python-mode", indent_width=4, indent_tabs_mode=False)
# api.configure_mode("cython-mode", indent_width=4, indent_tabs_mode=False)
# api.configure_mode("js2-mode", indent_width=2, indent_tabs_mode=False)
# api.configure_mode("go-mode", indent_width=4, tab_width=4, indent_tabs_mode=True)


def insert_timestamp(editor):
    editor.insert(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


api.add_command("insert-timestamp", insert_timestamp)
api.bind_key("<f5>", "insert-timestamp")
