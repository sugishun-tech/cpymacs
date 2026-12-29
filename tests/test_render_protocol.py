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
    def test_null_id_echo_is_distinct_from_an_absent_id(self):
        token=self.state['state_id']
        self.assertEqual(self.req('poll',since=token,id=None),{'ok':True,'unchanged':True,'id':None})
        self.assertNotIn('id',self.req('poll',since=token))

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
    def test_mouse_click_finishes_search_before_moving_point(self):
        self.set('before target after')
        self.req('point',byte=2)
        self.req('keys',keys=['C-s',*'target'])
        self.assertTrue(self.state['prompt'])
        self.req('click',pane=0,line=0,column=0)
        self.assertEqual(self.state['prompt'],'')
        self.req('key',key='C-g')
        self.assertEqual(self.pane['point'],0)
    def test_direct_buffer_switch_finishes_search(self):
        self.set('target')
        self.req('keys',keys=['C-s',*'target'])
        self.req('command',name='switch-to-buffer',argument='other')
        self.assertEqual(self.state['prompt'],'')
        self.req('key',key='x')
        self.assertEqual(self.text(),'x')
    def test_external_edit_stops_query_replace_confirmation(self):
        self.set('target target')
        self.req('keys',keys=['M-%',*'target','RET','x','RET'])
        self.assertTrue(self.state['prompt'])
        self.req('set_text',text='other')
        self.assertEqual(self.state['prompt'],'')
        self.req('key',key='y')
        self.assertEqual(self.text(),'othery')
    def test_click_during_file_prompt_does_not_redirect_input(self):
        self.set('original')
        self.req('point',byte=3)
        self.req('keys',keys=['C-x','C-f'])
        self.req('click',pane=0,line=0,column=0,ok=False)
        self.req('snapshot')
        self.assertEqual(self.pane['point'],3)
        self.assertTrue(self.state['prompt'])
        self.req('key',key='C-g')
        self.assertEqual(self.text(),'original')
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

    def test_paste_finishes_pending_key_and_numeric_prefixes(self):
        self.req('key',key='C-x')
        self.req('insert',text='pasted')
        self.assertEqual(self.state['prefix'],'')
        self.req('key',key='C-s')
        self.assertTrue(self.state['search']['active'])
        self.req('key',key='C-g')
        self.req('keys',keys=['C-u','9'])
        self.req('clipboard_paste',text=' text')
        self.req('key',key='x')
        self.assertEqual(self.text(),'pasted textx')

    def test_external_yank_clears_prefix_only_after_insertion(self):
        self.req("key",key="M-3")
        self.req("yank_external",text="日")
        self.req("key",key="x")
        self.assertEqual(self.text(),"日x")
        self.req("key",key="C-x")
        self.req("yank_external",text="本")
        self.assertEqual(self.state["prefix"],"")
        self.req("command",name="toggle-read-only")
        self.req("key",key="C-x")
        self.req("yank_external",text="rejected",ok=False)
        self.assertEqual(self.req("kill_ring")["result"],"本")
        self.assertEqual(self.state["prefix"],"C-x")

    def test_empty_external_drop_preserves_point_and_selection(self):
        self.set("abcde")
        self.select(1,3)
        token=self.state["state_id"]
        self.req("yank_external",pane=0,line=0,column=4,text="")
        self.assertEqual(self.state["state_id"],token)
        self.assertEqual(self.req("selection")["result"],"bc")

    def test_empty_rejected_and_readonly_paste_keep_pending_prefix(self):
        self.req('key',key='C-x')
        self.req('insert',text='')
        self.assertEqual(self.state['prefix'],'C-x')
        self.req('insert',text='bad\0text',ok=False)
        self.req('snapshot')
        self.assertEqual(self.state['prefix'],'C-x')
        self.assertEqual(self.text(),'')
        self.req('key',key='C-g')
        self.req('command',name='toggle-read-only')
        self.req('key',key='C-x')
        self.req('insert',text='must fail',ok=False)
        self.assertEqual(self.state['prefix'],'C-x')
        self.assertEqual(self.text(),'')

    def test_internal_clipboard_keeps_mixed_eols_and_whitespace_exactly(self):
        original='\t[section]\r\n  key = 日本  \n\r\n\tvalue\rtail\t'
        self.set(original)
        self.req('command',name='mark-whole-buffer')
        copied=self.req('clipboard_copy')['result']
        self.assertEqual(copied,original)
        cut=self.req('clipboard_cut')['result']
        self.assertEqual(cut,original)
        self.assertEqual(self.text(),'')
        self.req('clipboard_paste',text=cut)
        self.assertEqual(self.text(),original)
        self.req('command',name='undo')
        self.assertEqual(self.text(),'')
        self.req('command',name='redo')
        self.assertEqual(self.text(),original)

    def test_terminal_paste_uses_line_endings_without_rewriting_internal_copy(self):
        source='\t[Unit]\r\n  Description=日本\r\n\r\n[Service]\rExecStart=/bin/true\r'
        expected='\t[Unit]\n  Description=日本\n\n[Service]\nExecStart=/bin/true\n'
        self.req('terminal_paste',text=source)
        self.assertEqual(self.text(),expected)
        self.req('command',name='undo')
        self.assertEqual(self.text(),'')
        self.req('insert',text=source)
        self.assertEqual(self.text(),source)
        self.req('command',name='mark-whole-buffer')
        self.assertEqual(self.req('clipboard_copy')['result'],source)

    def test_stale_terminal_paste_cannot_replace_newer_work(self):
        token=self.state['state_id']
        self.req('insert',text='newer work',no_snapshot=True)
        self.req('terminal_paste',text='stale\rclip',expected_state_id=token,ok=False)
        self.assertEqual(self.text(),'newer work')

    def test_final_empty_line_and_crlf_have_no_phantom_characters(self):
        self.set('ab\r\ncd\n')
        self.assertEqual([x['text'] for x in self.pane['lines'][:3]],['ab','cd',''])
        self.req('point',byte=len('ab\r\ncd\n'))
        self.assertEqual(self.pane['cursor_col'],0);self.assertEqual(self.pane['cursor_row'],2)
        self.assertEqual(self.text(),'ab\r\ncd\n')
    def test_selected_newlines_and_empty_lines_have_visible_region(self):
        self.set('a\r\n\r\nb')
        self.req('command',name='set-mark-command')
        self.req('point',byte=5)
        self.assertEqual(self.pane['selection_origin'],'keyboard')
        self.assertTrue(self.pane['lines'][0]['eol_selected'])
        self.assertTrue(self.pane['lines'][1]['eol_selected'])
        self.assertFalse(self.pane['lines'][2]['eol_selected'])
        self.assertEqual(self.pane['lines'][1]['text'],'')

    def test_mouse_selection_highlights_real_text_without_row_padding(self):
        self.set('ab  \r\n\r\ncd')
        self.req('click',pane=0,line=0,column=0)
        self.req('click',pane=0,line=2,column=1,extend=True)
        self.assertEqual(self.pane['selection_origin'],'mouse')
        self.assertEqual(self.pane['lines'][0]['text'],'ab  ')
        self.assertEqual(self.pane['lines'][0]['spans'],[[0,4,64]])
        self.assertEqual(self.pane['lines'][1]['text'],'')
        self.assertEqual(self.pane['lines'][1]['spans'],[])
        self.assertEqual(self.pane['lines'][2]['spans'],[[0,1,64],[1,2,0]])
        self.assertFalse(any(row.get('eol_selected') for row in self.pane['lines']))
        # Newlines and real trailing spaces are data; UI row padding is not.
        self.assertEqual(self.req('clipboard_copy')['result'],'ab  \r\n\r\nc')
        self.assertTrue(self.pane['mark_active'])

    def test_mouse_drag_past_line_end_clamps_to_document_content(self):
        self.set('abc\nnext')
        self.req('click',pane=0,line=0,column=1)
        self.req('click',pane=0,line=0,column=300,extend=True)
        self.assertEqual(self.pane['point'],3)
        self.assertEqual(self.pane['lines'][0]['spans'],[[0,1,0],[1,3,64]])
        self.assertFalse(self.pane['lines'][0]['eol_selected'])
        self.assertEqual(self.req('clipboard_copy')['result'],'bc')

    def test_mouse_and_keyboard_selection_have_distinct_backgrounds(self):
        self.set('abcdef')
        self.select(0,3)
        mouse=self.pane['lines'][0]['spans'][0][2]
        token=self.state['state_id']
        self.req('command',name='mark-whole-buffer')
        keyboard=self.pane['lines'][0]['spans'][0][2]
        self.assertEqual((mouse,keyboard),(64,32))
        self.assertEqual(self.pane['selection_origin'],'keyboard')
        self.assertNotEqual(self.state['state_id'],token)
        self.assertEqual(self.state['colors'][20],0x5f5f5f)
        self.assertNotEqual(self.state['colors'][8],self.state['colors'][20])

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
    def test_leading_zero_width_run_does_not_hide_visible_text(self):
        self.set('\u0301'*500+'visible')
        self.assertEqual(self.pane['lines'][0]['text'],'visible')
    def test_long_internal_zero_width_run_keeps_following_visible_text(self):
        for marks in ('\u0301'*500, '\u200b'*500, '\u0301\u200b'*300):
            with self.subTest(mark=marks[:2]):
                document='e'+marks+'日本 tail'
                self.set(document)
                self.assertEqual(self.pane['lines'][0]['text'],document)
                self.req('point',byte=len(document.encode()))
                self.assertEqual(self.pane['cursor_col'],10)
                self.assertEqual(self.text(),document)
    def test_long_right_edge_combining_run_is_retained(self):
        marks='\u0301'*500
        self.set('a'*19+'e'+marks+'X')
        self.assertEqual(self.pane['lines'][0]['text'],'a'*19+'e'+marks)
        self.req('point',byte=len(('a'*19+'e'+marks+'X').encode()))
        self.assertEqual(self.pane['left'],2)
        self.assertEqual(self.pane['lines'][0]['text'],'a'*17+'e'+marks+'X')
    def test_long_combining_run_keeps_lexical_faces_across_refills(self):
        self.req('command',name='python-mode')
        document='"e'+'\u0301'*500+'" + len("x")'
        self.set(document)
        self.assertEqual(self.pane['lines'][0]['text'],document)
        self.assertEqual(self.pane['lines'][0]['spans'],[
            [0,1003,4],[1003,1006,0],[1006,1009,11],
            [1009,1010,0],[1010,1013,4],[1013,1014,0]])
    def test_pathological_zero_width_run_bounds_display_and_keeps_source_offsets(self):
        marks='\u0301'*10000
        document='e'+marks+'TAIL'
        self.set(document)
        displayed='e'+'\u0301'*2048+'TAIL'
        self.assertEqual(self.pane['lines'][0]['text'],displayed)
        tail=len(('e'+marks).encode())
        hit=self.req('hit_test',pane=0,line=0,column=3,no_snapshot=True)['result']
        self.assertEqual(hit['byte'],tail+2)
        self.req('point',byte=tail)
        self.req('command',name='set-mark-command')
        self.req('point',byte=len(document.encode()))
        self.assertEqual(self.pane['lines'][0]['spans'],[[0,4097,0],[4097,4101,32]])
        self.assertEqual(self.req('clipboard_copy')['result'],'TAIL')
        self.assertEqual(self.pane['cursor_col'],5)
        self.req('key',key='C-g')
        self.req('point',byte=0)
        self.req('keys',keys=['C-s',*'TAIL'])
        self.assertEqual(self.state['search']['match_start'],tail)
        self.assertEqual(self.pane['lines'][0]['spans'],[[0,4097,0],[4097,4101,21]])
        self.assertEqual(self.text(),document)
    def test_nonprintable_unicode_has_safe_one_column_placeholder(self):
        document='A\u0085\u009b\ufdd0\uffffZ'
        self.set(document)
        self.assertEqual(self.pane['lines'][0]['text'],'A????Z')
        self.req('point',byte=len(document.encode()))
        self.assertEqual(self.pane['cursor_col'],6)
        self.assertEqual(self.text(),document)
    def test_inactive_pane_follows_relocated_point_after_large_deletion(self):
        self.req('snapshot',rows=12,cols=80)
        document=''.join(f'line{i:03}\n' for i in range(100))
        self.set(document)
        self.req('point',byte=len(document))
        self.req('command',name='split-window-right')
        self.req('point',byte=0)
        self.req('replace',start=0,end=len(document)-8,text='')
        for action in (None,'undo','redo'):
            if action:self.req('command',name=action)
            with self.subTest(action=action):
                for pane in self.state['panes']:
                    self.assertGreaterEqual(pane['cursor_row'],0)
                    self.assertLess(pane['cursor_row'],pane['height']-1)
                    self.assertLess(pane['top'],pane['line_count'])
                inactive=next(p for p in self.state['panes'] if not p['active'])
                self.assertTrue(any(row['line']>=0 for row in inactive['lines']))
    def test_inactive_pane_horizontal_offset_follows_shortened_line(self):
        self.req('snapshot',rows=12,cols=80)
        self.set('x'*1000)
        self.req('point',byte=1000)
        self.req('command',name='split-window-right')
        self.req('point',byte=0)
        self.req('replace',start=0,end=995,text='')
        for pane in self.state['panes']:
            self.assertGreaterEqual(pane['cursor_col'],0)
            self.assertLess(pane['cursor_col'],pane['width'])
        inactive=next(p for p in self.state['panes'] if not p['active'])
        self.assertLessEqual(inactive['left'],5)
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
    def test_drag_rejects_reused_source_pane_at_same_revision(self):
        self.set("abcde")
        hit=self.select(0,2)
        self.req("command",name="switch-to-buffer",argument="other")
        self.set("56789")
        self.assertEqual(self.pane["revision"],hit["revision"])
        self.drag(hit,4,buffer_id=hit["buffer_id"],ok=False)
        self.assertEqual(self.text(),"56789")
        self.drag(hit,4,buffer_id="invalid",ok=False)
        self.assertEqual(self.text(),"56789")
        self.req("command",name="switch-to-buffer",argument="*scratch*")
        self.drag(hit,4,buffer_id=hit["buffer_id"])
        self.assertEqual(self.text(),"cdabe")

    def test_drag_stale_revision_and_invalid_utf8_boundary_do_not_edit(self):
        self.set('日本 tail');hit=self.select(0,2)
        self.req('insert',text='X');before=self.text()
        self.drag(hit,10,ok=False);self.assertEqual(self.text(),before)
        self.req('drag',source_pane=0,pane=0,line=0,column=0,start=2,end=3,revision=self.pane['revision'],ok=False)
        self.assertEqual(self.text(),before)
    def test_basic_cyberpunk_palette_is_exact_without_profile(self):
        c=self.state['colors']
        self.assertEqual(len(c),24)
        self.assertEqual(c[:10],[0xd3d3d3,0,0x8b8989,0x919191,0x61ce3c,0x4c83ff,0xff1493,0x96cbfe,0x7f073f,0x333333])
        self.assertEqual(c[10],0xdcdccc)
        self.assertEqual(c[20],0x5f5f5f)

    def test_legacy_theme_lengths_keep_distinct_mouse_background(self):
        with tempfile.TemporaryDirectory() as directory:
            for count in (10,20,21,24):
                with self.subTest(count=count):
                    colors=[0x112233]*count
                    if count>=21:colors[20]=0x345678
                    config=Path(directory)/f'theme-{count}.py'
                    config.write_text(f'from cpymacs import api\napi.set_theme("custom", {colors!r})\n')
                    p=subprocess.run([BINARY,'--batch','--no-user-config','--config',str(config)],input=b'{"op":"hello"}\n',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10)
                    self.assertEqual(p.returncode,0,p.stderr.decode())
                    state=json.loads(p.stdout)['state']
                    self.assertEqual(state['theme'],'custom')
                    self.assertEqual(len(state['colors']),24)
                    self.assertEqual(state['colors'][:count],colors)
                    self.assertEqual(state['colors'][20],0x345678 if count>=21 else 0x5f5f5f)
                    if count<24:
                        self.assertEqual(state['colors'][21:],[0xffd75f,0x3a3a5f,0xff5f5f])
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
