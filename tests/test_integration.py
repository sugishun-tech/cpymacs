#!/usr/bin/env python3
"""Black-box native-backend tests. No third-party Python packages are required."""
from __future__ import annotations
import json
import errno
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve()) if len(sys.argv) > 1 else str(Path('build/cpymacs').resolve())
ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / 'examples' / 'dotemacs.py'


class Session:
    def __init__(self, *args: str, env: dict | None = None):
        self.errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen([BINARY, '--batch', '--no-user-config', *map(str, args)],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.errors, env=env)
        self.state = None
        self.request('hello', rows=12, cols=90)

    def request(self, op: str, expected: bool | None = True, **fields):
        message = {'op': op, **fields}
        self.proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b'\n')
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            self.errors.seek(0)
            raise AssertionError(f'Backend terminated: {self.errors.read().decode(errors="replace")}')
        response = json.loads(line)
        if expected is not None and response.get('ok') != expected:
            raise AssertionError(f'{message!r}: {response!r}')
        if 'state' in response:
            self.state = response['state']
        return response

    def keys(self, *keys, expected=True):
        return self.request('keys', keys=list(keys), expected=expected)

    def command(self, name, argument=None, **kw):
        if argument is not None:
            kw['argument'] = argument
        return self.request('command', name=name, **kw)

    def text(self):
        return self.request('get_text', no_snapshot=True)['result']

    def set(self, text, point=0):
        self.request('set_text', text=text)
        self.request('point', byte=point)

    @property
    def pane(self):
        return next(p for p in self.state['panes'] if p['active'])

    def close(self):
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            code = self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            raise AssertionError('Backend did not stop after EOF')
        self.proc.stdout.close()
        self.errors.seek(0)
        errors = self.errors.read().decode(errors='replace')
        self.errors.close()
        if code != 0 or 'AddressSanitizer' in errors or 'runtime error:' in errors:
            raise AssertionError(f'Backend exit {code}: {errors}')


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='cpymacs-test-')
        self.directory = Path(self.temp.name)
        self.sessions = []

    def tearDown(self):
        try:
            for session in self.sessions:
                session.close()
        finally:
            self.temp.cleanup()

    def session(self, *args, **kw):
        result = Session(*args, **kw)
        self.sessions.append(result)
        return result

    def config(self, content):
        path = self.directory / f'config-{len(list(self.directory.glob("config-*")))}.py'
        path.write_text(content)
        return path

    def mouse_select(self, session, start, end, *, start_line=0, end_line=0):
        session.request('click', line=start_line, column=start)
        session.request('click', line=end_line, column=end, extend=True)
        self.assertTrue(session.pane['mark_active'])
        self.assertEqual(session.pane['selection_origin'], 'mouse')

    def test_default_four_spaces(self):
        s = self.session()
        s.keys('TAB', 'x', 'RET', 'TAB')
        self.assertEqual(s.text(), '    x\n    ')
        self.assertEqual(s.pane['tab_width'], 4)

    def test_without_python(self):
        s = self.session('--no-python', str(self.directory / 'sample.py'))
        self.assertEqual(s.pane['mode'], 'fundamental-mode')
        s.keys('TAB')
        self.assertEqual(s.text(), '    ')

    def test_emacs_char_and_line_motion(self):
        s = self.session()
        s.set('abc\ndef\nghi')
        s.keys('C-f', 'C-f', 'C-n')
        self.assertEqual(s.pane['point'], 6)
        s.keys('C-a', 'C-e', 'C-p', 'C-b')
        self.assertEqual(s.pane['point'], 2)
        s.keys('M->')
        self.assertEqual(s.pane['point'], 11)
        s.keys('M-<')
        self.assertEqual(s.pane['point'], 0)

    def test_goal_column_recovers_after_short_line(self):
        s = self.session()
        s.set('abcdef\nx\nabcdef', 5)
        s.keys('C-n')
        self.assertEqual(s.pane['point'], 8)
        s.keys('C-n')
        self.assertEqual(s.pane['point'], 14)

    def test_end_of_line_and_kill_at_final_empty_line(self):
        s = self.session()
        for content in ('', 'a', 'a\n', '\n', 'a\n\n', '日本語\n', 'a\r\n'):
            with self.subTest(content=repr(content)):
                end = len(content.encode())
                s.set(content, end)
                s.keys('C-e')
                self.assertEqual(s.pane['point'], end)
                s.keys('C-k', 'C-d')
                self.assertEqual(s.text(), content)
                self.assertEqual(s.pane['point'], end)

    def test_literal_crlf_motion_deletion_and_mouse_column(self):
        s = self.session()
        original = 'ab\r\ncd\r\nef'
        s.set(original)
        s.keys('C-e')
        self.assertEqual(s.pane['point'], 2)
        s.keys('C-f')
        self.assertEqual(s.pane['point'], 4)
        s.keys('C-b')
        self.assertEqual(s.pane['point'], 2)
        s.keys('C-d')
        self.assertEqual(s.text(), 'abcd\r\nef')
        s.keys('C-/')
        self.assertEqual(s.text(), original)
        s.request('point', byte=4)
        s.keys('DEL')
        self.assertEqual(s.text(), 'abcd\r\nef')
        self.assertEqual(s.pane['point'], 2)
        s.keys('C-/')
        s.request('click', line=0, column=999)
        self.assertEqual(s.pane['point'], 2)
        s.keys('C-k')
        self.assertEqual(s.text(), 'abcd\r\nef')

    def test_long_line_backward_columns_and_tab_fallback(self):
        s = self.session()
        prefix = 'a' * 12000
        text = prefix + '日本語\tXYZ'
        s.set(text, len(text.encode()))
        def column():
            return s.pane['left'] + s.pane['cursor_col'] - s.pane['gutter']
        self.assertEqual(column(), 12011)
        for expected in (12010, 12009, 12008, 12006, 12004, 12002, 12000):
            s.keys('C-b')
            self.assertEqual(column(), expected)
        # Cross the viewport's left edge, exercising reverse seeking too.
        for index in range(100):
            s.keys('DEL')
            self.assertEqual(column(), 11999 - index)
        self.assertEqual(s.text(), 'a' * 11900 + '日本語\tXYZ')
        s.request('click', line=0, column=11903)
        self.assertEqual(s.pane['point'], 11903)  # Byte before the wide 本 glyph.
        self.assertEqual(column(), 11902)

    def test_unicode_codepoints_and_byte_boundaries(self):
        s = self.session()
        s.set('a\u03bb\u65e5\U0001f600z')
        s.keys('C-f', 'C-f', 'C-f')
        self.assertEqual(s.pane['point'], 6)
        s.command('goto-char', '4')
        self.assertEqual(s.pane['point'], 6)
        s.request('point', byte=2, expected=False)
        s.request('replace', start=1, end=2, text='x', expected=False)
        s.keys('C-d')
        self.assertEqual(s.text(), 'a\u03bb\u65e5z')
        s.keys('DEL')
        self.assertEqual(s.text(), 'a\u03bbz')
        self.assertEqual(s.pane['characters'], 3)

    def test_numeric_prefix_and_cancel(self):
        s = self.session()
        s.keys('C-u', 'C-u', 'x', 'M-3', 'y')
        self.assertEqual(s.text(), 'x'*16 + 'yyy')
        s.keys('M--', 'M-2', 'C-f')
        self.assertEqual(s.pane['point'], 17)
        s.keys('C-x', 'C-g', 'z')
        self.assertEqual(s.text(), 'x'*16 + 'yzyy')

    def test_word_motion_and_case(self):
        s = self.session()
        s.set('one two_three FOUR')
        s.keys('M-f')
        self.assertEqual(s.pane['point'], 3)
        s.keys('M-f')
        self.assertEqual(s.pane['point'], 7)
        s.keys('M-b', 'M-u')
        self.assertEqual(s.text(), 'one TWO_three FOUR')
        s.keys('M->', 'M-b', 'M-c')
        self.assertEqual(s.text(), 'one TWO_three Four')

    def test_mark_kill_yank(self):
        s = self.session()
        s.set('alpha beta')
        s.keys('C-SPC', 'M-f', 'C-w')
        self.assertEqual(s.text(), ' beta')
        s.keys('M->', 'C-y')
        self.assertEqual(s.text(), ' betaalpha')
        s.keys('C-x', 'C-x')
        self.assertEqual(s.pane['point'], 5)
        self.assertTrue(s.pane['mark_active'])

    def test_consecutive_kills_append(self):
        s = self.session()
        s.set('one\ntwo\nthree')
        s.keys('C-k', 'C-k', 'C-k')
        self.assertEqual(s.text(), '\nthree')
        self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], 'one\ntwo')
        s.keys('C-y')
        self.assertEqual(s.text(), 'one\ntwo\nthree')

    def test_yank_pop(self):
        s = self.session()
        s.set('one two')
        s.keys('M-d', 'C-f', 'M-d', 'C-y', 'M-y')
        self.assertEqual(s.text(), ' one')
        s.keys('C-b')
        s.keys('M-y', expected=False)

    def test_external_yank_joins_ring(self):
        s = self.session()
        s.set('old')
        s.keys('C-k')
        s.request('yank_external', text='external')
        self.assertEqual(s.text(), 'external')
        s.keys('M-y')
        self.assertEqual(s.text(), 'old')

    def test_clipboard_copy_keeps_selection_and_existing_yank(self):
        s = self.session()
        s.set('OLD')
        s.keys('C-k', 'C-g')
        s.set('NEW')
        s.keys('C-k', 'C-y')
        generation = s.state['kill_generation']
        self.mouse_select(s, 0, 3)
        state_id = s.state['state_id']
        before = (s.pane['point'], s.pane['mark'])
        copied = s.request('clipboard_copy')['result']
        self.assertEqual(copied, 'NEW')
        self.assertEqual(s.state['state_id'], state_id)
        self.assertEqual((s.pane['point'], s.pane['mark']), before)
        self.assertTrue(s.pane['mark_active'])
        self.assertEqual(s.pane['selection_origin'], 'mouse')
        self.assertEqual(s.state['kill_generation'], generation)
        # Copy is read-only, so an earlier valid keyboard yank remains valid.
        s.keys('M-y')
        self.assertEqual(s.text(), 'OLD')

    def test_clipboard_cut_and_paste_do_not_enter_kill_ring(self):
        s = self.session()
        s.set('KEYBOARD')
        s.keys('C-k')
        generation = s.state['kill_generation']
        s.set('left SELECT right')
        self.mouse_select(s, 5, 11)
        self.assertEqual(s.request('clipboard_cut')['result'], 'SELECT')
        self.assertEqual(s.text(), 'left  right')
        self.assertFalse(s.pane['mark_active'])
        self.assertEqual(s.state['kill_generation'], generation)
        self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], 'KEYBOARD')
        s.keys('C-/')
        self.assertEqual(s.text(), 'left SELECT right')
        s.keys('C-?')
        self.assertEqual(s.text(), 'left  right')
        s.request('clipboard_paste', text='\tCLIP\r\n  ')
        self.assertEqual(s.text(), 'left \tCLIP\r\n   right')
        self.assertEqual(s.state['kill_generation'], generation)
        self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], 'KEYBOARD')
        s.keys('C-/')
        self.assertEqual(s.text(), 'left  right')
        s.keys('C-y')
        self.assertEqual(s.text(), 'left KEYBOARD right')

    def test_clipboard_edits_invalidate_stale_yank_pop(self):
        for operation in ('clipboard_cut', 'clipboard_paste'):
            with self.subTest(operation=operation):
                s = self.session()
                s.set('RING')
                s.keys('C-k', 'C-y')
                generation = s.state['kill_generation']
                self.mouse_select(s, 0, 4)
                if operation == 'clipboard_cut':
                    s.request(operation)
                    expected = ''
                else:
                    s.request(operation, text='CLIP')
                    expected = 'CLIP'
                s.keys('M-y', expected=False)
                self.assertEqual(s.text(), expected)
                self.assertEqual(s.state['kill_generation'], generation)
                self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], 'RING')

    def test_clipboard_raw_selection_excludes_display_padding(self):
        s = self.session()
        original = 'left 日\tB \r\nright'
        s.set(original)
        self.mouse_select(s, 5, 0, end_line=1)
        self.assertEqual(s.request('clipboard_copy')['result'], '日\tB \r\n')
        self.assertEqual(s.request('hit_test', line=0, column=999)['result']['selected'], False)
        self.assertEqual(s.request('clipboard_cut')['result'], '日\tB \r\n')
        self.assertEqual(s.text(), 'left right')
        s.keys('C-/')
        self.assertEqual(s.text(), original)
        s.set('ab  \nZ')
        self.mouse_select(s, 0, 1, end_line=1)
        self.assertTrue(s.request('hit_test', line=0, column=2)['result']['selected'])
        self.assertFalse(s.request('hit_test', line=0, column=4)['result']['selected'])
        self.assertFalse(s.request('hit_test', line=0, column=999)['result']['selected'])
        self.assertEqual(s.request('clipboard_copy')['result'], 'ab  \nZ')

    def test_clipboard_readonly_and_no_selection(self):
        s = self.session()
        s.set('safe')
        self.assertEqual(s.request('clipboard_copy')['result'], '')
        self.assertEqual(s.request('clipboard_cut')['result'], '')
        self.mouse_select(s, 0, 4)
        s.keys('C-x', 'C-q')
        self.assertEqual(s.request('clipboard_copy')['result'], 'safe')
        s.request('clipboard_cut', expected=False)
        s.request('clipboard_paste', text='changed', expected=False)
        self.assertEqual(s.text(), 'safe')
        self.assertTrue(s.pane['mark_active'])
        self.assertEqual(s.pane['selection_origin'], 'mouse')

    def test_mouse_typing_deletion_and_keyboard_mark_are_distinct(self):
        s = self.session()
        for key, replacement in (('x', 'x'), ('DEL', ''), ('<delete>', ''), ('TAB', '    '), ('RET', '\n')):
            with self.subTest(key=key):
                s.set('aaSELECTzz')
                self.mouse_select(s, 2, 8)
                generation = s.state['kill_generation']
                s.keys(key)
                self.assertEqual(s.text(), 'aa' + replacement + 'zz')
                self.assertFalse(s.pane['mark_active'])
                self.assertEqual(s.state['kill_generation'], generation)
                s.keys('C-/')
                self.assertEqual(s.text(), 'aaSELECTzz')
        s.set('aaSELECTzz', 2)
        s.keys('C-SPC')
        s.command('forward-char', count=6)
        self.assertEqual(s.pane['selection_origin'], 'keyboard')
        s.keys('x')
        self.assertEqual(s.text(), 'aaSELECTxzz')

    def test_mouse_tab_via_python_command_replaces_selection(self):
        s = self.session('--config', PROFILE, self.directory / 'example.html')
        s.set('aaSELECTzz')
        self.mouse_select(s, 2, 8)
        s.keys('TAB')
        self.assertEqual(s.text(), 'aa  zz')
        s.keys('C-/')
        self.assertEqual(s.text(), 'aaSELECTzz')

    def test_mouse_arrows_collapse_and_keyboard_mark_starts_fresh(self):
        s = self.session()
        s.set('aaSELECTzz')
        self.mouse_select(s, 2, 8)
        s.keys('<left>')
        self.assertEqual(s.pane['point'], 2)
        self.assertFalse(s.pane['mark_active'])
        self.mouse_select(s, 8, 2)
        s.keys('<right>')
        self.assertEqual(s.pane['point'], 8)
        self.assertFalse(s.pane['mark_active'])
        self.mouse_select(s, 2, 8)
        s.keys('C-SPC')
        self.assertEqual(s.pane['selection_origin'], 'keyboard')
        self.assertEqual(s.pane['point'], 8)
        self.assertEqual(s.pane['mark'], 8)
        self.assertTrue(s.pane['mark_active'])
        s.keys('C-b')
        self.assertEqual(s.pane['point'], 7)
        self.assertTrue(s.pane['mark_active'])
        self.assertEqual(s.request('selection')['result'], 'T')
        self.assertEqual(s.request('clipboard_copy')['result'], 'T')
        self.assertEqual(s.pane['selection_origin'], 'keyboard')

    def test_clipboard_paste_destination_guard(self):
        s = self.session()
        s.set('abc')
        self.mouse_select(s, 0, 3)
        state = s.state['state_id']
        s.keys('x')
        s.request('clipboard_paste', text='late', expected_state_id=state, expected=False)
        self.assertEqual(s.text(), 'x')

    def test_paste_is_literal_in_python_and_one_undo(self):
        s = self.session(self.directory / 'literal.py')
        prefix = 'def f():\n    '
        clipboard = '\tif x:\r\n \treturn "日本語"  \n\n  tail\t\r'
        for operation in ('insert', 'yank_external', 'clipboard_paste'):
            with self.subTest(operation=operation):
                s.set(prefix, len(prefix))
                self.assertTrue(s.pane['auto_indent'])
                s.request(operation, text=clipboard)
                self.assertEqual(s.text(), prefix + clipboard)
                s.keys('C-/')
                self.assertEqual(s.text(), prefix)
                s.keys('C-?')
                self.assertEqual(s.text(), prefix + clipboard)

    def test_paste_replaces_selection_without_indentation(self):
        s = self.session(self.directory / 'selection.py')
        clipboard = '\tA\n  B  \n'
        for operation in ('insert', 'yank_external', 'clipboard_paste'):
            with self.subTest(operation=operation):
                s.set('left REPLACE right', 5)
                s.keys('C-SPC')
                s.command('forward-char', count=7)
                s.request(operation, text='')
                self.assertEqual(s.text(), 'left REPLACE right')
                self.assertTrue(s.pane['mark_active'])
                s.request(operation, text=clipboard)
                self.assertEqual(s.text(), 'left ' + clipboard + ' right')
                self.assertFalse(s.pane['mark_active'])
                s.keys('C-/')
                self.assertEqual(s.text(), 'left REPLACE right')

    def test_repeated_newline_is_one_undo_operation(self):
        s = self.session(self.directory / 'newlines.py')
        prefix = 'def f():'
        s.set(prefix, len(prefix))
        s.command('newline', count=3000)
        self.assertEqual(s.text(), prefix + '\n    ' * 3000)
        s.keys('C-/')
        self.assertEqual(s.text(), prefix)

    def test_undo_redo_and_history_branch(self):
        s = self.session()
        s.keys('a', 'b', 'C-/', 'C-?')
        self.assertEqual(s.text(), 'ab')
        s.keys('C-/', 'c')
        self.assertEqual(s.text(), 'ac')
        s.command('undo-redo', expected=False)
        s.keys('C-/', 'C-/')
        self.assertEqual(s.text(), '')
        self.assertFalse(s.pane['modified'])

    def test_transpose_and_open_line(self):
        s = self.session()
        s.set('ab', 2)
        s.keys('C-t')
        self.assertEqual(s.text(), 'ba')
        s.keys('C-a', 'C-o')
        self.assertEqual(s.text(), '\nba')
        self.assertEqual(s.pane['point'], 0)

    def test_readonly_rejects_edits(self):
        s = self.session()
        s.set('safe')
        s.keys('C-x', 'C-q')
        s.keys('x', expected=False)
        s.command('undo', expected=False)
        self.assertEqual(s.text(), 'safe')
        s.keys('C-x', 'C-q', 'x')
        self.assertEqual(s.text(), 'xsafe')

    def test_incremental_search_and_paste(self):
        s = self.session()
        s.set('zero cat dog cat')
        s.keys('C-s', 'c', 'a', 't')
        self.assertEqual(s.pane['point'], 8)
        s.keys('C-s')
        self.assertEqual(s.pane['point'], 16)
        s.keys('RET', 'M-<', 'C-s')
        s.request('insert', text='dog')
        self.assertEqual(s.pane['point'], 12)
        s.keys('RET')
        self.assertEqual(s.state['prompt'], '')

    def test_incremental_search_cancel(self):
        s = self.session()
        s.set('alpha beta')
        s.keys('C-s', 'b', 'e', 'z')
        self.assertIn('Failing', s.state['prompt'])
        s.keys('C-g')
        self.assertEqual(s.state['input'], 'be')
        s.keys('C-g')
        self.assertEqual(s.pane['point'], 0)
        self.assertEqual(s.state['prompt'], '')

    def test_backward_search_chunk_seams_and_unicode(self):
        s = self.session()
        for needle in ('ababa', '日本語', 'x\ny'):
            for gap in (32764, 32768, 32772):
                with self.subTest(needle=needle, gap=gap):
                    text = 'z' * 17 + needle + 'z' * gap + needle + 'z' * 7
                    s.set(text, len(text.encode()))
                    s.keys('C-r')
                    s.request('insert', text=needle)
                    self.assertEqual(s.pane['point'], len(text[:text.rfind(needle)].encode()))
                    s.keys('C-r')
                    self.assertEqual(s.pane['point'], 17)
                    s.keys('RET')

    def test_query_replace(self):
        s = self.session()
        s.set('cat cat cat')
        s.keys('M-%', 'c', 'a', 't', 'RET', 'd', 'o', 'g', 'RET', 'y', 'n', '!')
        self.assertEqual(s.text(), 'dog cat dog')

    def test_command_and_filename_completion(self):
        s = self.session()
        s.set('a\nb\nc')
        s.keys('M-x', *'goto-l', 'TAB', 'RET', '3', 'RET')
        self.assertEqual(s.pane['point'], 4)
        target = self.directory / 'unambiguous.txt'
        target.write_text('complete')
        s.keys('C-x', 'C-f')
        s.request('insert', text=str(self.directory / 'unambig'))
        s.keys('TAB', 'RET')
        self.assertEqual(s.text(), 'complete')

    def test_keyboard_macro(self):
        s = self.session()
        s.keys('C-x', '(', 'a', 'b', 'C-x', ')', 'C-x', 'e')
        self.assertEqual(s.text(), 'abab')
        s.command('call-last-kbd-macro', count=2)
        self.assertEqual(s.text(), 'abababab')

    def test_buffer_switch_and_kill_confirmation(self):
        s = self.session()
        s.set('keep')
        s.command('switch-to-buffer', 'other')
        s.keys('x')
        s.command('kill-buffer', 'other')
        self.assertIn('modified', s.state['prompt'])
        s.keys('n')
        self.assertEqual(s.text(), 'x')
        s.command('kill-buffer', 'other')
        s.keys('y')
        self.assertEqual(s.text(), 'keep')

    def test_window_split_switch_and_delete(self):
        s = self.session()
        s.set('one')
        s.keys('C-x', '3', 'C-x', 'o')
        s.command('switch-to-buffer', 'other')
        s.set('two')
        self.assertEqual(len(s.state['panes']), 2)
        s.keys('C-x', 'o')
        self.assertEqual(s.text(), 'one')
        s.keys('C-x', '1')
        self.assertEqual(len(s.state['panes']), 1)

    def test_exit_requires_confirmation(self):
        s = self.session()
        s.keys('x', 'C-x', 'C-c')
        self.assertFalse(s.state['quit'])
        s.keys('n')
        self.assertEqual(s.text(), 'x')

    def test_atomic_save_and_clean_undo(self):
        target = self.directory / 'document.txt'
        target.write_text('original')
        target.chmod(0o640)
        s = self.session(target)
        inode = target.stat().st_ino
        s.keys('M->', '!')
        s.keys('C-x', 'C-s')
        self.assertEqual(target.read_text(), 'original!')
        self.assertNotEqual(target.stat().st_ino, inode)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)
        self.assertFalse(s.pane['modified'])
        s.keys('x', 'C-/')
        self.assertFalse(s.pane['modified'])
        self.assertEqual(list(self.directory.glob('.cpymacs-*')), [])

    def test_conflicting_external_edit_not_overwritten(self):
        target = self.directory / 'document.txt'
        target.write_text('original')
        s = self.session(target)
        s.keys('x')
        target.write_text('changed elsewhere with different length')
        s.request('save', expected=False)
        self.assertEqual(target.read_text(), 'changed elsewhere with different length')
        s.request('save', force=True)
        self.assertEqual(target.read_text(), 'xoriginal')

    def test_refuse_unconfirmed_overwrite(self):
        target = self.directory / 'existing.txt'
        target.write_text('safe')
        s = self.session()
        s.set('new')
        s.request('save', path=str(target), expected=False)
        self.assertEqual(target.read_text(), 'safe')
        s.request('save', path=str(target), force=True)
        self.assertEqual(target.read_text(), 'new')

    def test_crlf_bom_and_unicode_roundtrip(self):
        target = self.directory / 'utf8.txt'
        data = b'\xef\xbb\xbf' + 'a\u65e5\r\nb\r\n'.encode()
        target.write_bytes(data)
        s = self.session(target)
        self.assertEqual(s.text(), 'a\u65e5\r\nb\r\n')
        s.request('save')
        self.assertEqual(target.read_bytes(), data)

    def test_line_endings_and_final_whitespace_roundtrip(self):
        for index, data in enumerate((b'', b'x', b'x\n', b'x\n\n', b'x\r\ny\nz\r',
                                      b'x\r\ny\r\n', b'x\r\ny \t', b'x\ry\r',
                                      b'a\r\r\n', b'\r\r\n', b'x\ry\r\n')):
            with self.subTest(data=data):
                target = self.directory / f'endings-{index}.txt'
                target.write_bytes(data)
                s = self.session(target)
                self.assertEqual(s.text().encode(), data)
                s.request('save')
                self.assertEqual(target.read_bytes(), data)

    def test_crlf_file_paste_never_writes_double_cr(self):
        target = self.directory / 'dos.py'
        target.write_bytes(b'base\r\n')
        s = self.session(target)
        s.request('point', byte=6)
        clipboard = 'raw\r\nbare\nlone\rtrail  \t'
        s.request('yank_external', text=clipboard)
        self.assertEqual(s.text(), 'base\r\n' + clipboard)
        s.request('save')
        self.assertEqual(target.read_bytes(), b'base\r\nraw\r\nbare\nlone\rtrail  \t')

    def test_crlf_newline_and_kill_yank_are_byte_preserving(self):
        target = self.directory / 'dos-newlines.py'
        target.write_bytes(b'def f():\r\n    body')
        s = self.session(target)
        s.keys('C-e', 'RET')
        self.assertEqual(s.text(), 'def f():\r\n    \r\n    body')
        s.keys('C-/')
        self.assertEqual(s.text(), 'def f():\r\n    body')
        s.request('point', byte=8)
        s.keys('C-k')
        self.assertEqual(s.text(), 'def f():    body')
        self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], '\r\n')
        s.keys('C-y')
        self.assertEqual(s.text(), 'def f():\r\n    body')
        s.keys('M->', 'C-o')
        self.assertEqual(s.text(), 'def f():\r\n    body\r\n')
        self.assertEqual(s.pane['point'], 18)
        s.request('save')
        self.assertEqual(target.read_bytes(), b'def f():\r\n    body\r\n')

    def test_cr_only_paste_is_multiline_and_byte_preserving(self):
        target = self.directory / 'putty.py'
        s = self.session(target)
        clipboard = 'def f():\r\treturn 1\r\rtrailer'
        s.request('insert', text=clipboard)
        self.assertEqual(s.text(), clipboard)
        self.assertEqual(s.pane['line_count'], 4)
        self.assertEqual([line['text'] for line in s.pane['lines'][:4]],
                         ['def f():', '    return 1', '', 'trailer'])
        s.request('click', line=1, column=0)
        self.assertEqual(s.pane['point'], 9)
        s.keys('C-e')
        self.assertEqual(s.pane['point'], 18)
        s.keys('C-k')
        self.assertEqual(s.request('kill_ring', no_snapshot=True)['result'], '\r')
        s.keys('C-y')
        self.assertEqual(s.text(), clipboard)
        s.keys('M->', 'C-e', 'C-k')
        self.assertEqual(s.pane['point'], len(clipboard))
        self.assertEqual(s.text(), clipboard)
        s.request('save')
        self.assertEqual(target.read_bytes(), clipboard.encode())

    def test_cr_only_file_uses_cr_for_typed_newlines(self):
        target = self.directory / 'cr.txt'
        target.write_bytes(b'one\rtwo\r')
        s = self.session(target)
        s.keys('M->', 'RET', 'C-o')
        self.assertEqual(s.text(), 'one\rtwo\r\r\r')
        self.assertEqual(s.pane['line_count'], 5)
        self.assertEqual(s.pane['point'], 9)
        s.request('save')
        self.assertEqual(target.read_bytes(), b'one\rtwo\r\r\r')

    def test_cr_crlf_has_two_line_breaks_without_losing_bytes(self):
        s = self.session()
        s.set('a\r\r\nb')
        self.assertEqual(s.pane['line_count'], 3)
        self.assertEqual([line['text'] for line in s.pane['lines'][:3]], ['a', '', 'b'])
        s.request('click', line=1, column=99)
        self.assertEqual(s.pane['point'], 2)
        s.keys('C-k')
        self.assertEqual(s.text(), 'a\rb')
        s.keys('C-y')
        self.assertEqual(s.text(), 'a\r\r\nb')

    def test_mixed_line_endings_keep_literal_paste_on_save(self):
        target = self.directory / 'mixed.txt'
        original = b'one\r\ntwo\nthree\r'
        target.write_bytes(original)
        s = self.session(target)
        s.request('point', byte=len(original))
        clipboard = b'\tA\r\n B\n  '
        s.request('insert', text=clipboard.decode())
        s.request('save')
        self.assertEqual(target.read_bytes(), original + clipboard)

    def test_invalid_utf8_binary_and_directory_rejected(self):
        s = self.session()
        for i, data in enumerate((b'\xff\xfea', b'a\x00b', b'\xc0\x80')):
            target = self.directory / str(i)
            target.write_bytes(data)
            s.request('open', path=str(target), expected=False)
        s.request('open', path=str(self.directory), expected=False)
        self.assertEqual(s.text(), '')

    def test_symlink_save_keeps_link(self):
        target = self.directory / 'real.txt'
        target.write_text('old')
        link = self.directory / 'link.txt'
        link.symlink_to(target)
        s = self.session(link)
        s.set('new')
        s.request('save')
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_text(), 'new')

    def test_mode_detection_and_profile_precedence(self):
        modes = {
            'x.py': 'python-mode', 'x.pyw': 'python-mode', 'x.pyx': 'cython-mode',
            'x.pxd': 'cython-mode', 'x.pxi': 'cython-mode', 'x.php': 'php-mode',
            'x.blade.php': 'web-mode', 'x.tpl.php': 'web-mode', 'x.phtml': 'web-mode',
            'x.html': 'web-mode', 'x.htm': 'web-mode', 'x.xhtml': 'web-mode',
            'x.shtml': 'web-mode', 'x.css': 'css-mode', 'x.scss': 'web-mode',
            'x.less': 'web-mode', 'x.js': 'js2-mode', 'x.mjs': 'js2-mode',
            'x.cjs': 'js2-mode', 'x.ts': 'typescript-mode', 'x.jsx': 'web-mode',
            'x.tsx': 'web-mode', 'x.vue': 'web-mode', 'x.svelte': 'web-mode',
            'x.twig': 'web-mode', 'x.html.j2': 'jinja2-mode', 'x.jinja': 'jinja2-mode',
            'x.jinja2': 'jinja2-mode',
        }
        s = self.session('--config', PROFILE)
        self.assertEqual(s.state['theme'], 'cyberpunk')
        for filename, mode in modes.items():
            with self.subTest(filename=filename):
                s.request('open', path=str(self.directory / filename))
                self.assertEqual(s.pane['mode'], mode)
                width = 4 if mode in ('python-mode', 'cython-mode') else 2
                self.assertEqual(s.pane['tab_width'], width)
                s.keys('TAB')
                self.assertEqual(s.text(), ' '*width)

    def test_profile_web_literal_tab_and_raw_return(self):
        s = self.session('--config', PROFILE, self.directory / 'index.tsx')
        s.set('    <div>', 9)
        s.keys('RET', 'TAB')
        self.assertEqual(s.text(), '    <div>\n  ')
        self.assertFalse(s.pane['auto_indent'])
        s.keys('C-u', 'TAB')
        self.assertEqual(s.text(), '    <div>\n    ')  # The original command ignores prefix arguments.
        s.command('switch-to-buffer', '*scratch*')
        s.keys('TAB')
        self.assertEqual(s.text(), '    ')

    def test_python_indent_and_highlight_plugin(self):
        s = self.session(self.directory / 'example.py')
        s.set('def func():', 11)
        s.keys('RET', *'return 1')
        self.assertEqual(s.text(), 'def func():\n    return 1')
        styles = {span[2] for line in s.pane['lines'] for span in line['spans']}
        self.assertIn(5, styles)
        self.assertGreater(len(styles), 2)

    def test_multiline_lexical_state_and_edit_invalidation(self):
        s = self.session(self.directory / 'example.py')
        s.set('"""hello\ninside\n"""\nreturn 1\n')
        first = s.pane['lines'][1]['spans']
        self.assertTrue(first)
        s.request('replace', start=0, end=3, text='')
        second = s.pane['lines'][1]['spans']
        self.assertNotEqual(first, second)

    def test_config_print_and_exception_isolation(self):
        config = self.config("print('config output')\nfrom cpymacs import api\ndef broken(api):\n    raise ValueError('intentional failure')\napi.add_command('broken', broken)\n")
        s = self.session('--config', config)
        r = s.command('broken', expected=False)
        self.assertIn('intentional failure', r['error'])
        s.keys('x')
        self.assertEqual(s.text(), 'x')

    def test_before_save_hook_aborts_save(self):
        config = self.config("from cpymacs import api\ndef block(api):\n    raise RuntimeError('blocked by hook')\napi.on('before_save', block)\n")
        target = self.directory / 'file.txt'
        target.write_text('disk')
        s = self.session('--config', config, target)
        s.set('edited')
        s.request('save', expected=False)
        self.assertEqual(target.read_text(), 'disk')

    def test_custom_python_command_and_utf8_api(self):
        config = self.config("from cpymacs import api\ndef custom(api):\n    api.set_text('a\\u65e5z')\n    api.goto_character(2)\n    api.insert('!' * api.argument_count)\napi.add_command('custom', custom)\napi.bind_key('C-c t', 'custom')\n")
        s = self.session('--config', config)
        s.keys('M-3', 'C-c', 't')
        self.assertEqual(s.text(), 'a\u65e5!!!z')
        s.keys('C-/')
        self.assertEqual(s.text(), '')

    def test_malformed_protocol_and_control_character_rendering(self):
        s = self.session()
        s.request('unknown', expected=False)
        s.request('key', key=1, expected=False)
        s.request('point', byte=-1, expected=False)
        s.request('insert', text='a\x00b', expected=False)
        s.request('command', name='kill-emacs\x00ignored', expected=False)
        r = s.request('snapshot', rows=10**15, cols=-1, id='correlation')
        self.assertEqual(r['id'], 'correlation')
        self.assertEqual(r['state']['rows'], 200)
        self.assertEqual(r['state']['cols'], 12)
        s.request('insert', text='a\x1b[31mb')
        rendered = ''.join(line['text'] for line in s.pane['lines'])
        self.assertNotIn('\x1b', rendered)
        self.assertIn('^[', rendered)

    def test_long_line_navigation_and_edits(self):
        s = self.session()
        text = 'a'*20000 + '\t' + '\u65e5'*50 + '\nshort'
        s.set(text, 19000)
        s.keys('C-f', 'x', 'C-f')
        self.assertEqual(s.pane['cursor_col'], s.pane['width'] - 1)
        s.request('point', byte=0)
        s.keys('x', 'C-/')
        s.command('goto-char', '19001')
        self.assertEqual(s.pane['point'], 19000)
        self.assertEqual(s.text(), text[:19001]+'x'+text[19001:])

    def fake_formatters(self, isort_body, autopep8_body):
        directory = self.directory / 'bin'
        directory.mkdir(exist_ok=True)
        for name, body in (('isort', isort_body), ('autopep8', autopep8_body)):
            if body is None:
                continue
            path = directory / name
            path.write_text('#!/usr/bin/python3\nimport sys, os, pathlib, time\np=pathlib.Path(sys.argv[-1])\n'+body+'\n')
            path.chmod(0o755)
        return dict(os.environ, PATH=str(directory))

    def test_formatter_success_exact_flags_and_single_undo(self):
        target = self.directory / 'example.py'
        target.write_text('import z\nimport a\nx=1\n')
        env = self.fake_formatters(
            "assert sys.argv[1] == '--quiet'\nassert p.parent == pathlib.Path.cwd()\nassert p.suffix == '.py'\np.write_text('import a\\nimport z\\nx=1\\n')",
            "assert sys.argv[1:3] == ['--in-place', '--ignore=E501']\np.write_text(p.read_text().replace('x=1', 'x = 1'))")
        s = self.session('--config', PROFILE, target, env=env)
        s.keys('C-c', 'C-r')
        self.assertEqual(s.text(), 'import a\nimport z\nx = 1\n')
        self.assertEqual(target.read_text(), 'import z\nimport a\nx=1\n')
        s.keys('C-/')
        self.assertEqual(s.text(), target.read_text())
        self.assertFalse(s.pane['modified'])
        self.assertEqual(list(self.directory.glob('cpymacs-python-format-*')), [])

    def test_formatter_failure_rolls_back_and_cleans_up(self):
        target = self.directory / 'example.pyx'
        target.write_text('original\n')
        env = self.fake_formatters("assert p.suffix == '.pyx'\np.write_text('stage one\\n')", "print('formatter failed')\nsys.exit(7)")
        s = self.session('--config', PROFILE, target, env=env)
        r = s.command('python-format-buffer', expected=False)
        self.assertIn('exit code 7', r['error'])
        self.assertEqual(s.text(), 'original\n')
        s.command('switch-to-buffer', '*Python formatter*')
        self.assertIn('formatter failed', s.text())
        self.assertEqual(list(self.directory.glob('cpymacs-python-format-*')), [])

    def test_missing_formatters_are_silently_skipped(self):
        env = self.fake_formatters(None, None)
        s = self.session('--config', PROFILE, self.directory / 'example.py', env=env)
        s.set('x=1')
        s.keys('C-c', 'C-r')
        self.assertEqual(s.text(), 'x=1')

    def test_formatter_timeout_preserves_buffer(self):
        env = self.fake_formatters('time.sleep(2)', None)
        config = self.config("from cpymacs_plugins import dotemacs, python_format\nfrom cpymacs import api\ndotemacs.install(api)\npython_format.TIMEOUT_SECONDS = 0.05\n")
        s = self.session('--config', config, self.directory / 'example.py', env=env)
        s.set('x=1')
        s.command('python-format-buffer', expected=False)
        self.assertEqual(s.text(), 'x=1')
        self.assertEqual(list(self.directory.glob('cpymacs-python-format-*')), [])

    def test_formatter_invalid_output_is_rejected(self):
        env = self.fake_formatters("p.write_bytes(b'\\xff')", None)
        s = self.session('--config', PROFILE, self.directory / 'example.py', env=env)
        s.set('x=1')
        s.command('python-format-buffer', expected=False)
        self.assertEqual(s.text(), 'x=1')

    def test_private_server_shared_session_and_detach(self):
        try:
            probe = socket.socket(socket.AF_UNIX)
        except OSError as error:
            if error.errno in (errno.EPERM, errno.EACCES):
                self.skipTest('This execution environment forbids AF_UNIX sockets')
            raise
        else:
            probe.close()
        path = self.directory / 'editor.sock'
        errors = tempfile.TemporaryFile()
        server = subprocess.Popen([BINARY, '--server', str(path), '--no-user-config'], stderr=errors)
        sockets = []
        try:
            deadline = time.monotonic()+5
            while not path.exists() and time.monotonic()<deadline and server.poll() is None:
                time.sleep(0.01)
            self.assertTrue(path.exists())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            def client():
                sock = socket.socket(socket.AF_UNIX)
                sock.settimeout(5)
                sock.connect(str(path))
                stream = sock.makefile('rwb')
                sockets.append((sock, stream))
                return stream
            def request(stream, op, **kw):
                stream.write(json.dumps({'op':op, **kw}).encode()+b'\n')
                stream.flush()
                return json.loads(stream.readline())
            a, b = client(), client()
            self.assertTrue(request(a, 'insert', text='shared')['ok'])
            self.assertEqual(request(b, 'get_text', no_snapshot=True)['result'], 'shared')
            self.assertTrue(request(a, 'command', name='detach-client')['state']['detach'])
            self.assertFalse(request(b, 'snapshot')['state']['detach'])
            self.assertEqual(request(b, 'get_text', no_snapshot=True)['result'], 'shared')
            request(b, 'quit', force=True)
            self.assertEqual(server.wait(timeout=5), 0)
            self.assertFalse(path.exists())
        finally:
            for sock, stream in sockets:
                stream.close()
                sock.close()
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
            errors.seek(0)
            diagnostic = errors.read().decode(errors='replace')
            errors.close()
            self.assertNotIn('AddressSanitizer', diagnostic)
            self.assertNotIn('runtime error:', diagnostic)


if __name__ == '__main__':
    unittest.main(verbosity=2)
