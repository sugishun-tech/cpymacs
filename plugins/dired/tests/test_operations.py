"""Run under plugins/dired with python3 -m unittest discover -s tests."""
import errno
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dired import operations as ops


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "日 本"
        self.file.write_text("hello")
        self.folder = self.root / "folder"
        ops.mkdir(self.folder)

    def test_identity(self):
        before = ops.identity(self.file.lstat())
        self.assertEqual(self.file.read_text(), "hello")
        self.assertEqual(before, ops.identity(self.file.lstat()))
        self.file.write_text("new contents")
        self.assertNotEqual(before, ops.identity(self.file.lstat()))

    def test_multi_copy_move(self):
        other = self.root / "-odd\nname"
        other.write_bytes(b"\x00\xff")
        other.chmod(0o751)
        copied = ops.transfer([self.file, other], self.folder, move=False)
        self.assertEqual(copied, [self.folder / self.file.name, self.folder / other.name])
        self.assertEqual(copied[0].read_text(), "hello")
        self.assertEqual(copied[1].read_bytes(), other.read_bytes())
        self.assertEqual(copied[1].stat().st_mode & 0o777, 0o751)
        self.assertEqual(copied[1].stat().st_mtime_ns, other.stat().st_mtime_ns)
        renamed = self.root / "renamed"
        self.assertEqual(ops.transfer([copied[0]], renamed, move=True), [renamed])
        self.assertFalse(copied[0].exists())
        self.assertEqual(renamed.read_text(), "hello")
        self.assertTrue(self.file.exists())

    def test_batch_checks_before_mutation(self):
        missing = self.root / "missing"
        subset = [self.file, self.folder]
        with self.assertRaises(ValueError):
            ops.transfer(subset, missing, move=False)
        conflict = self.folder / missing.name
        conflict.symlink_to("nowhere")
        missing.touch()
        for move in (True, False):
            with self.assertRaises(FileExistsError):
                ops.transfer([self.file, missing], self.folder, move=move)
            self.assertTrue(self.file.exists())
            self.assertFalse((self.folder / self.file.name).exists())
            self.assertTrue(conflict.is_symlink())
        with self.assertRaises(OSError):
            ops.delete(subset)
        self.assertTrue(self.file.exists())

    def test_destination_appears_during_copy(self):
        target = self.root / "target"
        original = ops._copy_file

        def copy(source, staged):
            original(source, staged)
            target.write_text("concurrent")

        with patch.object(ops, "_copy_file", copy):
            with self.assertRaises(FileExistsError):
                ops.transfer([self.file], target, move=False)
        self.assertEqual(target.read_text(), "concurrent")
        self.assertEqual(self.file.read_text(), "hello")

    def test_source_changes_during_copy(self):
        target = self.root / "target"
        original = ops.shutil.copyfileobj

        def copy(src, dst):
            original(src, dst)
            self.file.write_text("concurrent")

        with patch.object(ops.shutil, "copyfileobj", copy):
            with self.assertRaisesRegex(OSError, "changed while copying"):
                ops.transfer([self.file], target, move=False)
        self.assertFalse(target.exists())
        self.assertEqual(self.file.read_text(), "concurrent")

    def test_copy_tree_symlinks_and_recursive_delete(self):
        (self.folder / "regular").write_text("hi")
        (self.folder / "broken").symlink_to("nowhere")
        (self.folder / "outside").symlink_to(self.root)
        copy = self.root / "copy"
        ops.transfer([self.folder], copy, move=False)
        self.assertEqual((copy / "regular").read_text(), "hi")
        self.assertEqual(os.readlink(copy / "broken"), "nowhere")
        self.assertEqual((copy / "outside").readlink(), self.root)
        ops.delete([copy], recursive=True)
        self.assertFalse(copy.exists())
        self.assertTrue(self.file.exists())

    def test_refuse_descendant_including_alias(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder)
        for move in (False, True):
            for dest in (self.folder, alias / "inside"):
                with self.assertRaises(ValueError):
                    ops.transfer([self.folder], dest, move=move)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_links(self):
        hard = self.root / "hard"
        ops.link(self.file, hard, symbolic=False)
        self.assertTrue(hard.samefile(self.file))
        with self.assertRaises(FileExistsError):
            ops.link(self.file, hard, symbolic=True)
        alias = self.root / "alias"
        ops.link(self.folder, alias, symbolic=True)
        self.assertTrue(alias.is_symlink())
        ops.delete([alias], recursive=True)
        self.assertTrue(self.folder.is_dir())
        broken = self.root / "broken"
        broken.symlink_to("nowhere")
        copied, = ops.transfer([broken], self.folder, move=False)
        self.assertEqual(os.readlink(copied), "nowhere")
        ops.delete([copied, broken])
        ops.delete([self.folder])

    def test_special_file_does_not_leave_partial_tree(self):
        os.mkfifo(self.folder / "pipe")
        before = set(self.root.iterdir())
        with self.assertRaises(OSError):
            ops.transfer([self.folder], self.root / "copy", move=False)
        self.assertEqual(before, set(self.root.iterdir()))

    def test_partial_move_reports_progress(self):
        target = self.root / "target"
        target.mkdir()
        original = ops._rename

        def rename(source, dest):
            if source == self.folder:
                raise OSError(errno.EXDEV, "Cross-device link")
            original(source, dest)

        with patch.object(ops, "_rename", rename):
            with self.assertRaisesRegex(OSError, "1 of 2"):
                ops.transfer([self.file, self.folder], target, move=True)
        self.assertTrue(self.folder.exists())
        self.assertEqual((target / self.file.name).read_text(), "hello")

    def test_batch_delete_rechecks_later_entries(self):
        victim = self.root / "second"
        victim.write_text("old")
        replacement = self.root / "replacement"
        replacement.write_text("new")
        unlink = Path.unlink

        def change_next(path):
            unlink(path)
            if path == self.file:
                replacement.replace(victim)

        with patch.object(Path, "unlink", change_next):
            with self.assertRaisesRegex(OSError, "Deleted 1 of 2.*changed"):
                ops.delete([self.file, victim])
        self.assertEqual(victim.read_text(), "new")

    def test_batch_with_hardlinked_siblings(self):
        sibling = self.root / "second"
        os.link(self.file, sibling)
        sources = [self.file, sibling]
        linked = ops.links(sources, self.folder, symbolic=False)
        self.assertTrue(all(self.file.samefile(path) for path in linked))
        ops.delete(linked)
        ops.transfer(sources, self.folder, move=True)
        self.assertTrue(linked[0].samefile(linked[1]))

    def test_link_preflight_and_relative_alias(self):
        with self.assertRaisesRegex(ValueError, "hard-link"):
            ops.links([self.file, self.folder], self.folder, symbolic=False)
        self.assertFalse((self.folder / self.file.name).exists())
        subdir = self.folder / "subdir"
        subdir.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(subdir)
        target, = ops.links([self.file], alias, symbolic=True, relative=True)
        self.assertEqual(target.readlink(), Path("../..") / self.file.name)
        self.assertTrue(target.samefile(self.file))

    def test_batch_special_file_is_rejected_before_copying(self):
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        with self.assertRaises(OSError):
            ops.transfer([self.file, fifo], self.folder, move=False)
        self.assertEqual(list(self.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
