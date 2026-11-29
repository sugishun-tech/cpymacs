#!/usr/bin/env python3
"""Black-box rendering and transactional mouse protocol regressions."""
from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BINARY=str(Path(sys.argv.pop(1)).resolve())

class RenderProtocolTests(unittest.TestCase):
    def setUp(self):
        self.errors=tempfile.TemporaryFile()
        self.proc=subprocess.Popen([BINARY,'--batch','--no-user-config'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.errors,env=dict(os.environ,LC_ALL='C.UTF-8'))
        self.state=None
        self.req('hello',rows=8,cols=20)
    def tearDown(self):
        self.proc.stdin.close(); self.proc.wait(timeout=10); self.proc.stdout.close()
        self.errors.seek(0); errors=self.errors.read().decode();self.errors.close()
        self.assertEqual(self.proc.returncode,0,errors)
        self.assertNotIn('runtime error:',errors)
        self.assertNotIn('AddressSanitizer',errors)
    def req(self,op,ok=True,**kw):
        self.proc.stdin.write((json.dumps(dict(op=op,**kw),ensure_ascii=False)+'\n').encode());self.proc.stdin.flush()
        answer=json.loads(self.proc.stdout.readline())
        self.assertEqual(answer.get('ok'),ok,answer)
        if 'state' in answer:self.state=answer['state']
        return answer
    def text(self):return self.req('get_text',no_snapshot=True)['result']
    def set(self,text):
        self.req('set_text',text=text);self.req('point',byte=0)
    @property
    def pane(self):return next(p for p in self.state['panes'] if p['active'])
    def select(self,start,end):
        self.req('click',pane=0,line=0,column=start)
        self.req('click',pane=0,line=0,column=end,extend=True)
        return self.req('hit_test',pane=0,line=0,column=start,no_snapshot=True)['result']
    def drag(self,hit,column,**kw):
        return self.req('drag',source_pane=0,pane=0,line=0,column=column,start=hit['start'],end=hit['end'],revision=hit['revision'],**kw)
    def test_conditional_poll_tracks_edits_cursor_theme_and_resize(self):
        token=self.state['state_id']
        a=self.req('poll',since=token,id='client',rows=8,cols=20)
        self.assertTrue(a['unchanged']);self.assertNotIn('state',a);self.assertEqual(a['id'],'client')
        self.req('insert',text='hello',no_snapshot=True)
        self.assertIn('state',self.req('poll',since=token))
        token=self.state['state_id']
        self.req('point',byte=0,no_snapshot=True)
        self.assertIn('state',self.req('poll',since=token))
        token=self.state['state_id']
        self.assertIn('state',self.req('poll',since=token,cols=25))
    def test_async_paste_guard_rejects_changed_destination(self):
        self.set('left right')
        token=self.state['state_id']
        self.req('point',byte=5,no_snapshot=True)
        self.req('yank_external',text='CLIP',expected_state_id=token,ok=False)
        self.assertEqual(self.text(),'left right')
        self.req('snapshot')
        token=self.state['state_id']
        self.req('yank_external',text='\tCLIP\n',pane=0,line=0,column=0,expected_state_id=token)
        self.assertEqual(self.text(),'\tCLIP\nleft right')
        self.req('command',name='undo');self.assertEqual(self.text(),'left right')
        self.req('command',name='toggle-read-only')
        token=self.state['state_id'];point=self.pane['point']
        self.req('yank_external',text='X',pane=0,line=0,column=8,expected_state_id=token,ok=False)
        self.assertEqual(self.text(),'left right');self.assertEqual(self.pane['point'],point)

    def test_final_empty_line_and_crlf_have_no_phantom_characters(self):
        self.set('ab\r\ncd\n')
        self.assertEqual([x['text'] for x in self.pane['lines'][:3]],['ab','cd',''])
        self.req('point',byte=len('ab\r\ncd\n'))
        self.assertEqual(self.pane['cursor_col'],0);self.assertEqual(self.pane['cursor_row'],2)
        self.assertEqual(self.text(),'ab\r\ncd\n')
    def test_selected_newlines_and_empty_lines_have_visible_region(self):
        self.set('a\r\n\r\nb')
        self.req('click',pane=0,line=0,column=0)
        self.req('click',pane=0,line=2,column=0,extend=True)
        self.assertTrue(self.pane['lines'][0]['eol_selected'])
        self.assertTrue(self.pane['lines'][1]['eol_selected'])
        self.assertFalse(self.pane['lines'][2]['eol_selected'])
        self.assertEqual(self.pane['lines'][1]['text'],'')

    def test_partial_wide_character_preserves_horizontal_columns(self):
        self.set('日'+'x'*30)
        self.req('point',byte=21)
        # Column20 at a 20-cell viewport sets left=1 through the wide glyph.
        self.assertEqual(self.pane['left'],1)
        self.assertEqual(self.pane['lines'][0]['text'],' '+'x'*19)
        self.assertEqual(self.pane['cursor_col'],19)
    def test_right_edge_combining_mark_is_retained(self):
        self.set('a'*19+'e\u0301X')
        self.assertEqual(self.pane['lines'][0]['text'],'a'*19+'e\u0301')
    def test_hit_test_is_read_only_and_counts_tabs_and_utf8(self):
        self.set('\t日本語 tail')
        before=self.pane['point']
        hit=self.req('hit_test',pane=0,line=0,column=6,no_snapshot=True)['result']
        self.assertEqual(hit['byte'],len('\t日'.encode()))
        self.assertEqual(self.pane['point'],before)
        self.req('hit_test',pane=2**40,line=0,column=0,ok=False)
    def test_drag_move_copy_noop_and_undo_redo(self):
        self.set('alpha beta gamma')
        hit=self.select(0,5)
        self.assertTrue(hit['selected'])
        self.drag(hit,10)
        self.assertEqual(self.text(),' betaalpha gamma')
        self.req('command',name='undo');self.assertEqual(self.text(),'alpha beta gamma')
        self.req('command',name='redo');self.assertEqual(self.text(),' betaalpha gamma')
        hit=self.select(5,10)
        self.drag(hit,0,copy=True)
        self.assertEqual(self.text(),'alpha betaalpha gamma')
        self.req('command',name='undo');self.assertEqual(self.text(),' betaalpha gamma')
        hit=self.select(1,5)
        revision=hit['revision'];self.drag(hit,3)
        self.assertEqual(self.pane['revision'],revision)
    def test_drag_stale_revision_and_invalid_utf8_boundary_do_not_edit(self):
        self.set('日本 tail');hit=self.select(0,2)
        self.req('insert',text='X');before=self.text()
        self.drag(hit,10,ok=False);self.assertEqual(self.text(),before)
        self.req('drag',source_pane=0,pane=0,line=0,column=0,start=2,end=3,revision=self.pane['revision'],ok=False)
        self.assertEqual(self.text(),before)
    def test_basic_cyberpunk_palette_is_exact_without_profile(self):
        c=self.state['colors']
        self.assertEqual(len(c),20)
        self.assertEqual(c[:10],[0xd3d3d3,0,0x8b8989,0x919191,0x61ce3c,0x4c83ff,0xff1493,0x96cbfe,0x7f073f,0x333333])
        self.assertEqual(c[10],0xdcdccc)
    def test_syntax_cache_invalidates_cross_line_strings(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'colors.py';p.write_text('class Cat:\n    def speak(self):\n        return len("hi")\n')
            self.req('open',path=str(p),cols=60)
            spans=self.pane['lines'][0]['spans']
            self.assertIn([6,9,12],spans)
            self.assertIn([8,13,6],self.pane['lines'][1]['spans'])
            self.assertIn([15,18,11],self.pane['lines'][2]['spans'])
            self.req('point',byte=0);self.req('insert',text='"""\n')
            self.assertTrue(all(s[2]==4 for s in self.pane['lines'][1]['spans']))
            self.req('command',name='undo')
            self.assertIn([6,9,12],self.pane['lines'][0]['spans'])

if __name__=='__main__':unittest.main(verbosity=2)
