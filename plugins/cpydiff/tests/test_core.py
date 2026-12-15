import random
import unittest
import tempfile
from pathlib import Path

import cpydiff as cd


class Algorithm(unittest.TestCase):
    def test_eol(self):
        text = "あ\r\nb\rc\n\ne\u2028a\u0085\v\f🙂"
        lines = cd._lines(text)
        self.assertEqual(lines, ("あ\r\n", "b\r", "c\n", "\n", "e\u2028a\u0085\v\f🙂"))
        self.assertEqual(cd._lines(""), ())
        self.assertEqual(cd._lines("\r\n"), ("\r\n",))
        for i, p in enumerate(cd._offsets(lines)):
            self.assertEqual(text.encode()[:p].decode(), "".join(lines[:i]))

    def test_exact(self):
        a, b = ("a", "b", "c"), ("a", "d", "c", "e")
        self.assertEqual(cd._diff(a, b), [(1, 2, 1, 2, False), (3, 3, 3, 4, False)])
        self.assertEqual(cd._diff(a, a), [])
        self.assertEqual(cd._diff((), ()), [])
        self.assertEqual(cd._diff(b, ()), [(0, 4, 0, 0, False)])

    def test_ignore_space(self):
        a, b = ("日 本\t\n",), ("日本\n",)
        self.assertEqual(cd._keys(a, True), b)
        self.assertNotEqual(cd._keys(a, True), cd._keys(("日本\r\n",), True))

    def test_boundary_guard(self):
        with self.assertRaises(cd._Stop):
            cd._splice(("x\r", "old\n", "\n"), 1, 2, (), 0, 0)
        with self.assertRaises(cd._Stop):
            cd._splice(("x",), 1, 1, ("y",), 0, 1)

    def test_limits(self):
        with self.assertRaises(cd._Stop):
            cd._lines("\n" * (cd._MAX_LINES+1))
        a, b = ("a\n",) * 2000 + ("b\n",) * 2000, ("b\n",) * 2000 + ("a\n",) * 2000
        self.assertTrue(any(x[-1] for x in cd._diff(a, b)))
        with self.assertRaises(cd._Stop):
            cd._Merge(a, b, a)
        self.assertFalse(cd._diff(("a",)*5000, ("b",)*5000)[0][-1])

    def test_myers_minimal(self):
        rng = random.Random(922)
        for _ in range(1500):
            a, b = [[rng.randrange(4) for _ in range(rng.randrange(25))] for _ in range(2)]
            runs = cd._myers(a, b, 0, len(a), 0, len(b), [600000])
            prev = [0] * (len(b)+1)
            for xa in a:
                row = [0]
                for j, yb in enumerate(b):
                    row.append(prev[j]+1 if xa == yb else max(row[-1], prev[j+1]))
                prev = row
            self.assertEqual(sum(x[2] for x in runs), prev[-1])
            i = k = 0
            for x, y, n in runs:
                self.assertTrue(x >= i and y >= k and a[x:x+n] == b[y:y+n])
                i, k = x+n, y+n

    def test_roundtrip(self):
        rng = random.Random(5192)
        for i in range(2000):
            limit = 220 if i < 300 else 30
            sigma = rng.choice((2, 7, 500))
            a, b = [tuple(rng.randrange(sigma) for _ in range(rng.randrange(limit)))
                    for _ in range(2)]
            x, y = list(a), list(b)
            changes = cd._diff(a, b)
            for i, j, k, l, _ in reversed(changes):
                x[i:j], y[k:l] = b[k:l], a[i:j]
            self.assertEqual(tuple(x), b)
            self.assertEqual(tuple(y), a)

    def test_merge_properties(self):
        rng = random.Random(91293)
        for _ in range(400):
            a, b = [tuple(rng.choices(("X\n", "Y\n", "Z\n"), k=rng.randrange(18)))
                    for _ in range(2)]
            for base, first, last in [(a,a,b), (a,b,a), (a,b,b)]:
                self.assertEqual(cd._Merge(base, first, last).result(), b)

    def test_merge_adjacency_and_insertions(self):
        lines = cd._lines
        m = cd._Merge(lines("one\ntwo\nthree\n"), lines("1\ntwo\nthree\n"),
                      lines("one\n2\nthree\n"))
        self.assertEqual(m.result(), lines("1\n2\nthree\n"))
        for a, b, base in [("a", "b", ""), ("a\nx\n", "b\nx\n", "x\n"),
                           ("a\n", "", "b\n"), ("a", "b\nz\n", "b\n")]:
            m = cd._Merge(lines(base), lines(a), lines(b))
            with self.assertRaises(cd._Stop):
                m.result()
            for side, expected in enumerate((a, b, base)):
                m.choices[0] = side
                self.assertEqual(m.result(), lines(expected))

    def test_folded_virtual_alignment(self):
        a = ("one\n",)*120000 + ("x\n",)
        b = a[:-1] + ("y\n", "z\n")
        layout = cd._Layout((a, b), cd._diff(a, b), True)
        self.assertEqual(layout.total, 9)
        (aa, bb), selected = layout.draw(0, 0, 0, None)
        self.assertEqual(len(aa), len(bb))
        self.assertEqual(selected, [7, 8])
        self.assertIn("119994 unchanged", aa[3])
        self.assertIn("z", bb[8])
        self.assertTrue(aa[8].endswith("."))

    def test_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            a, b = Path(temp)/"a", Path(temp)/"b"
            for d in [a, b]:
                (d/"sub").mkdir(parents=True)
                (d/"same").write_bytes(b"\0\1")
                (d/"loop").symlink_to(d)
                (d/"sub"/"x").write_bytes(d.name.encode())
            (a/"extra").touch()
            (b/"only").mkdir()
            self.assertEqual(cd._directories([a,b]), [
                ("A only","extra"), ("SKIP","loop"), ("B only","only"), ("DIFF","sub/x")])
