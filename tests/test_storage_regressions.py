#!/usr/bin/env python3
"""Read actual file bytes even when stat cannot provide their length."""
from pathlib import Path
import tempfile
import unittest

from test_integration import Session


class StorageRegressions(unittest.TestCase):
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
