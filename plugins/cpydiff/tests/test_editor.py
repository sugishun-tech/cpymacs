import tempfile
import unittest
from pathlib import Path
from support import Batch


def contents(state, pane=0):
    return "\n".join(line["text"] for line in state["panes"][pane]["lines"])


class Editor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.a, self.b = self.dir/"日本 A", self.dir/"B"
        self.a.write_bytes("先頭\r\n左\t🙂\r\n共通\r\nend\r\n".encode())
        self.b.write_bytes("先頭\r\n右\r\n共通\r\nlast".encode())

    def editor(self, *args, **kw):
        e = Batch(self.dir, *args, **kw)
        self.addCleanup(e.close)
        return e

    def test_mx_layout_binding_and_cleanup(self):
        e = self.editor()
        names = e.send("commands")["result"]
        for cmd in ("ediff", "ediff-files", "ediff-buffers", "ediff-directories", "ediff-merge"):
            self.assertIn(cmd, names)
        e.send("open", path=str(self.a))
        e.keys("C-f","C-f","C-x","2","C-x","o")
        old = e.keys("C-f")
        state = e.mx("ediff", "", self.b.name)
        self.assertEqual(len(state["panes"]), 3)
        self.assertIn("1/2", state["message"])
        self.assertIn("左", contents(state,1))
        self.assertIn("右", contents(state,2))
        self.assertEqual(state["theme"], old["theme"])
        self.assertTrue(all(p["readonly"] for p in state["panes"][1:]))
        self.assertTrue(any(s[2] >= 24 for line in state["panes"][1]["lines"] for s in line["spans"]))
        self.assertIn("2/2", e.keys("n")["message"])
        self.assertIn("1/2", e.keys("p")["message"])
        self.assertIn("2/2", e.keys("j","2","RET")["message"])
        self.assertIn("Keys", contents(e.keys("?"),1))
        e.keys("?","!")
        st = e.keys("C-x","o","q")
        def layout(snapshot):
            return [[p[k] for k in ("name","x","y","width","height","point","active","mode")]
                    for p in snapshot["panes"]]
        self.assertEqual(layout(st), layout(old))
        e.keys(*"napqvU")
        self.assertIn("napqvU", e.text())
        e.command("list-buffers")
        self.assertNotIn("*cd-", e.text())
        self.assertNotIn(str(self.b), e.text())

    def test_native_prompts_tab_defaults_cancel_and_jump(self):
        e = self.editor()
        nested = self.dir / "subdir"
        nested.mkdir()
        a, b = nested / "left file", nested / "日本語"
        a.write_bytes(self.a.read_bytes())
        b.write_bytes(self.b.read_bytes())
        e.send("open", path=str(a))
        state = e.mx("ediff")
        self.assertIn("File A", state["prompt"])
        self.assertIn("left file", state["prompt"])
        self.assertEqual(state["input"], str(nested) + "/")
        self.assertEqual(state["panes"][0]["path"], str(a))
        state = e.keys("RET", "日", "TAB")
        self.assertIn("File B", state["prompt"])
        self.assertEqual(state["input"], str(b))
        e.keys("C-g")
        self.assertEqual(e.text().encode(), a.read_bytes())
        e.mx("ediff-files", "")
        state = e.keys("C-a", "C-k", "日", "TAB", "RET")
        self.assertIn("Ediff 1/2", state["message"])
        self.assertIn("Jump to number", e.keys("j")["prompt"])
        self.assertIn("2/2", e.keys("2", "RET")["message"])
        e.keys("q")
        state = e.mx("ediff-buffers", "")
        self.assertIn("Buffer B", state["prompt"])
        self.assertEqual(e.keys("*", "s", "TAB")["input"], "*scratch*")
        e.keys("C-g")
        self.assertEqual(e.text().encode(), a.read_bytes())

    def test_compare_unsaved_new_file_from_prompt(self):
        e = self.editor()
        new = self.dir / "draft.txt"
        e.send("open", path=str(new))
        e.send("insert", text="unsaved")
        state = e.mx("ediff-files", "", self.b.name)
        self.assertIn("Ediff 1/1", state["message"])
        e.keys("a", "q")
        self.assertEqual(e.text(), "unsaved")
        e.command("switch-to-buffer", self.b.name)
        self.assertEqual(e.text(), "unsaved")
        self.assertFalse(new.exists())
        self.assertNotEqual(self.b.read_text(), "unsaved")
        self.assertIn("No such file", e.compare("missing", self.b)["message"])

    def test_live_draft_before_its_directory_exists(self):
        e = self.editor()
        new = self.dir / "later" / "draft"
        e.send("open", path=str(new))
        e.send("insert", text="draft")
        self.assertIn("Ediff 1/1", e.compare(new, self.b)["message"])
        e.keys("q")
        self.assertEqual(e.text(), "draft")
        self.assertFalse(new.parent.exists())

    def test_relative_arguments_use_one_origin_even_when_first_file_switches(self):
        e = self.editor()
        nested = self.dir / "subdir"
        (nested / "left").mkdir(parents=True)
        (nested / "left" / "a").write_text("A")
        (nested / "b").write_text("B")
        (nested / "left" / "b").write_text("wrong")
        (self.dir / "b").write_text("wrong")
        e.send("open", path=str(nested / "origin"))
        state = e.compare("left/a", "b")
        self.assertIn("Ediff 1/1", state["message"])
        e.keys("a", "w", "b", "q")
        self.assertEqual((nested / "b").read_text(), "A")
        self.assertEqual((nested / "left" / "b").read_text(), "wrong")
        self.assertEqual((self.dir / "b").read_text(), "wrong")

    def test_live_buffer_size_takes_precedence_over_external_growth(self):
        e = self.editor()
        e.send("open", path=str(self.a))
        e.send("insert", text="unsaved")
        with self.a.open("r+b") as stream:
            stream.truncate(17 << 20)
        self.assertIn("Ediff 1/2", e.compare(self.a, self.b)["message"])
        e.keys("q")
        self.assertTrue(e.text().startswith("unsaved"))
        self.assertEqual(self.a.stat().st_size, 17 << 20)

    def test_copy_keeps_numbers_restore_by_region_and_save_sides(self):
        e = self.editor("safety")
        a = b"start\nleft\nx\nmid\na\n"
        b = b"start\nmid\nb\ntail"
        self.a.write_bytes(a)
        self.b.write_bytes(b)
        e.compare(self.a, self.b)
        state = e.keys("b")
        self.assertIn("1/2", state["message"])
        self.assertIn(">=", contents(state))
        self.assertIn("already matches", e.keys("b")["message"])
        self.assertIn("2/2", e.keys(" ")["message"])
        e.keys("a")
        self.assertIn("1/2", e.keys("DEL")["message"])
        e.keys("r", "a", "n", "r", "b", "u", "U")
        e.keys("w", "a", "w", "b")
        self.assertEqual((self.a.read_bytes(), self.b.read_bytes()), (a, b))
        e.keys("p", "b", "n", "a")
        self.assertIn("Saved A", e.keys("w", "a")["message"])
        self.assertEqual(self.a.read_bytes(), b"start\nmid\na\n")
        self.assertEqual(self.b.read_bytes(), b)
        self.assertIn("Saved B", e.keys("w", "b")["message"])
        self.assertEqual(self.b.read_bytes(), self.a.read_bytes())
        self.assertIn("0/0", e.keys("!")["message"])
        e.keys("u", "q")
        e.command("switch-to-buffer", self.b.name)
        self.assertEqual(e.text().encode(), b)

    def test_failed_directory_pair_releases_clean_file(self):
        e = self.editor()
        a, b = self.dir / "tree-A", self.dir / "tree-B"
        a.mkdir()
        b.mkdir()
        (a / "good").write_text("my text")
        (b / "good").write_bytes(b"invalid\x00")
        e.compare(a, b, name="ediff-directories")
        self.assertIn("UTF-8", e.keys("RET")["message"])
        self.assertIn("Dirs", contents(e.keys(".")))
        e.keys("q")
        e.command("list-buffers")
        self.assertNotIn(str(a / "good"), e.text())

    def test_refused_save_keeps_visible_save_target(self):
        e = self.editor()
        e.keys(*"draft")
        e.send("open", path=str(self.b))
        e.compare("*scratch*", self.b.name, name="ediff-buffers")
        e.keys("a")
        self.assertIn("Unnamed", e.keys("w", "a")["message"])
        self.assertIn("Saved B", e.keys("C-x", "C-s")["message"])
        self.assertEqual(self.b.read_bytes(), b"draft")
        e.keys("q")

    def test_display_toggles_keep_raw_lines(self):
        e = self.editor()
        state = e.compare(self.a, self.b)
        self.assertIn('"左', contents(state))
        self.assertNotIn('"左', contents(e.keys("*")))
        state = e.keys("h")
        self.assertFalse(any(span[2] >= 24 for line in state["panes"][0]["lines"]
                             for span in line["spans"]))
        e.keys("*", "h", "a", "w", "b", "q")
        self.assertEqual(self.b.read_bytes(), "先頭\r\n左\t🙂\r\n共通\r\nlast".encode())

    def test_switch_layout_swap_undo_and_restore(self):
        e = self.editor()
        state = e.compare(self.a, self.b)
        self.assertNotEqual(*[pane["x"] for pane in state["panes"]])
        state = e.keys("|")
        self.assertNotEqual(*[pane["y"] for pane in state["panes"]])
        state = e.keys("a", "~", "u", "C-l")
        self.assertIn("右", contents(state))
        self.assertIn("左", contents(state, 1))
        state = e.keys("U", "r", "a", "w", "a", "|")
        self.assertNotEqual(*[pane["x"] for pane in state["panes"]])
        self.assertEqual(len(e.keys("q")["panes"]), 1)
        self.assertIn("右", self.b.read_text())

    def test_exact_merge_both_ways_and_native_undo(self):
        e = self.editor()
        a, b = self.a.read_bytes(), self.b.read_bytes()
        e.mx("ediff-files", self.a.name, self.b.name)
        e.keys("a","n","b","u","u","U","U")
        self.assertEqual((self.a.read_bytes(),self.b.read_bytes()),(a,b))
        e.keys("q")
        e.command("switch-to-buffer", self.b.name)
        merged = "先頭\r\n左\t🙂\r\n共通\r\nlast"
        self.assertEqual(e.text(), merged)
        e.command("undo")
        self.assertEqual(e.text().encode(), b)
        e.command("switch-to-buffer", self.a.name)
        self.assertEqual(e.text(), merged)
        e.command("undo")
        self.assertEqual(e.text().encode(), a)

    def test_existing_undo_unsaved_and_no_alias_buffers(self):
        e = self.editor()
        e.keys(*"unsaved")
        e.command("switch-to-buffer","draft")
        e.keys(*"old")
        e.send("insert", text="文")
        state = e.mx("ediff-buffers", "*scratch*", "draft")
        self.assertIn("unsaved", contents(state).replace('"',''))
        e.keys("a")
        self.assertIn("Unnamed",e.keys("C-x","C-s")["message"])
        e.keys("q")
        self.assertEqual(e.text(), "unsaved")
        e.command("undo")
        self.assertEqual(e.text(), "old文")
        e.command("undo")
        self.assertEqual(e.text(), "old")
        self.assertIn("No such",e.compare("draft","NO-SUCH",name="ediff-buffers")["message"])
        e.command("list-buffers")
        self.assertNotIn("NO-SUCH",e.text())

    def test_save_bom_and_trailing_whitespace(self):
        e = self.editor("safety")
        body = "あ\t   \r\nい\r\n終".encode()
        self.a.write_bytes(body)
        self.b.write_bytes(b"\xef\xbb\xbf"+"x\r\nい\r\n終".encode())
        e.compare(self.a, self.b)
        e.keys("a")
        self.assertNotEqual(self.b.read_bytes(), b"\xef\xbb\xbf"+body)
        self.assertIn("Saved B", e.keys("C-x","C-s")["message"])
        self.assertEqual(self.b.read_bytes(), b"\xef\xbb\xbf"+body)
        e.keys("u","U","q")
        e.command("switch-to-buffer",self.b.name)
        self.assertEqual(e.text().encode(),body)

    def test_safety_rejection(self):
        self.a.write_text("a\u202eb\n")
        self.b.write_text("b\n")
        e = self.editor("safety")
        state = e.compare(self.a,self.b)
        self.assertEqual(state["execution_mode"], "safety")
        state = e.keys("a","C-x","C-s")
        self.assertIn("safety",state["message"].lower())
        self.assertEqual(self.b.read_bytes(), b"b\n")
        e.keys("q")
        e.command("switch-to-buffer","B")
        self.assertEqual(e.text(),"a\u202eb\n")
        e.command("undo")
        self.assertEqual(e.text(),"b\n")

    def test_external_file_and_before_save_hook(self):
        e = self.editor()
        e.compare(self.a,self.b)
        e.keys("a")
        self.b.write_bytes(b"external")
        self.assertNotIn("Saved B",e.keys("C-x","C-s")["message"])
        self.assertEqual(self.b.read_bytes(),b"external")
        e.keys("q")
        other = self.editor(extra="def fail(api): raise ValueError('veto')\napi.on('before_save',fail)")
        other.compare(self.a,self.b)
        st = other.keys("a","C-x","C-s")
        self.assertIn("veto", st["message"])
        other.keys("u","q","x")
        self.assertEqual(other.text(),"x")
        self.assertEqual(self.b.read_bytes(),b"external")

    def test_after_save_edits_are_reported_and_retained(self):
        self.a.write_bytes(b"left")
        self.b.write_bytes(b"right")
        e = self.editor("safety", extra="""
def annotate(api):
    if api.buffer['name'] == "B":
        api.insert("<after>")
api.on("after_save", annotate)
""")
        e.compare(self.a, self.b)
        state = e.keys("a", "C-x", "C-s")
        self.assertIn("remain unsaved", state["message"])
        self.assertEqual(self.b.read_bytes(), b"left")
        self.assertIn("No cpydiff undo", e.keys("u")["message"])
        e.keys("q")
        e.command("switch-to-buffer", "B")
        self.assertEqual(e.text(), "left<after>")

    def test_stale_source_guard_preserves_native_edits(self):
        extra = """
def independent(api):
    view = api.buffer['name']
    api.run_command('switch-to-buffer','B')
    api.insert('extra')
    api.run_command('switch-to-buffer',view)
api.add_command('independent', independent)
"""
        e = self.editor(extra=extra)
        e.compare(self.a,self.b)
        e.keys("a")
        e.command("independent")
        self.assertIn("Source changed",e.keys("u")["message"])
        self.assertIn("Stale",e.keys("a")["message"])
        e.keys("!")
        self.assertIn("No cpydiff",e.keys("u")["message"])
        e.keys("q")
        e.command("switch-to-buffer","B")
        self.assertIn("extra",e.text())

    def test_read_only(self):
        e = self.editor()
        e.send("open",path=str(self.b))
        e.command("toggle-read-only")
        e.compare(self.a,self.b)
        self.assertIn("read-only",e.keys("a")["message"])
        self.assertTrue(e.keys("q")["panes"][0]["readonly"])
        self.assertEqual(e.text().encode(),self.b.read_bytes())

    def test_equal_empty_insert_delete(self):
        self.b.write_bytes(b"")
        e = self.editor()
        for same in [self.a,self.b]:
            self.assertIn("identical",e.compare(same,same)["message"])
            e.keys("q")
        self.assertIn(">-",contents(e.compare(self.a,self.b)))
        self.assertIn("identical",e.keys("b")["message"])
        e.keys("u","q")
        self.assertIn(">+",contents(e.compare(self.b,self.a)))
        e.keys("b","C-x","C-s","q")
        self.assertEqual(self.b.read_bytes(),self.a.read_bytes())

    def test_whitespace_and_strict_eol(self):
        e = self.editor()
        self.a.write_bytes(b"a\t b\ncommon\r\nX\n")
        self.b.write_bytes(b"ab\ncommon\r\nX")
        e.compare(self.a,self.b)
        self.assertIn("1/1", e.keys("#", "#")["message"])
        e.keys("a","C-x","C-s","q")
        self.assertEqual(self.b.read_bytes(),b"ab\ncommon\r\nX\n")

    def test_cancel_invalid_input_and_reentry(self):
        e = self.editor()
        e.mx("ediff-files")
        self.assertIn("Quit",e.keys("C-g")["message"])
        e.mx("ediff-files", self.a.name)
        e.keys("x","C-g")
        self.assertEqual(e.text(),"")
        e.mx("ediff-buffers")
        self.assertIn("No such",e.keys(*"missing","RET")["message"])
        e.keys("C-g")
        self.assertEqual(e.text(),"")
        e.compare(self.a,self.b)
        e.keys("j","1","C-g")
        self.assertIn("Already",e.mx("ediff")["message"])
        e.mx("ediff-quit")
        self.assertEqual(e.text(),"")
        e.command("list-buffers")
        self.assertNotIn("*cd-",e.text())

    def test_directory_drilldown(self):
        for root, letter in [("one","A"),("two","B")]:
            (self.dir/root).mkdir()
            (self.dir/root/"file").write_text(letter)
        e = self.editor()
        self.assertIn("DIFF",contents(e.mx("ediff-directories","one","two")))
        state = e.keys("RET")
        self.assertEqual(len(state["panes"]),2)
        self.assertIn("file<2>",contents(state,1))
        self.assertIn("Dirs",contents(e.keys("d")))
        state = e.keys("RET","a","C-x","C-s","d","r")
        self.assertIn("No differences",contents(state))
        e.keys("q")
        self.assertEqual((self.dir/"two/file").read_text(),"A")

    def test_three_way(self):
        e = self.editor()
        base = self.dir/"base"
        base.write_bytes(b"x\ny\nz\n")
        self.a.write_bytes(b"A\ny\nLEFT\n")
        self.b.write_bytes(b"x\nB\nRIGHT\n")
        state = e.mx("ediff-merge","base",self.a.name,"B")
        self.assertIn("1 unresolved",state["message"])
        self.assertIn("Choose",e.keys("m")["message"])
        e.keys("a","u","U","b","o")
        preview = contents(e.keys("t"))
        self.assertIn("z",preview)
        e.keys("t","a")
        self.assertIn("unsaved",e.keys("m")["message"])
        self.assertEqual(self.b.read_bytes(),b"x\nB\nRIGHT\n")
        e.keys("u","U","C-x","C-s","q")
        self.assertEqual(self.b.read_bytes(),b"A\nB\nLEFT\n")
        self.assertEqual(self.a.read_bytes(),b"A\ny\nLEFT\n")
        self.assertEqual(base.read_bytes(),b"x\ny\nz\n")

    def test_auto_merge(self):
        e = self.editor()
        (self.dir/"orig").write_bytes(b"a\nb\nc\n")
        self.a.write_bytes(b"A\nb\nc\n")
        self.b.write_bytes(b"a\nb\nC\n")
        state = e.compare("orig",self.a,self.b,name="ediff-merge")
        self.assertIn("0 unresolved",state["message"])
        e.keys("m","C-x","C-s","q")
        self.assertEqual(self.b.read_bytes(),b"A\nb\nC\n")

    def test_merge_matching_live_b_returns_to_comparison_without_edit(self):
        (self.dir / "orig").write_bytes(b"base\n")
        self.a.write_bytes(b"left\n")
        self.b.write_bytes(b"right")
        e = self.editor("safety")
        e.send("open", path=str(self.b))
        e.send("insert", text="未保存\t")
        e.compare("orig", self.a, self.b, name="ediff-merge")
        e.keys("a", "b", "o", "u", "TAB", "t")
        self.assertIn("matches B", e.keys("m")["message"])
        self.assertEqual(self.b.read_bytes(), b"right")
        self.assertIn("No cpydiff undo", e.keys("u")["message"])
        self.assertIn("No cpydiff redo", e.keys("U")["message"])
        self.assertIn("Saved B", e.keys("C-x", "C-s")["message"])
        self.assertEqual(self.b.read_bytes(), "未保存\tright".encode())
        e.keys("q")
        e.command("undo")
        self.assertEqual(e.text(), "right")

    def test_merge_ancestor_without_final_newline_preserves_b_bom(self):
        base = self.dir / "orig"
        base.write_bytes(b"common\r\nold")
        self.a.write_bytes(b"common\r\nleft\r\n")
        self.b.write_bytes(b"\xef\xbb\xbfcommon\r\nright\n")
        e = self.editor()
        state = e.compare(base, self.a, self.b, name="ediff-merge")
        self.assertIn("1 unresolved", state["message"])
        self.assertIn("old [EOF]", contents(e.keys("o", "t")))
        self.assertIn("unsaved", e.keys("m")["message"])
        e.keys("u", "U", "C-x", "C-s", "q")
        self.assertEqual(self.b.read_bytes(), b"\xef\xbb\xbf" + base.read_bytes())

    def test_large_scroll_and_resize(self):
        e = self.editor()
        text = "".join(f"row {i}\n" for i in range(100000))
        self.a.write_bytes(text.encode())
        self.b.write_bytes(text.replace("row 125\n","changed\n").replace(
            "row 99000\n","other\n").encode())
        self.assertIn("1/2",e.compare(self.a,self.b)["message"])
        self.assertIn("unchanged",contents(e.keys("n")))
        state = e.keys("f","V")
        self.assertIn("98990",contents(state))
        self.assertEqual(contents(state).splitlines()[1],contents(state,1).splitlines()[1])
        self.assertIn("99000",contents(e.keys("v")))
        e.send("snapshot", rows=3,cols=18)
        self.assertEqual(len(e.send("snapshot",rows=35,cols=120)["state"]["panes"]),2)
        e.keys("a","p","a","C-x","C-s","q")
        self.assertEqual(self.b.read_bytes(),self.a.read_bytes())

    def test_too_large_and_bad_encoding(self):
        e = self.editor()
        self.a.write_bytes(b"x\0bad")
        self.assertIn("UTF-8",e.compare(self.a,self.b)["message"])
        self.a.write_bytes(b"\n"*250001)
        self.assertIn("250000",e.compare(self.a,self.b)["message"])
        with self.a.open("wb") as f:
            f.truncate(17 << 20)
        self.assertIn("16 MiB",e.compare(self.a,self.b)["message"])
        e.keys("q")
        self.assertEqual(e.text(),"q")

    def test_repeated_access_and_name_collision(self):
        e = self.editor()
        e.command("switch-to-buffer","*cd-A1*")
        e.keys(*"private")
        for _ in range(10):
            state = e.mx("ediff-files",self.a.name,self.b.name)
            self.assertEqual(state["panes"][0]["name"],"*cd-A2*")
            e.keys("q")
            self.assertEqual(e.text(),"private")
        e.command("undo")
        self.assertEqual(e.text(),"privat")
        e.command("list-buffers")
        self.assertEqual(e.text().count("*cd-"),1)

    def test_single_pane_retry(self):
        e = self.editor()
        e.send("snapshot",rows=10,cols=18)
        state = e.send("command",name="ediff-files",rows=10,cols=18,
                       argument='["日本 A","B"]')["state"]
        self.assertEqual(len(state["panes"]),1)
        self.assertIn("Single pane",state["message"])
        e.send("snapshot",rows=24,cols=110)
        self.assertIn("左",contents(e.keys("TAB")))
        self.assertEqual(len(e.keys("s")["panes"]),2)
        self.assertEqual(len(e.keys("q")["panes"]),1)

    def test_cannot_apply_to_ancestor(self):
        e = self.editor()
        st = e.compare(self.b,self.a,self.b,name="ediff-merge")
        self.assertIn("ancestor",st["message"])
        self.assertEqual(e.text(),"")

    def test_limit_refuses_to_merge(self):
        e = self.editor()
        self.a.write_bytes(b"a\n"*3000+b"b\n"*3000)
        self.b.write_bytes(b"b\n"*3000+b"a\n"*3000)
        e.compare(self.a,self.b)
        self.assertIn("coarse",e.keys("a")["message"].lower())
        e.keys("q")
        e.command("list-buffers")
        self.assertNotIn(str(self.b), e.text())

    def test_view_changed_by_user(self):
        e = self.editor()
        view = e.compare(self.a,self.b)["panes"][0]["name"]
        e.command("toggle-read-only")
        e.send("insert",text="retain this")
        self.assertIn("View changed",e.keys("a")["message"])
        e.keys("q")
        e.command("switch-to-buffer",view)
        self.assertIn("retain this",e.text())
        e.keys("n")
        self.assertIn("n",e.text())
        self.assertEqual(e.send("snapshot")["state"]["panes"][0]["mode"],"fundamental-mode")

    def test_closed_source_and_name_reuse(self):
        e = self.editor(extra="""
def recycle(api):
    view = api.buffer["name"]
    api.run_command("kill-buffer","B")
    api.run_command("switch-to-buffer","B")
    api.insert("new buffer")
    api.run_command("switch-to-buffer",view)
api.add_command("recycle",recycle)
""")
        e.compare(self.a,self.b)
        e.command("recycle")
        self.assertIn("closed",e.keys("a")["message"])
        e.keys("q")
        e.command("switch-to-buffer","B")
        self.assertEqual(e.text(),"new buffer")

    def test_hooks_and_new_edits(self):
        e = self.editor(extra="""
def change(api):
    if api.buffer["name"] == "B":
        api.insert("<hook>")
api.on("text_changed",change)
""")
        e.compare(self.a,self.b)
        self.assertIn("hook",e.keys("a")["message"])
        self.assertIn("No cpydiff",e.keys("u")["message"])
        e.keys("q")
        e.command("switch-to-buffer","B")
        self.assertIn("<hook>",e.text())

    def test_symlink_parent_resolution(self):
        e = self.editor()
        (self.dir/"dir"/"sub").mkdir(parents=True)
        (self.dir/"dir"/"x").write_text("actual")
        (self.dir/"x").write_text("lexical")
        (self.dir/"link").symlink_to("dir/sub")
        self.assertIn("actual", contents(e.compare("link/../x",self.b)).replace('"',""))
        e.keys("q")

    def test_full_buffer_table(self):
        e = self.editor(extra="""
for i in range(255):
    api.run_command("switch-to-buffer","buf"+str(i))
api.insert("user edit")
""")
        self.assertIn("limit", e.mx("ediff-files", self.a.name, self.b.name)["message"].lower())
        self.assertEqual(e.text(),"user edit")
        e.keys("q")
        self.assertEqual(e.text(),"user editq")

    def test_single_buffer_slot_fallback(self):
        e = self.editor(extra="""
for i in range(254):
    api.run_command("switch-to-buffer","buf"+str(i))
api.insert("user edit")
""")
        state = e.mx("ediff-buffers","buf253","buf252")
        self.assertIn("Single pane",state["message"])
        self.assertEqual(e.keys("q")["panes"][0]["name"],"buf253")
        self.assertEqual(e.text(),"user edit")

    def test_custom_bindings_and_global_flags(self):
        e = self.editor(extra="""
api.set_option("line_numbers", True)
api.set_option("highlight", False)
api.add_command("custom-n",lambda ed: ed.insert("custom"))
api.bind_key("n","custom-n")
api.add_command("custom-save",lambda ed: ed.insert("save"))
api.bind_key("C-x C-s","custom-save")
""")
        e.keys("n","C-x","C-s")
        e.compare(self.a,self.b)
        self.assertIn("2/2",e.keys("n")["message"])
        self.assertIn("Saved B",e.keys("a","C-x","C-s")["message"])
        self.assertTrue(self.b.read_bytes().endswith(b"end\r\n"))
        state = e.keys("q","n","C-x","C-s")
        self.assertGreater(state["panes"][0]["gutter"],0)
        self.assertEqual(e.text(),"customsavecustomsave")
