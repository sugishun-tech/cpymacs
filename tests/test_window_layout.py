#!/usr/bin/env python3
"""Window geometry, cyclic navigation and resize regression tests.

These inspect public snapshots, not private tree storage. Random sequences
check coverage and cursor bounds, and rejected splits preserve the layout.
"""
from __future__ import annotations

import random
import unittest

from test_integration import Session


def rectangle(pane):
    return tuple(pane[key] for key in ("x", "y", "width", "height"))


class WindowLayoutTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.addCleanup(self.session.close)
        self.resize(49, 120)

    def resize(self, rows, cols):
        self.session.request("snapshot", rows=rows, cols=cols)

    def rects(self):
        return [rectangle(p) for p in self.session.state["panes"]]

    def split(self, right=False, **kw):
        return self.session.command("split-window-right" if right else "split-window-below", **kw)

    def select(self, index):
        self.session.request("click", pane=index, line=0, column=0)

    def assert_cover(self):
        state = self.session.state
        panes = state["panes"]
        self.assertEqual(sum(p["active"] for p in panes), 1)
        self.assertEqual(len({p["index"] for p in panes}), len(panes))
        area = 0
        for i, pane in enumerate(panes):
            x, y, width, height = rectangle(pane)
            self.assertGreaterEqual(x, 0)
            self.assertGreaterEqual(y, 0)
            self.assertGreater(width, 0)
            self.assertGreaterEqual(height, 0)
            self.assertLessEqual(x + width, state["cols"])
            self.assertLessEqual(y + height, state["rows"] - 1)
            body = height - int(pane["modeline_visible"])
            self.assertEqual(len(pane["lines"]), body)
            self.assertGreaterEqual(pane["cursor_row"], 0)
            if body:
                self.assertLess(pane["cursor_row"], body)
            self.assertGreaterEqual(pane["cursor_col"], 0)
            self.assertEqual(pane["separator_width"], int(x + width < state["cols"]))
            self.assertLess(pane["cursor_col"], width - pane["separator_width"])
            area += width * height
            for other in panes[i + 1:]:
                a, b, w, h = rectangle(other)
                self.assertTrue(x + width <= a or a + w <= x or y + height <= b or b + h <= y)
        self.assertEqual(area, state["cols"] * (state["rows"] - 1))

    def test_repeated_vertical_split_only_halves_selected_window(self):
        self.session.keys("C-x", "2", "C-x", "2")
        self.assertEqual(self.rects(), [(0, 0, 120, 12), (0, 12, 120, 12), (0, 24, 120, 24)])
        self.session.keys("C-x", "o", "C-x", "2")
        self.assertEqual(self.rects(), [(0, 0, 120, 12), (0, 12, 120, 6), (0, 18, 120, 6), (0, 24, 120, 24)])
        self.assert_cover()

    def test_mixed_splits_keep_other_subtrees_fixed(self):
        self.split(True)
        right = self.rects()[1]
        self.split()
        self.assertEqual(self.rects(), [(0, 0, 60, 24), (0, 24, 60, 24), right])
        self.select(1)
        self.split(True)
        self.assertEqual(self.rects(), [(0, 0, 60, 24), (0, 24, 30, 24), (30, 24, 30, 24), right])
        self.assertEqual(self.session.pane["index"], 1)
        self.assert_cover()

    def test_right_edge_separator_has_its_own_cell(self):
        self.session.set("x" * 300)
        self.split(True)
        self.assertEqual([p["separator_width"] for p in self.session.state["panes"]], [1, 0])
        for pane in self.session.state["panes"]:
            self.assertEqual(len(pane["lines"][0]["text"]), pane["width"] - pane["gutter"] - pane["separator_width"])
        self.session.request("point", byte=250)
        self.assert_cover()
        self.split()
        self.assertEqual([p["separator_width"] for p in self.session.state["panes"]], [1, 1, 0])
        self.session.command("delete-other-windows")
        self.assertEqual(self.session.pane["separator_width"], 0)
        self.assert_cover()

    def test_odd_split_gives_extra_cell_to_original_window(self):
        self.resize(24, 81)
        self.split(True)
        self.assertEqual(self.rects(), [(0, 0, 41, 23), (41, 0, 40, 23)])
        self.split()
        self.assertEqual(self.rects(), [(0, 0, 41, 12), (0, 12, 41, 11), (41, 0, 40, 23)])
        self.split(True)
        self.assertEqual(self.rects(), [(0, 0, 21, 12), (21, 0, 20, 12), (0, 12, 41, 11), (41, 0, 40, 23)])

    def test_cyclic_order_uses_display_order_after_nested_split(self):
        self.split(True)
        self.split()
        self.select(1)
        self.split(True)
        self.select(0)
        observed = []
        for _ in range(5):
            observed.append(rectangle(self.session.pane))
            self.session.keys("C-x", "o")
        self.assertEqual(observed, self.rects() + self.rects()[:1])
        self.session.command("other-window", count=-2)
        self.assertEqual(self.session.pane["index"], 3)

    def test_same_direction_delete_absorbs_into_previous_sibling(self):
        self.split(True)
        self.split(True)
        self.assertEqual(self.rects(), [(0, 0, 30, 48), (30, 0, 30, 48), (60, 0, 60, 48)])
        self.select(1)
        self.session.keys("C-x", "0")
        self.assertEqual(self.rects(), [(0, 0, 60, 48), (60, 0, 60, 48)])
        self.assertEqual(self.session.pane["index"], 0)

    def test_delete_last_does_not_rebalance_earlier_siblings(self):
        self.split(True)
        self.split(True)
        self.select(2)
        self.session.command("delete-window")
        self.assertEqual(self.rects(), [(0, 0, 30, 48), (30, 0, 90, 48)])

    def test_delete_first_expands_next_sibling(self):
        self.split(True)
        self.split(True)
        self.session.command("delete-window")
        self.assertEqual(self.rects(), [(0, 0, 60, 48), (60, 0, 60, 48)])

    def test_deletion_recombines_same_direction_subtrees(self):
        self.split(True)
        self.split()
        self.select(1)
        self.split(True)
        self.select(0)
        self.session.command("delete-window")
        self.assertEqual(self.rects(), [(0, 0, 30, 48), (30, 0, 30, 48), (60, 0, 60, 48)])
        self.select(2)
        self.session.command("delete-window")
        self.assertEqual(self.rects(), [(0, 0, 30, 48), (30, 0, 90, 48)])

    def test_delete_only_window_is_rejected(self):
        before = self.rects()
        self.session.command("delete-window", expected=False)
        self.assertEqual(self.rects(), before)

    def test_delete_others_keeps_selected_buffer_point_and_view(self):
        self.session.set("a\nb\nc\nd\n", point=6)
        self.split(True)
        self.session.request("point", byte=0)
        self.session.command("other-window")
        self.assertEqual(self.session.pane["point"], 6)
        self.session.keys("C-x", "1")
        self.assertEqual(self.rects(), [(0, 0, 120, 48)])
        self.assertEqual(self.session.pane["point"], 6)
        self.split()
        self.assertEqual(self.rects(), [(0, 0, 120, 24), (0, 24, 120, 24)])

    def test_resize_collapse_is_temporary_and_preserves_tree(self):
        self.split(True)
        self.split()
        self.select(1)
        before = self.rects()
        for rows, cols in ((1, 1), (2, 1), (2, 12), (3, 10), (4, 24), (10, 20), (200, 500)):
            with self.subTest(rows=rows, cols=cols):
                self.resize(rows, cols)
                self.assert_cover()
                self.assertEqual(self.session.pane["index"], 1)
                self.resize(49, 120)
                self.assertEqual(self.rects(), before)

    def test_small_window_rejects_split_without_changing_geometry(self):
        self.resize(7, 23)
        before = self.rects()
        self.split(True, expected=False)
        self.assertEqual(self.rects(), before)
        self.split()
        before = self.rects()
        self.split(expected=False)
        self.assertEqual(self.rects(), before)
        self.resize(1, 1)
        self.split(expected=False)
        self.resize(7, 23)
        self.assertEqual(self.rects(), before)

    def test_split_uses_dimensions_from_request_without_snapshot(self):
        self.session.command("split-window-below", rows=7, cols=80, no_snapshot=True)
        self.session.request("snapshot")
        self.assertEqual(self.rects(), [(0, 0, 80, 3), (0, 3, 80, 3)])
        self.session.command("split-window-below", no_snapshot=True, expected=False)
        self.session.request("snapshot")
        self.assertEqual(self.rects(), [(0, 0, 80, 3), (0, 3, 80, 3)])
        self.assert_cover()

    def test_scroll_and_recenter_use_selected_window_height(self):
        self.session.set("".join(f"{i:03}\n" for i in range(200)))
        self.split()
        self.split()
        self.session.command("scroll-up-command")
        self.assertEqual(self.session.pane["point"], 9 * 4)
        self.assertEqual(self.session.pane["top"], 9)
        self.session.command("scroll-down-command")
        self.assertEqual(self.session.pane["point"], 0)
        self.session.request("point", byte=80 * 4)
        self.session.command("recenter-top-bottom")
        self.assertEqual(self.session.pane["top"], 75)
        self.assertEqual(self.session.pane["cursor_row"], 5)

    def test_close_preview_restores_nested_layout_and_points(self):
        self.session.set("".join(f"{i:03}\n" for i in range(80)), point=100)
        self.split(True)
        self.split()
        self.session.request("point", byte=200)
        before = [(rectangle(p), p["point"]) for p in self.session.state["panes"]]
        self.session.command("save-some-buffers")
        self.session.keys("?")
        self.assertIn("*Save Help*", [p["name"] for p in self.session.state["panes"]])
        self.session.keys("C-g")
        self.assertEqual([(rectangle(p), p["point"]) for p in self.session.state["panes"]], before)

    def test_window_limit_and_repeated_slot_reuse(self):
        self.resize(129, 256)
        for _ in range(7):
            biggest = max(self.session.state["panes"], key=lambda p: p["width"] * p["height"])
            self.select(biggest["index"])
            self.split(right=biggest["width"] >= biggest["height"] * 2)
        self.assertEqual(len(self.rects()), 8)
        self.split(expected=False)
        for _ in range(70):
            self.session.command("delete-window")
            self.assert_cover()
            biggest = max(self.session.state["panes"], key=lambda p: p["width"] * p["height"])
            self.select(biggest["index"])
            self.split(right=biggest["width"] >= biggest["height"] * 2)
            self.assertEqual(len(self.rects()), 8)
            self.assert_cover()

    def test_random_window_operations_tile_without_overlap_or_lost_selection(self):
        rng = random.Random(7600207)
        self.session.set("\t日本語\n" * 100)
        for _ in range(1200):
            action = rng.randrange(8)
            if action < 2:
                before = self.rects()
                active = self.session.pane["index"]
                result = self.split(bool(action), expected=None)
                if not result["ok"]:
                    self.assertEqual(self.rects(), before)
                elif len(before) > 1:
                    after = self.rects()
                    self.assertEqual(after[:active], before[:active])
                    self.assertEqual(after[active + 2:], before[active + 1:])
            elif action == 2:
                self.session.command("delete-window", expected=None)
            elif action == 3:
                self.session.command("other-window", count=rng.randint(-15, 15))
            elif action == 4:
                self.resize(rng.randint(1, 200), rng.randint(1, 500))
            elif action == 5:
                self.session.request("point", byte=rng.randrange(100) * len("\t日本語\n".encode()))
            elif action == 6:
                self.session.command("recenter-top-bottom")
            else:
                self.session.command("delete-other-windows")
            self.assert_cover()


if __name__ == "__main__":
    unittest.main()
