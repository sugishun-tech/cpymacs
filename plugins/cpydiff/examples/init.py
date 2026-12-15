# Append to ~/.config/cpymacs/init.py
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    api.load_plugin("cpydiff")
finally:
    sys.path.pop(0)
