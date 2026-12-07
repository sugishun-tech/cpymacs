#!/usr/bin/env python3
"""Black-box safety policy: exact bytes, reviewed revisions, independent UCD oracle."""
from pathlib import Path
import json
import random
import re
import tempfile
import unittest

from test_integration import ROOT, Session


class TextSafety(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cpymacs-safety-')
        self.root = Path(self.temp.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temp.cleanup()

    def opened(self, data=b'', name='sample.txt', config=None, mode='--safety'):
        path = self.root / name
        path.write_bytes(data)
        args = ['--config', config] if config else ['--no-python']
        if mode is not None:
            args.insert(0, mode)
        session = Session(*args, path)
        self.sessions.append(session)
        return session, path

    def report(self, session):
        return session.request('safety_check', no_snapshot=True)['result']

    def approve(self, session):
        session.command('safety-check')
        session.command('safety-approve')

    def test_fast_explicit_inspection_has_no_implicit_saved_baseline(self):
        original = 'known\u200b\r\nspace\xa0\n'
        session, path = self.opened(original.encode(), mode='--fast')
        report = self.report(session)
        self.assertFalse(report['baseline_known'])
        self.assertFalse(report['automatic_guard'])
        self.assertEqual(report['execution_mode'], 'fast')
        self.assertEqual(report['unreviewed_characters'], 2)
        session.command('safety-check')
        self.assertIn('fast mode', session.state['message'])
        self.assertIn('no recorded baseline', session.state['message'])
        session.command('safety-next')
        self.assertIn('UNREVIEWED (no baseline)', session.state['message'])
        session.command('safety-approve', expected=False)
        self.assertIn('fast mode', session.state['message'])
        self.assertEqual(session.text(), original)
        # An explicit inspection never turns on the automatic save guard or
        # silently trusts the contents just because a fast save succeeded.
        session.command('end-of-buffer')
        session.request('insert', text='new\u2060\r')
        session.request('save')
        self.assertEqual(path.read_bytes(), (original + 'new\u2060\r').encode())
        report = self.report(session)
        self.assertFalse(report['baseline_known'])
        self.assertEqual(report['unreviewed_characters'], 3)
        self.assertFalse((self.root / '.cpymacs-backups').exists())

    def test_safety_mode_reports_a_recorded_disk_baseline(self):
        session, _ = self.opened('old\u200b\n'.encode())
        report = self.report(session)
        self.assertTrue(report['baseline_known'])
        self.assertTrue(report['automatic_guard'])
        self.assertEqual(report['execution_mode'], 'safety')
        self.assertEqual(report['special_characters'], 1)
        self.assertEqual(report['unreviewed_characters'], 0)

    def test_next_inspection_skips_clean_lines_and_wraps_from_every_boundary(self):
        text = '\u200bfirst\nclean\n日\xa0tail\r\n\rplain\u2060end\x1b'
        session, _ = self.opened(text.encode(), mode='--fast')
        dangerous = {'\u200b', '\xa0', '\u2060', '\x1b'}
        positions = [len(text[:index].encode()) for index, char in enumerate(text) if char in dangerous]
        for index in range(len(text) + 1):
            point = len(text[:index].encode())
            session.request('point', byte=point)
            session.command('safety-next')
            expected = next((offset for offset in positions if offset > point), positions[0])
            self.assertEqual(session.pane['point'], expected, f'point={point}')
        self.assertEqual(session.text(), text)

    def test_each_representative_special_character_blocks_save_without_changing_bytes(self):
        characters = [0x1b, 0xb, 0xc, 0x7f, 0x85, 0xa0, 0xad, 0x61c, 0x200b,
                      0x200c, 0x200d, 0x2028, 0x2029, 0x202e, 0x2060, 0x2066,
                      0x2069, 0x3000, 0xfe0f, 0xfeff, 0xfffd, 0xfdd0, 0x10ffff,
                      0xe0061, 0xe0100, 0x115f, 0x1bca0]
        for i, cp in enumerate(characters):
            with self.subTest(codepoint=f'U+{cp:04X}'):
                session, path = self.opened(b'old\n', f'sample-{i}.txt')
                session.request('insert', text='a' + chr(cp))
                before = session.text()
                report = self.report(session)
                self.assertTrue(report['complete'])
                self.assertEqual(report['unreviewed_characters'], 1)
                session.request('save', expected=False)
                session.request('save', force=True, expected=False)
                self.assertEqual(path.read_bytes(), b'old\n')
                self.assertEqual(session.text(), before)
                self.assertFalse((self.root / '.cpymacs-backups').exists())

    def test_approval_is_explicit_and_preserves_all_bytes(self):
        session, path = self.opened()
        text = '日e\u0301\u200b\xa0\x1b[31m\ufeff\u202e\n'
        session.set(text)
        session.command('safety-approve', expected=False)
        session.request('save', expected=False)
        self.approve(session)
        self.assertTrue(self.report(session)['approved'])
        session.request('save')
        self.assertEqual(path.read_bytes(), text.encode())
        self.assertEqual(self.report(session)['unreviewed_characters'], 0)

    def test_any_edit_expires_revision_approval_even_after_undo(self):
        session, path = self.opened()
        session.set('x\u200b')
        self.approve(session)
        session.request('insert', text='a')
        session.command('undo')
        self.assertEqual(session.text(), 'x\u200b')
        session.command('safety-approve', expected=False)
        session.request('save', expected=False)
        self.approve(session)
        session.request('save')
        self.assertEqual(path.read_bytes(), 'x\u200b'.encode())

    def test_existing_risky_lines_survive_unrelated_edits_and_exact_roundtrip(self):
        original = b'\xef\xbb\xbf' + 'old\u200b\r\nspace\xa0\nnormal\r'.encode()
        session, path = self.opened(original)
        self.assertEqual(self.report(session)['unreviewed_characters'], 0)
        session.request('save')
        self.assertEqual(path.read_bytes(), original)
        session.command('end-of-buffer')
        session.request('insert', text='尾')
        session.request('save')
        self.assertEqual(path.read_bytes(), original + '尾'.encode())

    def test_modified_risky_line_is_reviewed_even_when_codepoint_count_is_unchanged(self):
        session, path = self.opened('trusted\u200b = 1\n'.encode())
        session.set('different\u200b = 1\n')
        self.assertEqual(self.report(session)['unreviewed_characters'], 1)
        session.request('save', expected=False)
        self.assertEqual(path.read_bytes(), 'trusted\u200b = 1\n'.encode())

    def test_risky_line_duplication_is_detected_but_relocation_is_allowed(self):
        original = 'safe\nknown\u200b\n'
        session, path = self.opened(original.encode())
        session.set('known\u200b\nsafe\n')
        session.request('save')
        session.set('known\u200b\nknown\u200b\nsafe\n')
        self.assertEqual(self.report(session)['unreviewed_characters'], 1)
        session.request('save', expected=False)

    def test_removing_special_characters_and_undoing_accidental_insert_is_safe(self):
        session, path = self.opened('a\u200b\n'.encode())
        session.set('a\n')
        session.request('save')
        session.request('insert', text='\u202e')
        session.command('undo')
        session.request('save')
        self.assertEqual(path.read_bytes(), b'a\n')

    def test_legitimate_unicode_is_not_normalized_or_rejected(self):
        text = '日本語 Hébreu שָׁלוֹם e\u0301 é 😀 𠮷\t\n'
        session, path = self.opened()
        session.set(text)
        self.assertEqual(self.report(session)['special_characters'], 0)
        session.request('save')
        self.assertEqual(path.read_bytes(), text.encode())

    def test_new_mixed_endings_block_and_explicit_normalization_resolves_them(self):
        session, path = self.opened(b'a\n')
        session.command('end-of-buffer')
        session.request('insert', text='b\r\n')
        report = self.report(session)
        self.assertEqual(report['eol_mask'], 3)
        self.assertTrue(report['mixed_endings_new'])
        session.request('save', expected=False)
        session.command('set-line-ending', 'lf')
        session.request('save')
        self.assertEqual(path.read_bytes(), b'a\nb\n')

    def test_intentional_mixed_endings_can_be_approved_without_conversion(self):
        session, path = self.opened()
        text = 'a\r\nb\rc\nend'
        session.set(text)
        session.request('save', expected=False)
        self.approve(session)
        session.request('save')
        self.assertEqual(path.read_bytes(), text.encode())

    def test_terminal_paste_uses_destination_eols_without_false_mixture(self):
        session, path = self.opened(b'old\r\n')
        session.command('end-of-buffer')
        session.request('terminal_paste', text='new\nlast\rfinal\r\n')
        self.assertFalse(self.report(session)['mixed_endings_new'])
        session.request('save')
        self.assertEqual(path.read_bytes(), b'old\r\nnew\r\nlast\r\nfinal\r\n')

    def test_save_hook_is_checked_after_it_changes_text(self):
        config = self.root / 'init.py'
        config.write_text("api.on('before_save', lambda editor: editor.insert('\\u200b'))\n")
        session, path = self.opened(b'old', config=config)
        session.request('save', expected=False)
        self.assertEqual(path.read_bytes(), b'old')
        self.approve(session)
        session.request('save', expected=False)
        self.assertEqual(path.read_bytes(), b'old')

    def test_after_open_hook_cannot_baseline_an_injected_control(self):
        config = self.root / 'init.py'
        config.write_text("api.on('after_open', lambda editor: editor.insert('\\u202e'))\n")
        session, path = self.opened(b'old', config=config)
        self.assertEqual(self.report(session)['unreviewed_characters'], 1)
        session.request('save', expected=False)

    def test_approval_from_save_hook_is_rejected(self):
        config = self.root / 'init.py'
        config.write_text("def before(editor):\n    editor.run_command('safety-check')\n    editor.run_command('safety-approve')\napi.on('before_save', before)\n")
        session, path = self.opened(b'old', config=config)
        session.request('insert', text='\u200b')
        session.request('save', expected=False)
        self.assertEqual(path.read_bytes(), b'old')

    def test_next_inspects_codepoints_at_valid_utf8_boundaries(self):
        session, _ = self.opened()
        text = '日\u200bA\xa0B\x1b'
        session.set(text)
        expected = [len('日'.encode()), len('日\u200bA'.encode()), len('日\u200bA\xa0B'.encode())]
        for offset in expected + expected:
            session.command('safety-next')
            self.assertEqual(session.pane['point'], offset)
            self.assertIn('U+', session.state['message'])
        self.assertEqual(session.text(), text)

    def test_chunk_seams_long_lines_and_existing_copies(self):
        for width in range(32764, 32770):
            with self.subTest(width=width):
                initial = ('a' * width + '日\u200b\r\n').encode()
                session, path = self.opened(initial, f'seam-{width}.txt')
                self.assertEqual(self.report(session)['special_characters'], 1)
                session.command('end-of-buffer')
                session.request('insert', text='x\u2060')
                self.assertEqual(self.report(session)['unreviewed_characters'], 1)
                session.request('save', expected=False)
                self.approve(session)
                session.request('save')
                self.assertEqual(path.read_bytes(), initial + 'x\u2060'.encode())

    def test_ucd_policy_ranges_match_c_table_and_independent_membership_oracle(self):
        policy = json.loads((ROOT / 'tools/safety_ranges.json').read_text())
        ranges = policy['ranges']
        header = (ROOT / 'include/safety_ranges.h').read_text()
        self.assertEqual(ranges, [[int(a, 16), int(z, 16)] for a, z in re.findall(r'\{0x([0-9A-F]+)u,0x([0-9A-F]+)u\}', header)])
        rng = random.Random(942)
        codes = set(rng.randrange(1, 0x110000) for _ in range(2000))
        for first, last in ranges:
            codes.update(c for c in (first - 1, first, last, last + 1) if 0 < c < 0x110000)
        codes.difference_update(range(0xd800, 0xe000))
        text = ''.join(map(chr, sorted(codes)))
        expected = sum(any(first <= c <= last for first, last in ranges) for c in codes)
        session, _ = self.opened()
        session.set(text)
        report = self.report(session)
        self.assertEqual(report['special_characters'], expected)
        self.assertEqual(report['unreviewed_characters'], expected)

    def test_reports_are_bounded_but_detection_is_not_truncated(self):
        session, _ = self.opened()
        session.set(''.join(f'{i}\u200b\n' for i in range(400)))
        report = self.report(session)
        self.assertEqual(report['unreviewed_characters'], 400)
        self.assertEqual(len(report['lines']), 128)
        self.assertTrue(report['truncated'])
        session.request('save', expected=False)


if __name__ == '__main__':
    unittest.main()
