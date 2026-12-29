#!/usr/bin/env python3
"""Read actual file bytes even when stat cannot provide their length."""
from pathlib import Path
import os
import tempfile
import unittest

from test_integration import Session


class StorageRegressions(unittest.TestCase):
    def test_late_parent_creation_does_not_hide_another_buffers_destination(self):
        for mode in ('--fast', '--safety'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target = root / 'draft.txt'
                target.write_bytes(b'original')
                parent = root / 'not-created-yet'
                alias = parent / '..' / target.name
                session = Session(mode, '--no-python', target, env=dict(os.environ, CPYMACS_RECOVERY='0'))
                try:
                    session.request('open', path=str(alias))
                    session.set('second buffer')
                    parent.mkdir()
                    response = session.request('save', force=True, expected=False)
                    self.assertIn('already belongs', response['error'])
                    self.assertEqual(target.read_bytes(), b'original')
                    self.assertEqual(session.text(), 'second buffer')
                    self.assertTrue(session.pane['modified'])
                finally:
                    session.close()

    def test_reopening_through_a_late_parent_alias_reuses_the_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / 'create-later'
            alias = parent / '..' / 'draft.txt'
            session = Session('--fast', '--no-python', alias)
            try:
                session.set('unsaved')
                parent.mkdir()
                session.request('open', path=str(root / 'draft.txt'))
                self.assertEqual(session.text(), 'unsaved')
                self.assertTrue(session.pane['modified'])
            finally:
                session.close()

    def test_same_size_external_edit_with_restored_mtime_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(prefix='cpymacs-storage-') as directory:
            path = Path(directory) / 'preserved-timestamp.txt'
            path.write_bytes(b'first')
            session = Session('--no-python', path)
            try:
                original_stat = path.stat()
                session.request('insert', text='local ')
                path.write_bytes(b'other')
                os.utime(path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
                changed_stat = path.stat()
                self.assertEqual(changed_stat.st_ino, original_stat.st_ino)
                self.assertEqual(changed_stat.st_size, original_stat.st_size)
                self.assertEqual(changed_stat.st_mtime_ns, original_stat.st_mtime_ns)
                if changed_stat.st_ctime_ns == original_stat.st_ctime_ns:
                    self.skipTest('filesystem cannot distinguish this metadata change')
                session.request('save', expected=False)
                self.assertEqual(path.read_bytes(), b'other')
                self.assertEqual(session.text(), 'local first')
                session.request('save', force=True)
                self.assertEqual(path.read_bytes(), b'local first')
            finally:
                session.close()

    def test_zero_stat_size_regular_file_is_read_to_eof(self):
        path = Path('/proc/version')
        if not path.is_file() or path.stat().st_size != 0:
            self.skipTest('requires a regular Linux procfs file with zero st_size')
        expected = path.read_text()
        self.assertTrue(expected)
        session = Session('--no-python')
        try:
            session.request('open', path=str(path))
            self.assertEqual(session.text(), expected)
        finally:
            session.close()

    def test_empty_and_multichunk_files_preserve_exact_bytes(self):
        with tempfile.TemporaryDirectory(prefix='cpymacs-storage-') as directory:
            samples = (
                b'',
                b'\xef\xbb\xbf',
                ('日\r\n\talpha\r beta\n' * 6000 + 'tail\t  ').encode(),
                b'\xef\xbb\xbf' + ('日\r\n' * 2000 + 'tail').encode(),
            )
            for i, original in enumerate(samples):
                with self.subTest(length=len(original)):
                    path = Path(directory) / f'sample-{i}.txt'
                    path.write_bytes(original)
                    session = Session('--no-python', path)
                    try:
                        expected = original.removeprefix(b'\xef\xbb\xbf').decode()
                        self.assertEqual(session.text(), expected)
                        session.request('save')
                        self.assertEqual(path.read_bytes(), original)
                    finally:
                        session.close()


if __name__ == '__main__':
    unittest.main()
