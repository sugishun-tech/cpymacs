#!/usr/bin/env python3
"""Compare window rectangles to a captured, unmodified GNU Emacs 30.1 run."""
import json
from pathlib import Path
import unittest

from test_integration import Session


class EmacsWindowReference(unittest.TestCase):
    def test_native_emacs_reference_rectangles(self):
        path = Path(__file__).resolve().parents[1] / "docs/emacs-window-reference-0.2.7.json"
        reference = json.loads(path.read_text())
        self.assertEqual(reference["emacs_version"], "30.1")
        self.assertFalse(reference["window_combination_resize"])
        for case in reference["cases"]:
            with self.subTest(case=case["name"]):
                session = Session("--no-python")
                try:
                    session.request("snapshot", rows=case["rows"], cols=case["columns"])
                    for step in case["steps"]:
                        session.request("click", pane=step["selected_pane"], line=0, column=0)
                        session.command(step["command"])
                        actual = [[p[key] for key in ("x", "y", "width", "height")]
                                  for p in session.state["panes"]]
                        self.assertEqual(actual, step["rectangles"], (case["name"], step))
                finally:
                    session.close()


if __name__ == "__main__":
    unittest.main()
