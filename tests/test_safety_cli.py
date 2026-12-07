#!/usr/bin/env python3
"""Independent scanner tests against real files and real temporary Git indexes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / "tools" / "check_text_safety.py"


class CLITestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cpymacs-safety-cli-")
        self.directory = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, name, data):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
        return path

    def check(self, *arguments, expected=0):
        result = subprocess.run([sys.executable, str(SCANNER), "--json", *map(str, arguments)],
                                cwd=self.directory, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, expected, result.stdout.decode() + result.stderr.decode())
        report = json.loads(result.stdout)
        self.assertEqual(report["exit_code"], expected)
        self.assertEqual(report["unicode_version"], "17.0.0")
        return report


class SafetyCLITests(CLITestCase):
    def test_clean_unicode_bom_and_no_final_newline_are_preserved(self):
        original = b"\xef\xbb\xbf" + "value = '日e\u0301🙂'\t# no final newline".encode()
        path = self.write("clean.py", original)
        result = self.check(path, "--syntax")
        self.assertEqual(path.read_bytes(), original)

    def test_utf8_text_inspection_does_not_require_python_syntax(self):
        path = self.write("clean.py", b"\xef\xbb\xbf" + "日e\u0301🙂\ttext".encode())
        result = self.check(path)
        self.assertTrue(result["files"][0]["utf8_bom"])
        self.assertEqual(result["findings"], 0)

    def test_character_locations_include_raw_bom_and_multibyte_offsets(self):
        path = self.write("locations.txt", b"\xef\xbb\xbf" + "日\u200b\r\n\t\xa0\x1b\ufeff\u2028".encode())
        findings = self.check(path, expected=1)["files"][0]["findings"]
        self.assertEqual([item["codepoint"] for item in findings],
                         ["U+200B", "U+00A0", "U+001B", "U+FEFF", "U+2028"])
        self.assertEqual((findings[0]["line"], findings[0]["column"], findings[0]["byte_offset"]), (1, 2, 6))
        self.assertEqual((findings[1]["line"], findings[1]["column"], findings[1]["byte_offset"]), (2, 2, 12))

    def test_nul_and_invalid_utf8_are_findings_and_never_silently_decoded(self):
        for raw, kind in ((b"a\x00b", "nul"), (b"a\xffb", "invalid_utf8"),
                          (b"\xed\xa0\x80", "invalid_utf8"), (b"\xe3\x81", "invalid_utf8")):
            with self.subTest(raw=raw):
                path = self.write("bytes.txt", raw)
                report = self.check(path, expected=1)
                self.assertEqual(report["files"][0]["findings"][0]["kind"], kind)
                self.assertEqual(path.read_bytes(), raw)
        path = self.write("nul.txt", b"a\x00b")
        baseline = self.write("old.txt", b"a\x00b")
        self.check(path, "--baseline", baseline, expected=1)

    def test_only_the_first_bom_is_exempt(self):
        path = self.write("bom.txt", b"\xef\xbb\xbf" * 2 + b"plain")
        findings = self.check(path, expected=1)["files"][0]["findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["codepoint"], "U+FEFF")
        self.assertEqual(findings[0]["byte_offset"], 3)

    def test_baseline_tracks_risky_line_content_and_occurrence_count(self):
        baseline = self.write("old.txt", "old\nkeep\u200bline\nend\n")
        current = self.write("new.txt", "new heading\nend\nkeep\u200bline\n")
        report = self.check(current, "--baseline", baseline)
        self.assertEqual(report["files"][0]["existing_special_characters"], 1)
        current.write_text("new heading\nkeep\u200bline\nkeep\u200bline\n", encoding="utf-8")
        self.assertEqual(self.check(current, "--baseline", baseline, expected=1)["findings"], 1)
        current.write_text("modified\u200bline\n", encoding="utf-8")
        self.check(current, "--baseline", baseline, expected=1)
        current.write_text("all ordinary\n", encoding="utf-8")
        self.check(current, "--baseline", baseline)

    def test_mixed_eol_policy_compares_the_baseline_styles(self):
        baseline = self.write("old.txt", b"one\r\ntwo\n")
        current = self.write("new.txt", b"changed\r\nnext\n")
        report = self.check(current, expected=1)
        self.assertEqual(report["files"][0]["findings"][0]["kind"], "mixed_line_endings")
        self.check(current, "--baseline", baseline)
        current.write_bytes(b"changed\rnext\n")
        self.check(current, "--baseline", baseline, expected=1)
        current.write_bytes(b"changed\rnext\r")
        self.check(current, "--baseline", baseline)

    def test_syntax_check_compiles_without_running_or_writing_bytecode(self):
        marker = self.directory / "must-not-exist"
        path = self.write("valid.py", f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
        self.check(path, "--syntax")
        self.assertFalse(marker.exists())
        self.assertFalse((self.directory / "__pycache__").exists())
        path.write_text("return 1\n", encoding="utf-8")
        self.check(path)
        findings = self.check(path, "--syntax", expected=1)["files"][0]["findings"]
        self.assertEqual(findings[0]["kind"], "python_syntax")

    def test_missing_file_invalid_baseline_and_size_limit_fail_closed(self):
        self.check(self.directory / "missing", expected=2)
        path = self.write("small.txt", b"1234")
        self.check(path, "--max-bytes", 3, expected=2)
        self.check(path, "--baseline", self.write("invalid.txt", b"\xff"), expected=2)

    def test_dense_risks_fail_closed_at_the_diagnostic_limit(self):
        path = self.write("dense.txt", "\u200b" * 65537)
        report = self.check(path, expected=2)
        self.assertIn("diagnostic limit", report["files"][0]["error"])
        current = self.write("clean.txt", "plain")
        self.check(current, "--baseline", path, expected=2)

    def test_human_output_escapes_terminal_controls_in_filenames(self):
        path = self.write("name\x1b[31m\n.txt", "bad\u200b")
        result = subprocess.run([sys.executable, str(SCANNER), str(path)], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"\x1b", result.stdout)
        self.assertIn(b"\\x1b", result.stdout)


@unittest.skipUnless(shutil.which("git"), "Git is required to inspect a staged index")
class StagedSafetyTests(CLITestCase):
    def setUp(self):
        super().setUp()
        self.git("init", "-q")
        self.git("config", "user.name", "cpymacs safety test")
        self.git("config", "user.email", "safety@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *arguments):
        result = subprocess.run(["git", "-C", str(self.directory), *arguments], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        return result.stdout

    def commit(self):
        self.git("add", "--all")
        self.git("-c", "core.hooksPath=/dev/null", "commit", "-qm", "baseline")

    def staged(self, expected=0, *arguments):
        return self.check("--staged", "--repo", self.directory, *arguments, expected=expected)

    def test_unborn_repository_checks_the_index_and_not_the_worktree(self):
        path = self.write("new.py", "x = 'bad\u200b'\n")
        self.git("add", "--", "new.py")
        path.write_text("x = 'clean'\n", encoding="utf-8")
        self.staged(1)
        self.git("add", "--", "new.py")
        path.write_text("x = 'now dirty\u200b'\n", encoding="utf-8")
        self.staged(0)

    def test_existing_risky_line_moves_cleanly_but_changes_or_duplication_block(self):
        path = self.write("source.py", "# before\nvalue = 'kept\u200b'\n# after\n")
        self.commit()
        path.write_text("# extra\n# after\nvalue = 'kept\u200b'\n", encoding="utf-8")
        self.git("add", "--all")
        self.staged(0)
        path.write_text("value = 'kept\u200b'\nvalue = 'kept\u200b'\n", encoding="utf-8")
        self.git("add", "--all")
        self.assertEqual(self.staged(1)["findings"], 1)
        path.write_text("value = 'changed\u200b'\n", encoding="utf-8")
        self.git("add", "--all")
        self.staged(1)
        path.write_text("value = 'plain'\n", encoding="utf-8")
        self.git("add", "--all")
        self.staged(0)

    def test_rename_uses_old_blob_and_nul_framing_preserves_unusual_names(self):
        old = self.write("old name\nwith\ttab.py", "# kept\u200b\nvalue = 1\n")
        self.commit()
        new = self.directory / "-new name\n\x1b.py"
        old.rename(new)
        self.git("add", "--all")
        report = self.staged(0)
        self.assertEqual(report["files"][0]["path"], new.name)
        self.assertTrue(report["files"][0]["change"].startswith("R"))
        self.assertEqual(report["files"][0]["existing_special_characters"], 1)

    def test_binary_blobs_skip_but_declared_source_corruption_blocks(self):
        self.write("image.png", b"\x89PNG\x00\xff")
        self.write("source.py", b"x = 1\x00\n")
        self.write(".gitattributes", "*.py -diff -text\n*.dat binary\n")
        self.write("sample.dat", "not text\u200b")
        self.git("add", "--all")
        report = self.staged(1)
        statuses = {item["path"]: item["status"] for item in report["files"]}
        self.assertEqual(statuses["image.png"], "skipped")
        self.assertEqual(statuses["sample.dat"], "skipped")
        self.assertEqual(statuses["source.py"], "findings")

    def test_index_attributes_not_unstaged_attributes_determine_text(self):
        self.write(".gitattributes", "*.custom text\n")
        self.write("file.custom", b"not utf8\xff")
        self.git("add", "--all")
        self.write(".gitattributes", "*.custom binary\n")
        self.staged(1)

    def test_deletion_and_symlink_do_not_read_the_worktree_target(self):
        old = self.write("old.py", "# kept\u200b\n")
        self.commit()
        old.unlink()
        os.symlink("missing-outside-target", self.directory / "link.py")
        self.git("add", "--all")
        report = self.staged(0)
        self.assertEqual(len(report["files"]), 1)
        self.assertEqual(report["files"][0]["status"], "skipped")
        self.assertIn("symbolic link", report["files"][0]["reason"])

    def test_staged_python_syntax_is_opt_in_and_uses_index_bytes(self):
        self.write("broken.py", "def broken(:\n")
        self.git("add", "--all")
        self.staged(0)
        report = self.staged(1, "--syntax")
        self.assertEqual(report["files"][0]["findings"][0]["kind"], "python_syntax")

    def test_empty_index_reports_no_files(self):
        self.assertEqual(self.staged()["files"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
