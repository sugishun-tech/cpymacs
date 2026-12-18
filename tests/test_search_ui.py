#!/usr/bin/env python3
"""Black-box search navigation, bounded viewport highlighting and prompt regressions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())
CURRENT, OTHER, ERROR = 21, 22, 23


class SearchUITests(unittest.TestCase):
    def setUp(self):
        self.errors = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            [BINARY, '--batch', '--no-user-config', '--no-python'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors,
            env=dict(os.environ, LC_ALL='C.UTF-8'))
        self.state = None
        self.req('hello', rows=10, cols=50)

    def tearDown(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)
        self.proc.stdout.close()
        self.errors.seek(0)
        errors = self.errors.read().decode()
        self.errors.close()
        self.assertEqual(self.proc.returncode, 0, errors)
        self.assertNotIn('runtime error:', errors)
        self.assertNotIn('AddressSanitizer', errors)

    def req(self, op, ok=True, **kw):
        self.proc.stdin.write((json.dumps(dict(op=op, **kw), ensure_ascii=False) + '\n').encode())
        self.proc.stdin.flush()
        answer = json.loads(self.proc.stdout.readline())
        self.assertEqual(answer.get('ok'), ok, answer)
        if 'state' in answer:
            self.state = answer['state']
        return answer

    @property
    def pane(self):
        return next(p for p in self.state['panes'] if p['active'])

    def set(self, text, point=0):
        self.req('set_text', text=text)
        self.req('point', byte=point)

    def keys(self, *keys):
        for key in keys:
            self.req('key', key=key)

    def search(self, query, backward=False):
        self.keys('C-r' if backward else 'C-s')
        self.req('insert', text=query)

    def spans(self, line=0):
        return self.pane['lines'][line]['spans']

    def test_current_and_other_occurrences_have_distinct_faces(self):
        self.set('cat dog cat')
        self.search('cat')
        self.assertEqual(self.spans(), [[0, 3, CURRENT], [3, 8, 0], [8, 11, OTHER]])
        self.assertEqual(self.state['search']['match_start'], 0)
        self.keys('C-s')
        self.assertEqual(self.spans(), [[0, 3, OTHER], [3, 8, 0], [8, 11, CURRENT]])
        self.assertEqual(self.state['search']['match_start'], 8)
        self.keys('RET')
        self.assertFalse(self.state['search']['active'])
        self.assertEqual(self.spans(), [[0, 11, 0]])
        self.assertFalse(self.pane['mark_active'])

    def test_refining_after_repeat_keeps_current_occurrence(self):
        self.set('cat cat cat')
        self.keys('C-s', 'c', 'C-s', 'a', 't')
        self.assertEqual(self.pane['point'], 7)
        self.assertEqual(self.state['search']['match_start'], 4)
        self.keys('DEL')
        self.assertEqual(self.state['input'], 'ca')
        self.assertEqual(self.pane['point'], 6)

    def test_backward_refinement_and_adjacent_matches(self):
        self.set('cat cat cat', 11)
        self.keys('C-r', 'c', 'C-r', 'a', 't')
        self.assertEqual(self.pane['point'], 4)
        self.assertEqual(self.state['search']['match_end'], 7)
        self.keys('C-r')
        self.assertEqual(self.pane['point'], 0)

    def test_shortening_query_recovers_the_earlier_short_match(self):
        self.set('abX abc')
        self.keys('C-s', 'a', 'b', 'c')
        self.assertEqual(self.pane['point'], 7)
        self.keys('DEL')
        self.assertEqual(self.pane['point'], 2)
        self.assertEqual(self.state['search']['match_start'], 0)

    def test_shortening_backward_query_recovers_the_closer_short_match(self):
        self.set('abc abX', 7)
        self.keys('C-r', 'a', 'b', 'c')
        self.assertEqual(self.pane['point'], 0)
        self.keys('DEL')
        self.assertEqual(self.pane['point'], 4)

    def test_shortening_after_repeat_respects_repeat_anchor(self):
        self.set('abc abX abc')
        self.keys('C-s', 'a', 'b', 'C-s', 'c')
        self.assertEqual(self.pane['point'], 11)
        self.keys('DEL')
        self.assertEqual(self.pane['point'], 6)

    def test_failed_extension_keeps_match_and_recovers_in_place(self):
        self.set('cat cat')
        self.search('cat')
        self.keys('C-s', 'z')
        self.assertEqual(self.pane['point'], 7)
        self.assertTrue(self.state['search']['failed'])
        self.assertEqual(self.state['prompt_face'], ERROR)
        self.assertEqual(self.state['input_face'], ERROR)
        self.assertIn([4, 7, CURRENT], self.spans())
        self.keys('C-g')
        self.assertEqual(self.state['input'], 'cat')
        self.assertEqual(self.pane['point'], 7)
        self.assertFalse(self.state['search']['failed'])
        self.assertNotEqual(self.state['prompt_face'], ERROR)
        self.keys('C-g')
        self.assertEqual(self.pane['point'], 0)
        self.assertFalse(self.state['search']['active'])

    def test_deleting_failed_input_to_empty_resets_prompt_and_point(self):
        self.set('cat')
        self.keys('C-s', 'z')
        self.assertTrue(self.state['search']['failed'])
        self.keys('DEL')
        self.assertEqual(self.state['input'], '')
        self.assertFalse(self.state['search']['failed'])
        self.assertEqual(self.state['search']['match_start'], -1)
        self.assertEqual(self.pane['point'], 0)
        self.assertEqual(self.state['prompt'], 'I-search: ')
        self.keys('c', 'a', 't', 'DEL', 'DEL', 'DEL')
        self.assertEqual(self.pane['point'], 0)
        self.assertEqual(self.spans(), [[0, 3, 0]])

    def test_direction_change_first_keeps_same_match_then_advances(self):
        self.set('cat cat cat')
        self.search('cat')
        self.keys('C-s', 'C-r')
        self.assertEqual(self.pane['point'], 4)
        self.assertEqual(self.state['search']['match_start'], 4)
        self.keys('C-r')
        self.assertEqual(self.pane['point'], 0)
        self.keys('C-s')
        self.assertEqual(self.pane['point'], 3)
        self.keys('C-s')
        self.assertEqual(self.pane['point'], 7)

    def test_failed_direction_change_preserves_anchor_after_cancel(self):
        for backward, point, start in ((False, 0, 0), (True, 7, 4)):
            with self.subTest(backward=backward):
                self.set('cat cat', point)
                self.search('cat', backward=backward)
                self.keys('z', 'C-s' if backward else 'C-r')
                self.assertTrue(self.state['search']['failed'])
                self.keys('C-g', 'DEL')
                self.assertEqual(self.state['input'], 'ca')
                self.assertFalse(self.state['search']['failed'])
                self.assertEqual(self.state['search']['match_start'], start)
                self.assertFalse(self.state['search']['wrapped'])
                self.keys('C-g')
                self.assertEqual(self.pane['point'], point)

    def test_macro_records_key_leaving_search_only_once(self):
        self.set('abc def abc ghi')
        self.keys('C-x', '(', 'C-s', 'a', 'M-d', 'C-x', ')')
        self.assertEqual(self.req('get_text', no_snapshot=True)['result'], 'a def abc ghi')
        self.keys('C-x', 'e')
        self.assertEqual(self.req('get_text', no_snapshot=True)['result'], 'a def a ghi')
        self.keys('C-/')
        self.assertEqual(self.req('get_text', no_snapshot=True)['result'], 'a def abc ghi')

    def test_minibuffer_caret_motion_does_not_restart_search(self):
        self.set('cat cat')
        self.search('cat')
        self.keys('C-s', 'C-a', 'C-f', 'C-b', 'C-e')
        self.assertEqual(self.pane['point'], 7)
        self.assertEqual(self.state['input_point'], 3)

    def test_wrap_and_repeat_last_search(self):
        self.set('cat cat')
        self.search('cat')
        self.keys('C-s', 'C-s')
        self.assertTrue(self.state['search']['wrapped'])
        self.assertEqual(self.pane['point'], 3)
        self.keys('RET', 'C-s', 'C-s')
        self.assertEqual(self.state['input'], 'cat')
        self.assertEqual(self.pane['point'], 7)

    def test_command_argument_starts_search_immediately(self):
        self.set('one two')
        self.req('command', name='isearch-forward', argument='two')
        self.assertEqual(self.pane['point'], 7)
        self.assertEqual(self.state['search']['match_start'], 4)

    def test_tab_is_searchable_as_literal_input(self):
        self.set('a\tb\ta')
        self.keys('C-s', 'TAB')
        self.assertEqual(self.state['input'], '\t')
        self.assertEqual(self.pane['point'], 2)
        self.assertIn([1, 4, CURRENT], self.spans())
        self.assertIn([5, 8, OTHER], self.spans())

    def test_unicode_and_overlapping_matches(self):
        self.set('猫 猫')
        self.search('猫')
        self.assertEqual(self.spans(), [[0, 3, CURRENT], [3, 4, 0], [4, 7, OTHER]])
        self.keys('RET')
        self.set('ababa')
        self.search('aba')
        self.assertEqual(self.spans(), [[0, 3, CURRENT], [3, 5, OTHER]])

    def test_multiline_match_colors_each_line_and_only_newline_cell(self):
        self.set('a\nb a\nb')
        self.search('a\nb')
        self.assertEqual(self.spans(0), [[0, 1, CURRENT]])
        self.assertEqual(self.pane['lines'][0]['eol_face'], CURRENT)
        self.assertEqual(self.spans(1), [[0, 1, CURRENT], [1, 2, 0], [2, 3, OTHER]])
        self.assertEqual(self.pane['lines'][1]['eol_face'], OTHER)
        self.assertEqual(self.spans(2), [[0, 1, OTHER]])
        self.assertNotIn('eol_face', self.pane['lines'][2])

    def test_lf_in_crlf_and_empty_line_match_are_visible(self):
        self.set('a\r\n\r\nb')
        self.search('\n')
        self.assertEqual(self.pane['lines'][0]['eol_face'], CURRENT)
        self.assertEqual(self.pane['lines'][1]['eol_face'], OTHER)
        self.assertEqual(self.spans(0), [[0, 1, 0]])
        self.assertEqual(self.spans(1), [])

    def test_match_begins_outside_horizontal_viewport(self):
        self.req('snapshot', cols=12)
        self.set('abcdefghijklmnopqrstuvwxyz')
        self.search('abcdefghijklmnopqrstuv')
        self.assertEqual(self.pane['left'], 11)
        self.assertEqual(self.pane['lines'][0]['text'], 'lmnopqrstuvw')
        self.assertEqual(self.spans(), [[0, 11, CURRENT], [11, 12, 0]])

    def test_newline_outside_horizontal_viewport_does_not_color_ui_padding(self):
        self.req('snapshot', cols=12)
        self.set('a\n' + 'x' * 30 + '\n')
        self.search('\n' + 'x' * 30)
        self.assertGreater(self.pane['left'], 1)
        self.assertEqual(self.pane['lines'][0]['text'], '')
        self.assertNotIn('eol_face', self.pane['lines'][0])

    def test_accepting_navigation_exits_search_and_saves_origin_mark(self):
        self.set('one\ntwo\nthree')
        self.search('two')
        self.keys('C-n')
        self.assertFalse(self.state['search']['active'])
        self.assertEqual(self.pane['mark'], 0)
        self.assertFalse(self.pane['mark_active'])

    def test_query_replace_highlight_and_no_residual_region_after_skipping(self):
        self.set('cat cat')
        self.keys('M-%')
        self.req('insert', text='cat')
        self.keys('RET')
        self.req('insert', text='dog')
        self.keys('RET')
        self.assertTrue(self.state['search']['replace'])
        self.assertEqual(self.spans(), [[0, 3, CURRENT], [3, 4, 0], [4, 7, OTHER]])
        self.assertIn('dog', self.state['prompt'])
        self.assertFalse(self.pane['mark_active'])
        self.keys('y', 'n')
        self.assertFalse(self.state['search']['active'])
        self.assertFalse(self.pane['mark_active'])
        self.assertEqual(self.req('get_text', no_snapshot=True)['result'], 'dog cat')
        self.assertIn('1 replaced', self.state['message'])

    def test_readonly_query_replace_rejected_before_prompt(self):
        self.set('cat')
        self.req('command', name='toggle-read-only')
        self.req('command', name='query-replace', ok=False)
        self.assertEqual(self.state['prompt'], '')
        self.assertIn('read-only', self.state['message'])

    def test_completion_feedback_clears_on_next_key_and_paste(self):
        self.keys('M-x', *'goto-', 'TAB')
        self.assertIn('goto-line', self.state['message'])
        self.assertIn('goto-char', self.state['message'])
        self.keys('C-b')
        self.assertEqual(self.state['message'], '')
        self.keys('C-e', 'TAB')
        self.assertIn('goto-line', self.state['message'])
        self.req('insert', text='line')
        self.assertEqual(self.state['message'], '')
        self.assertEqual(self.state['input'], 'goto-line')


if __name__ == '__main__':
    unittest.main(verbosity=2)
