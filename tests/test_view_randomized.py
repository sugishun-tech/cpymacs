#!/usr/bin/env python3
"""Compare viewport bytes and faces against an independent per-glyph model.

The model builds the complete document's display cells before clipping. It does
not use cpymacs line/column helpers, lexer output, or the renderer's ASCII runs.
Fixed seeds keep failures reproducible; only the Python standard library is used.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import random
import re
import select
import subprocess
import sys
import tempfile
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())


def physical_lines(document):
    result, offset, previous = [], 0, 0
    for match in re.finditer(r"\r\n|\r|\n", document):
        text = document[previous:match.start()]
        result.append((offset, text))
        offset += len((text + match.group()).encode())
        previous = match.end()
    result.append((offset, document[previous:]))
    return result


def viewport(text, offset, left, width, faces, selected, selection_face):
    chunks, styles, column, visible_base = [], [], 0, False
    start, end = selected
    right = left + width
    for char in text:
        encoded = char.encode()
        face = faces[offset] if faces else 0
        if start <= offset < end:
            face += selection_face
        if char == '\t':
            cells, display = 4 - column % 4, None
        elif char in '\x01\x7f':
            cells, display = 2, '^A' if char == '\x01' else '^?'
        elif char in '\u0085\u009b\ufdd0\uffff':
            cells, display = 1, '?'
        elif char in '\u0301\u200b':
            cells, display = 0, char
        else:
            cells, display = (2 if char in '日本🙂' else 1), char
        if cells == 0:
            output = display if visible_base else ''
        elif column >= right:
            break
        elif char == '\t':
            output = ' ' * max(0, min(column + cells, right) - max(column, left))
            visible_base = False
        elif left <= column and column + cells <= right:
            output = display
            visible_base = True
        else:
            output = ' ' * max(0, min(column + cells, right) - max(column, left))
            visible_base = False
        raw = output.encode()
        chunks.append(raw)
        styles.extend([face] * len(raw))
        column += cells
        offset += len(encoded)
    return b''.join(chunks), styles


def annotated(parts):
    text, faces = '', []
    for value, face in parts:
        text += value
        faces.extend([face] * len(value.encode()))
    return text, faces


class ViewModelTests(unittest.TestCase):
    def setUp(self):
        self.errors = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [BINARY, '--batch', '--no-user-config'], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=self.errors,
            env=dict(os.environ, LC_ALL='C.UTF-8'))
        self.addCleanup(self.close)
        self.state = None
        self.request('hello', rows=9, cols=26)

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
            self.fail('Backend did not exit')
        finally:
            self.process.stdout.close()
        self.errors.seek(0)
        errors = self.errors.read().decode(errors='replace')
        self.errors.close()
        self.assertEqual(self.process.returncode, 0, errors)
        self.assertNotIn('runtime error:', errors)
        self.assertNotIn('AddressSanitizer', errors)

    def request(self, operation, **fields):
        self.process.stdin.write(json.dumps({'op': operation, **fields}).encode() + b'\n')
        self.process.stdin.flush()
        self.assertTrue(select.select([self.process.stdout], [], [], 10)[0], 'Backend timeout')
        response = json.loads(self.process.stdout.readline())
        self.assertTrue(response.get('ok'), response)
        if 'state' in response:
            self.state = response['state']
        return response

    def seed(self, document, mode='fundamental-mode'):
        self.request('command', name='keyboard-quit', no_snapshot=True)
        self.request('set_text', text=document, no_snapshot=True)
        self.request('point', byte=0, no_snapshot=True)
        self.request('command', name=mode, no_snapshot=True)

    def keyboard_selection(self, start, end):
        self.request('point', byte=start, no_snapshot=True)
        self.request('command', name='set-mark-command', no_snapshot=True)
        self.request('point', byte=end, no_snapshot=True)

    def verify(self, document, faces=None):
        lines = physical_lines(document)
        pane = next(p for p in self.state['panes'] if p['active'])
        selected = sorted((pane['point'], pane['mark'])) if pane['mark_active'] else (0, 0)
        mouse = pane['selection_origin'] == 'mouse'
        for row in pane['lines']:
            if row['line'] < 0:
                self.assertEqual((row['text'], row['spans']), ('', []))
                continue
            offset, text = lines[row['line']]
            expected, expected_faces = viewport(
                text, offset, pane['left'], pane['width'] - pane['gutter'],
                faces, selected, 64 if mouse else 32)
            actual = row['text'].encode()
            self.assertEqual(actual, expected, (text, pane['left'], row))
            actual_faces, previous = [], 0
            for start, end, face in row['spans']:
                self.assertEqual(start, previous, 'Spans must cover text without gaps or overlaps')
                self.assertGreater(end, start)
                self.assertLessEqual(end, len(actual))
                actual[start:end].decode()  # Span endpoints must be UTF-8 boundaries.
                actual_faces.extend([face] * (end - start))
                previous = end
            self.assertEqual(previous, len(actual))
            self.assertEqual(actual_faces, expected_faces, (text, selected, row))
            line_end = offset + len(text.encode())
            expected_eol = bool(not mouse and pane['mark_active'] and selected[0] <= line_end < selected[1])
            self.assertEqual(row['eol_selected'], expected_eol)

    def test_random_utf8_tabs_controls_selection_and_viewports(self):
        rng = random.Random(690218)
        atoms = ['a', 'b', ' ', 'x', 'y', 'z', 'e\u0301', 'é', '日', '本', '🙂', '\t', '\x01', '\x7f', '\u0085', '\u009b', '\ufdd0', '\uffff']
        for case in range(100):
            document = ''
            for _ in range(rng.randrange(1, 11)):
                document += ''.join(rng.choices(atoms, k=rng.randrange(0, 85)))
                document += rng.choice(['\n', '\r', '\r\n'])
            if rng.randrange(2):
                document += 'tail'
            self.seed(document)
            offsets, value = [0], 0
            for char in document:
                value += len(char.encode())
                offsets.append(value)
            for mouse in (False, True):
                with self.subTest(case=case, mouse=mouse):
                    self.request('command', name='keyboard-quit', no_snapshot=True)
                    if mouse:
                        self.request('click', line=rng.randrange(len(physical_lines(document))), column=rng.randrange(80), no_snapshot=True)
                        self.request('click', line=rng.randrange(len(physical_lines(document))), column=rng.randrange(80), extend=True, no_snapshot=True)
                    else:
                        self.keyboard_selection(rng.choice(offsets), rng.choice(offsets))
                    self.request('snapshot', rows=rng.randrange(4, 12), cols=rng.randrange(12, 45))
                    self.verify(document)
                    # Exercise reuse at the same revision and viewport.
                    before = self.state['panes']
                    self.request('snapshot')
                    self.assertEqual(self.state['panes'], before)
                    self.verify(document)

    def test_lexical_faces_survive_ascii_batching_and_selected_boundaries(self):
        parts = [('class', 5), (' ', 0), ('Cat', 12), (':', 0), ('\r\n', 0),
                 ('    ', 0), ('def', 5), (' ', 0), ('日本', 6), ('(self):', 0), ('\n', 0),
                 ('\t', 0), ('return', 5), (' ', 0), ('len', 11), ('(', 0),
                 ('"e\u0301 日本🙂"', 4), (') + ', 0), ('123', 7), ('  ', 0),
                 ('# selected comment and long ASCII tail ' + 'abcd ' * 12, 2), ('\r', 0)]
        document, faces = annotated(parts)
        self.seed(document, 'python-mode')
        offsets, value = [0], 0
        for char in document:
            value += len(char.encode())
            offsets.append(value)
        rng = random.Random(81107)
        for _ in range(80):
            self.keyboard_selection(rng.choice(offsets), rng.choice(offsets))
            self.request('snapshot', rows=6, cols=rng.randrange(12, 50))
            self.verify(document, faces)

    def test_long_line_keeps_visible_tokens_and_offscreen_lexical_state(self):
        # Dense tokens on both sides of a horizontally scrolled viewport.
        # Include a visible token past the ordinary per-row byte budget.
        parts = [('1, ' * 5000, None), ('return', 5), (' ', 0),
                 ('"a' + '\u0301' * 1000 + '"', 4), (' ', 0),
                 ('len', 11), ('(x), ', 0), ('1, ' * 5000, None),
                 ('"""\n', 4), ('x' * 15000 + 'visible string\n', 4)]
        text = ''.join(value for value, _ in parts)
        faces = []
        for value, face in parts:
            faces.extend([7, 0, 0] * 5000 if face is None else [face] * len(value.encode()))
        self.seed(text, 'python-mode')
        for point in (0, 15000 + 23 + 2000, 15000 + 30 + 2000, 0):
            self.request('point', byte=point, no_snapshot=True)
            self.request('snapshot', rows=6, cols=24)
            self.verify(text, faces)
        quote = text.encode().index(b'"""')
        self.request('replace', start=quote, end=quote+3, text='   ')
        self.verify(text.replace('"""', '   '), faces[:quote] + [0] * (len(faces)-quote))
        self.request('command', name='undo')
        self.verify(text, faces)

    def test_lexical_cache_collisions_edits_undo_and_mode_changes(self):
        line, style = annotated([('return', 5), (' ', 0), ('len', 11), ('(', 0),
                                ('"abc"', 4), (') ', 0), ('# comment', 2), ('\n', 0)])
        original = line * 155
        self.seed(original, 'python-mode')
        for index in (0, 140, 4, 128, 154, 2):
            self.request('point', byte=index * len(line), no_snapshot=True)
            self.request('snapshot', rows=12, cols=38)
            self.verify(original, style * 155)
        self.request('replace', start=0, end=0, text='"""\n', no_snapshot=True)
        changed = '"""\n' + original
        self.request('point', byte=len(changed), no_snapshot=True)
        self.request('snapshot')
        self.verify(changed, [4] * len(changed.encode()))
        self.request('command', name='undo', no_snapshot=True)
        self.request('snapshot')
        self.verify(original, style * 155)
        # Changing policy without a text revision must invalidate cached faces.
        self.request('command', name='fundamental-mode')
        self.verify(original)
        self.request('command', name='python-mode')
        self.verify(original, style * 155)


if __name__ == '__main__':
    unittest.main(verbosity=2)
