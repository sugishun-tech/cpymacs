#!/usr/bin/env python3
"""Exercise the actual terminal byte stream and backend through a real PTY.

A temporary user-config command exposes state through the public Python API.
This also runs where listening AF_UNIX sockets are prohibited.

These tests cover PuTTY-compatible protocols, not a running Windows PuTTY.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import pty
import random
import re
import select
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())
ROOT = Path(__file__).resolve().parents[1]


def until(predicate, timeout=8):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.015)
    raise AssertionError("Condition did not become true before timeout")


class TerminalInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cpymacs-terminal-input-")
        self.directory = Path(self.temp.name)
        self.errors = tempfile.TemporaryFile()
        self.processes = []
        self.stop = threading.Event()
        self.output = bytearray()
        self.master = self.slave = None
        self.reader = None
        self.addCleanup(self.cleanup)
        self.control_path = self.directory / "control.json"
        self.answer_path = self.directory / "answer.json"
        self.observed_path = self.directory / "observed.json"
        self.serial = 0
        config = self.directory / "keys.py"
        config.write_text(
            'from cpymacs import api\nimport json\nimport time\nfrom pathlib import Path\n'
            f'control = Path({str(self.control_path)!r})\n'
            f'answer = Path({str(self.answer_path)!r})\n'
            f'observed = Path({str(self.observed_path)!r})\n'
            'def observe(editor):\n'
            '    observed.write_text(json.dumps({"text": editor.get_text(), "info": editor.buffer}))\n'
            'def test_request(editor):\n'
            '    req = json.loads(control.read_text())\n'
            '    op = req["op"]\n'
            '    result = None\n'
            '    if op == "set_text": editor.set_text(req["text"])\n'
            '    elif op == "point": editor.point = req["byte"]\n'
            '    elif op == "save": editor.save_file()\n'
            '    elif op == "open": editor.open_file(req["path"])\n'
            '    elif op == "command": editor.run_command(req["name"])\n'
            '    elif op == "get_text": result = editor.get_text()\n'
            '    elif op == "selection": result = editor.get_selection()\n'
            '    elif op == "info": result = editor.buffer\n'
            '    else: raise ValueError(op)\n'
            '    data = {"ok": True, "serial": req["serial"], "result": result}\n'
            '    temporary = answer.with_suffix(".tmp")\n'
            '    temporary.write_text(json.dumps(data)); temporary.replace(answer)\n'
            'api.add_command("test-request", test_request)\n'
            'api.bind_key("<f12>", "test-request")\n'
            'api.bind_key("<f1>", "beginning-of-buffer")\n'
            'api.bind_key("<f2>", "end-of-buffer")\n'
            'api.bind_key("<f3>", "beginning-of-line")\n'
            'api.bind_key("<f4>", "end-of-line")\n'
            'api.add_command("test-delay", lambda editor: time.sleep(0.08))\n'
            'api.bind_key("<f5>", "test-delay")\n'
            'api.bind_key("C-c z", "end-of-buffer")\n'
            'api.bind_key("M-]", "beginning-of-buffer")\n'
            'api.bind_key("M-P", "beginning-of-buffer")\n'
            'api.bind_key("M-_", "beginning-of-buffer")\n'
            'api.set_option("line_numbers", False)\n'
            'api.on("text_changed", observe)\n'
            'api.on("after_open", observe)\n'
        )
        self.master, self.slave = pty.openpty()
        self.before = termios.tcgetattr(self.slave)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        self.terminal = self.launch(
            [BINARY, "--tui-mouse=editor", "--no-user-config", "--config", config,
             self.directory / "test.py"], stdin=self.slave, stdout=self.slave,
            env=dict(os.environ, TERM="putty-256color", LC_ALL="C.UTF-8"),
        )

        def drain():
            while not self.stop.is_set():
                try:
                    if select.select([self.master], [], [], 0.05)[0]:
                        chunk = os.read(self.master, 65536)
                        if not chunk:
                            return
                        self.output.extend(chunk)
                except OSError:
                    return

        self.reader = threading.Thread(target=drain, daemon=True)
        self.reader.start()
        until(lambda: b"\x1b[?1006h" in self.output and b"\x1b[24;" in self.output)

    def cleanup(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        self.stop.set()
        if self.reader:
            self.reader.join(timeout=2)
        for fd in (self.master, self.slave):
            if fd is not None:
                os.close(fd)
        self.errors.seek(0)
        errors = self.errors.read().decode(errors="replace")
        self.errors.close()
        self.temp.cleanup()
        self.assertNotIn("AddressSanitizer", errors)
        self.assertNotIn("runtime error:", errors)

    def launch(self, args, **kwargs):
        process = subprocess.Popen(list(map(str, args)), stderr=self.errors, **kwargs)
        self.processes.append(process)
        return process

    def request(self, op, **kwargs):
        self.serial += 1
        self.control_path.write_text(json.dumps({"op": op, "serial": self.serial, **kwargs}))
        self.write(b"\x1b[24~")
        answer = None
        def received():
            nonlocal answer
            try:
                answer = json.loads(self.answer_path.read_text())
            except (FileNotFoundError, json.JSONDecodeError):
                return False
            return answer["serial"] == self.serial
        until(received)
        self.assertTrue(answer["ok"], answer)
        return answer

    def observed_text(self):
        return json.loads(self.observed_path.read_text())["text"]

    def text(self):
        return self.request("get_text")["result"]

    def point(self):
        return self.request("info")["result"]["point"]

    def write(self, data):
        view = memoryview(data)
        while view:
            view = view[os.write(self.master, view):]

    def paste(self, payload):
        self.write(b"\x1b[200~" + payload + b"\x1b[201~")

    def seed(self, text, point=0):
        self.request("set_text", text=text)
        self.request("point", byte=point)
        self.request("command", name="keyboard-quit")

    def sgr(self, button, x, y, release=False):
        self.write(f"\x1b[<{button};{x + 1};{y + 1}{'m' if release else 'M'}".encode())

    def position(self, column, row=0):
        # The test profile disables line numbers; short fixtures stay at top/left 0.
        return column, row

    def context_action(self, index, x, y=0):
        self.sgr(2, x, y)
        self.sgr(2, x, y, release=True)
        self.sgr(0, x, y + index)
        self.sgr(0, x, y + index, release=True)

    def select(self, start, end):
        x, y = self.position(start)
        self.sgr(0, x, y)
        x, y = self.position(end)
        self.sgr(32, x, y)
        self.sgr(0, x, y, release=True)

    def test_terminal_paste_preserves_whitespace_and_normalizes_newlines(self):
        payload = "    if True:\r\n\t日本語  \n\n x\rZ\n\tend  ".encode()
        expected = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        self.paste(payload)
        until(lambda: self.text().encode() == expected)
        self.request("save")
        self.assertEqual((self.directory / "test.py").read_bytes(), expected)
        self.request("command", name="undo")
        self.assertEqual(self.text(), "")

    def test_putty_cr_only_paste_saves_linux_newlines_and_displays_lines(self):
        # PuTTY normalizes clipboard newlines to CR before transmitting paste.
        # Reuse the terminal interpreter already used by the palette tests.
        saved_arguments = sys.argv[:]
        try:
            sys.argv = [sys.argv[0], BINARY]
            from test_terminal_colors import TerminalModel
        finally:
            sys.argv = saved_arguments
        payload = b"one\r\ttwo\r\rthree"
        expected = payload.replace(b"\r", b"\n")
        self.paste(payload)
        until(lambda: self.text().encode() == expected)
        self.request("save")
        self.assertEqual((self.directory / "test.py").read_bytes(), expected)
        def rendered_as_lines():
            screen = TerminalModel().feed(bytes(self.output))
            return (screen.row_text(0).rstrip() == "one" and
                    screen.row_text(1).rstrip() == "    two" and
                    screen.row_text(2).strip() == "" and
                    screen.row_text(3).rstrip() == "three")
        until(rendered_as_lines)
        self.assertNotIn(b"^M", self.output)

    def test_pasted_python_and_config_keep_tabs_indent_and_blank_lines(self):
        for name, payload in (
            ("config.ini", b"\r\n[Service]\rExecStart=/bin/true\r\n\r\n  value = one  \r"),
            ("code.py", b"if True:\r\n\tprint('ok')\r\n\r\nprint('done')\r\n"),
            ("Makefile", b"all:\r\n\tprintf 'ok\\n'\r\n\r\n"),
        ):
            with self.subTest(name=name):
                target = self.directory / name
                self.request("open", path=str(target))
                self.paste(payload)
                expected = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
                until(lambda: self.text().encode() == expected)
                self.request("save")
                self.assertEqual(target.read_bytes(), expected)
                if name.endswith(".py"):
                    compile(expected, name, "exec")

    def test_terminal_paste_uses_existing_file_line_ending(self):
        for ending in (b"\r\n", b"\r"):
            with self.subTest(ending=ending):
                target = self.directory / ("windows.ini" if ending == b"\r\n" else "legacy.ini")
                original = b"[Section]" + ending
                target.write_bytes(original)
                self.request("open", path=str(target))
                self.request("point", byte=len(original))
                payload = b"\tfirst=1\n\n  second=2\rthird=3\r\n"
                expected = original + payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", ending)
                self.paste(payload)
                until(lambda: self.text().encode() == expected)
                self.request("save")
                self.assertEqual(target.read_bytes(), expected)

    def test_f8_capture_handles_unbracketed_paste_atomically(self):
        self.seed("    original", point=12)
        payload = "\r\n\t日本語\r\r  literal\t \r".encode()
        self.write(b"\x1b[19~" + payload[:10])
        until(lambda: b"Paste capture:" in self.output)
        self.assertEqual(self.observed_text(), "    original")
        self.write(payload[10:] + b"\x1b[19~")
        expected = "    original" + payload.decode().replace("\r\n", "\n").replace("\r", "\n")
        until(lambda: self.text() == expected)
        self.request("save")
        self.assertEqual((self.directory / "test.py").read_bytes(), expected.encode())
        self.request("command", name="undo")
        self.assertEqual(self.text(), "    original")

    def test_f8_capture_cancels_without_applying_partial_text(self):
        self.seed("original", point=8)
        self.write(b"\x1b[19~discard\r\tall\x07X")
        until(lambda: self.text() == "originalX")
        # The Python callback can reply before the PTY reader drains the redraw.
        until(lambda: b"Paste cancelled" in self.output)

    def test_f8_capture_raw_c1_controls_and_utf8_lookalikes(self):
        # A raw C1 CSI starts the same capture as ESC [. U+009B and the
        # 0x9b at the end of U+65DB are UTF-8 data even across packets.
        self.write(b"\x9b19~\x9b19;1:3~\x9b<0;1;1M")
        lookalikes = b""
        for char, tail in (("\u009b", b"19~"), ("\u65db", b"200~"), ("\u009b", b"103;5u")):
            encoded = char.encode()
            lookalikes += encoded + tail
            self.write(encoded[:-1])
            time.sleep(0.02)
            self.write(encoded[-1:] + tail)
        self.write(b"\x9b200~literal\x07\x1b[19~\x9b201~\x9b19;1:1~")
        self.write(b"\x07X")  # Also recovers from a stuck capture on failure.
        self.assertEqual(self.text().encode(), lookalikes + b"literal\x07\x1b[19~X")
        self.write(b"\x1b[19~discard\x9b103;5uY\x07")
        self.assertEqual(self.text().encode(), lookalikes + b"literal\x07\x1b[19~XY")

    def test_f8_malformed_x10_cannot_hide_nul_or_cancel(self):
        self.write(b"\x1b[19~before\x1b[M \x00!after\x1b[19~")
        until(lambda: b"NUL" in self.output)
        self.assertEqual(self.text(), "")
        self.write(b"\x1b[19~discard\x1b[M \x07XY\x07")
        self.assertEqual(self.text(), "XY")

    def test_only_typed_return_indents_after_a_python_suite(self):
        self.write(b"if True:\r")
        self.assertEqual(self.text(), "if True:\n    ")
        self.paste(b"if nested:\r\tline   \r\r")
        self.assertEqual(self.text(), "if True:\n    if nested:\n\tline   \n\n")

    def test_f8_capture_does_not_execute_clipboard_control_keys(self):
        payload = b"\x18\x03\x18\x13\x7f\x01\x1b[31m\r\tZ"
        self.write(b"\x1b[19~" + payload + b"\x1b[19~")
        until(lambda: self.text().encode() == payload.replace(b"\r", b"\n"))
        self.assertIsNone(self.terminal.poll())
        self.assertFalse((self.directory / "test.py").exists())

    def test_f8_capture_handles_fragmented_brackets_and_mouse_reports(self):
        self.seed("before", point=6)
        self.write(b"\x1b[19~one\r\x1b[<0;1;1M\x1b[<0;1;1m\x1b[")
        time.sleep(0.08)
        self.write(b"200~two\r\x07\x1b[19~\x1b[20")
        time.sleep(0.08)
        self.write(b"1~three\x1b[19")
        time.sleep(0.08)
        self.assertEqual(self.observed_text(), "before")
        self.write(b"~")
        expected = "beforeone\ntwo\n\x07\x1b[19~three"
        until(lambda: self.text() == expected)

    def test_empty_f8_capture_does_not_remove_selection(self):
        self.seed("unchanged")
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "nch")
        self.write(b"\x1b[19~\x1b[19~")
        self.assertEqual(self.text(), "unchanged")

    def test_bracketed_paste_survives_local_resize(self):
        self.seed("original", point=8)
        self.write(b"\x1b[200~one\n\t" + "日".encode()[:1])
        until(lambda: b"Receiving paste" in self.output)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        until(lambda: b"\x1b[30;1H" in self.output)
        self.write("日".encode()[1:] + b"   \x18\x13\x1b[201~")
        self.assertEqual(self.text(), "originalone\n\t日   \x18\x13")
        self.assertFalse((self.directory / "test.py").exists())
        self.request("command", name="undo")
        self.assertEqual(self.text(), "original")

    def test_paste_guard_cancels_after_destination_state_changes(self):
        # This exercises the frontend/backend guard even on hosts that forbid
        # AF_UNIX listening sockets. A resized state is conservatively treated
        # as changed, just like a concurrent client's edit or cursor move.
        self.seed("original", point=8)
        self.write(b"\x1b[19~uncommitted\r\ttext")
        until(lambda: b"Paste capture:" in self.output)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        until(lambda: b"\x1b[30;1H" in self.output)
        self.write(b"\x1b[19~")
        until(lambda: b"destination changed" in self.output)
        self.assertEqual(self.text(), "original")

    def test_fragmented_sequences_and_utf8_survive_slow_ssh_packets(self):
        self.seed("abc", point=2)
        self.write(b"\x1b[")
        time.sleep(0.18)  # The old decoder timed out at 60 ms.
        self.write(b"D")
        until(lambda: self.point() == 1)
        character = "日".encode()
        self.write(character[:1])
        time.sleep(0.18)  # The old decoder timed out at 100 ms.
        self.write(character[1:])
        until(lambda: self.text() == "a日bc")
        self.assertEqual(self.point(), 4)

    def test_fragmented_escape_wait_does_not_spin_cpu(self):
        stat = Path(f"/proc/{self.terminal.pid}/stat")
        if not stat.exists():
            self.skipTest("Linux process CPU accounting is unavailable")

        def cpu_seconds():
            fields = stat.read_text().rsplit(")", 1)[1].split()
            return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")

        for prefix, tail in ((b"[", b"D"), (b"O", b"D"),
                             (b"\xe6", b"\x97\xa5")):
            with self.subTest(prefix=prefix):
                self.seed("abc", point=2)
                self.write(b"\x1b")
                time.sleep(0.04)  # Start the lone-ESC ambiguity timer.
                self.write(prefix)
                time.sleep(0.3)   # The old timer now expires during a packet gap.
                before = cpu_seconds()
                time.sleep(0.3)
                consumed = cpu_seconds() - before
                self.write(tail)
                self.assertEqual(self.text(), "abc")
                # Allow ample scheduler/accounting noise; the regression used
                # an entire core throughout this otherwise idle interval.
                self.assertLess(consumed, 0.15)

    def test_search_macro_and_failed_direction_change_over_pty(self):
        # C-x ( C-s a M-d C-x ) C-x e must delete exactly one word
        # suffix per search, both while recording and on playback.
        self.seed("abc def abc ghi")
        self.write(b"\x18(\x13a\x1bd\x18)\x18e")
        self.assertEqual(self.text(), "a def a ghi")
        self.assertEqual(self.point(), 7)

        self.seed("cat cat")
        # Start on the second cat, fail, reverse, cancel the failed
        # extension and shorten to ca. Accept at the start of that cat.
        self.write(b"\x13cat\x13z\x12\x07\x7f\r")
        self.assertEqual(self.point(), 4)
        self.assertEqual(self.text(), "cat cat")

    def test_rapid_window_shortcuts_remain_ordered_across_batches_and_delays(self):
        self.seed("unchanged")
        # Each group returns to one window. This crosses the frontend's
        # 256-event boundary many times, including between C-x and its suffix.
        payload = b"\x182\x183\x18o\x180\x181" * 300
        self.write(b"\x1b[15~" + payload)  # A slow Python command creates backlog.
        self.assertEqual(self.text(), "unchanged")
        generator = random.Random(2057)
        while payload:
            count = generator.randrange(1, 73)
            self.write(payload[:count])
            payload = payload[count:]
        self.assertEqual(self.text(), "unchanged")
        # Ordinary letters after the completed shortcuts must still be typed.
        self.write(b"o01")
        self.assertEqual(self.text(), "o01unchanged")

    def test_prefix_survives_focus_mouse_motion_and_resize_reports(self):
        self.seed("unchanged")
        self.write(b"\x182")
        self.assertEqual(self.text(), "unchanged")
        start = len(self.output)
        self.write(b"\x18\x1b[I\x1b[O\x1b[<35;2;2M")
        until(lambda: b"C-x-" in self.output[start:])
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 31, 101, 0, 0))
        until(lambda: b"\x1b[31;1H" in self.output[start:])
        self.write(b"o\x180\x181")
        self.assertEqual(self.text(), "unchanged")

    def test_extended_control_prefixes_and_key_releases_do_not_insert_suffixes(self):
        prefixes = (
            b"\x1b[120;5u",                       # CSI-u C-x
            b"\x1b[27;5;120~",                   # xterm modifyOtherKeys C-x
            b"\x18\x1b[120;5:3u",               # Legacy press, CSI-u release
            b"\x1b[120;5:1u\x1b[120;5:3u",     # Explicit press and release
            b"\x1b[57442;5u\x1b[120;5u\x1b[57442;1:3u",  # Modifier reports
            b"\x1b[120;69u",                      # Caps-lock metadata
            b"\x18\x1b[57358;65u",               # Caps-lock key press
            b"\x18\x1b[57359;1u",                # Scroll-lock key press
            b"\x18\x1b[57360;129u",              # Num-lock key press
        )
        for prefix in prefixes:
            with self.subTest(prefix=prefix):
                self.seed("unchanged")
                self.write((b"\x182" + prefix + b"o" + prefix + b"0" + prefix + b"1") * 20)
                self.assertEqual(self.text(), "unchanged")
                # Distinct window points prove that each suffix executes its
                # command, rather than merely being swallowed by the decoder.
                self.request("point", byte=2)
                self.write(b"\x183")
                self.request("point", byte=7)
                self.write(prefix + b"o")
                self.assertEqual(self.point(), 2)
                self.write(prefix + b"0")
                self.assertEqual(self.point(), 7)
                self.write(b"\x183\x18o")
                self.request("point", byte=4)
                self.write(prefix + b"1" + prefix + b"o")
                self.assertEqual(self.point(), 4)
        # The fix handles arbitrary prefix maps, not only window commands.
        self.seed("unchanged")
        for byte in b"\x1b[99;5:1u\x1b[99;5:3uz":
            self.write(bytes([byte]))
        self.assertEqual(self.point(), len("unchanged"))
        self.assertEqual(self.text(), "unchanged")

    def test_extended_unicode_repeat_text_and_function_releases(self):
        self.seed("")
        self.write(b"\x1b[97;1:1u\x1b[97;1:2u\x1b[97;1:3u")
        self.write(b"\x1b[0;;65:26085:128578u")
        self.assertEqual(self.text(), "aaA日🙂")
        point = self.point()
        self.write(b"\x1b[1;1:3D\x1b[3;1:3~\x1b[13;1:3u")
        self.assertEqual(self.point(), point)
        self.assertEqual(self.text(), "aaA日🙂")
        self.write(b"\x1b[1;1:1D")
        self.assertEqual(self.point(), point - len("🙂".encode()))

    def test_extended_control_digits_do_not_insert_literal_digits(self):
        self.seed("unchanged")
        for digit in "019":
            for encoding in (
                f"\x1b[{ord(digit)};5u",
                f"\x1b[27;5;{ord(digit)}~",
            ):
                with self.subTest(encoding=encoding):
                    self.write(encoding.encode())
                    self.assertEqual(self.text(), "unchanged")
        # Unmodified digits must still be inserted normally.
        self.write(b"019")
        self.assertEqual(self.text(), "019unchanged")

    def test_typed_c1_controls_do_not_discard_neighboring_input(self):
        self.seed("")
        self.write(b"A\xc2\x85\x1b[133uB\xc2\x9b\x1b[155uC")
        self.assertEqual(self.text(), "ABC")
        self.write(b"D\x1b\xc2\x85E\x1b\xc2\x9bF")
        self.assertEqual(self.text(), "ABCDEF")
        # Literal paste is a separate channel and preserves those characters.
        self.paste("\u0085\u009b".encode())
        self.assertEqual(self.text(), "ABCDEF\u0085\u009b")

    def test_terminal_string_replies_never_become_buffer_text(self):
        replies = (
            b"\x1b]11;rgb:0000/1111/2222\x07",
            b"\x1b]52;c;YWJjZA==\x1b\\",
            b"\x1bP1$r0m\x1b\\",
            b"\x1bP>|terminal-version\x1b\\",
            b"\x1b_Gi=31;OK\x1b\\",
        )
        for reply in replies:
            with self.subTest(reply=reply):
                self.seed("unchanged")
                self.write(b"\x18" + reply + b"1")
                self.assertEqual(self.text(), "unchanged")
                # Packet boundaries, including the string terminator, do not
                # change how a terminal response is decoded.
                self.write(b"\x18" + reply[:2])
                time.sleep(0.02)
                self.write(reply[2:-1])
                time.sleep(0.02)
                self.write(reply[-1:] + b"1")
                self.assertEqual(self.text(), "unchanged")
        self.write(b"ok")
        self.assertEqual(self.text(), "okunchanged")

    def test_terminal_status_replies_preserve_key_prefix(self):
        self.seed("unchanged")
        for reply in (b"\x1b[?1;2c", b"\x1b[>0;136;0c", b"\x1b[0n",
                      b"\x1b[12;34R", b"\x1b[8;24;80t", b"\x1b[?2004;1$y",
                      b"\x1b[?15u"):
            with self.subTest(reply=reply):
                self.write(b"\x18" + reply + b"1")
                self.assertEqual(self.text(), "unchanged")

    def test_raw_c1_terminal_reports_never_leak_printable_payload(self):
        replies = (
            b"\x9b?1;2c", b"\x9b12;34R", b"\x9b?2004;1$y",
            b"\x9d11;rgb:0000/1111/2222\x07",
            b"\x9d52;c;YWJjZA==\x9c",
            b"\x901$r0m\x9c", b"\x9fGi=31;OK\x9c",
            b"\x98ignored message\x9c", b"\x9eprivate message\x1b\\",
        )
        for reply in replies:
            with self.subTest(reply=reply):
                self.seed("unchanged")
                self.write(b"\x18" + reply[:1])
                time.sleep(0.02)
                self.write(reply[1:-1])
                time.sleep(0.02)
                self.write(reply[-1:] + b"1")
                self.assertEqual(self.text(), "unchanged")
        self.write(b"ok")
        self.assertEqual(self.text(), "okunchanged")

    def test_unknown_terminal_sequences_do_not_turn_prefix_suffix_into_text(self):
        self.seed("unchanged")
        for reply in (b"\x1b[?998x", b"\x9b?998x", b"\x1b[31m",
                      b"\x1b[" + b"2" * 800 + b"u"):
            with self.subTest(reply=reply[:30]):
                self.write(b"\x18" + reply + b"1")
                self.assertEqual(self.text(), "unchanged")

    def test_c1_string_terminators_are_not_utf8_continuation_bytes(self):
        self.seed("unchanged")
        # U+009C, U+00DC, U+075C and U+275C have a 0x9c continuation byte.
        # Even a split code point inside a terminal title must not end the
        # response and leak its remaining text into the editing buffer.
        for text in ("\u009c", "Ü", "\u075c", "❜"):
            for opener, closer in ((b"\x1b]l", b"\x1b\\"), (b"\x9d2;", b"\x9c")):
                with self.subTest(text=text, opener=opener):
                    payload = text.encode()
                    self.write(b"\x18" + opener + payload[:-1])
                    time.sleep(0.02)
                    self.write(payload[-1:] + b"must not leak" + closer + b"1")
                    self.assertEqual(self.text(), "unchanged")

    def test_c1_bracketed_paste_preserves_utf8_marker_lookalikes(self):
        for opener, closer in ((b"\x1b[200~", b"\x1b[201~"),
                               (b"\x9b200~", b"\x9b201~")):
            with self.subTest(opener=opener):
                self.seed("")
                payload = "a\u009b201~b\u009c\r\n\t終わり".encode()
                split = len("a\u009b".encode()) - 1
                self.write(opener + payload[:split])
                time.sleep(0.02)
                self.write(payload[split:] + closer)
                self.assertEqual(self.text().encode(), payload.replace(b"\r\n", b"\n"))
                self.request("command", name="undo")
                self.assertEqual(self.text(), "")

    def test_terminal_reply_decoder_preserves_unrelated_meta_bindings(self):
        for key in (b"\x1b]", b"\x1bP", b"\x1b_"):
            with self.subTest(key=key):
                self.seed("abc", point=3)
                self.write(key + b"z\x07")
                self.assertEqual(self.text(), "zabc")
                self.seed("abc", point=3)
                self.write(key)
                time.sleep(0.3)
                self.write(b"z")
                self.assertEqual(self.text(), "zabc")

    def test_terminal_string_discard_is_bounded_cancelable_and_paste_is_literal(self):
        self.seed("original", point=8)
        reply = b"\x1b]52;c;" + b"YQ==" * 20000 + b"\x1b\\"
        self.write(reply + b"A")
        self.assertEqual(self.text(), "originalA")
        self.write(b"\x1bP1$rbroken response\x07B")
        self.assertEqual(self.text(), "originalAB")
        self.write(b"\x1b]52;c;broken response\x18\x13")
        self.assertEqual(self.text(), "originalAB")
        self.assertEqual((self.directory / "test.py").read_bytes(), b"originalAB")
        literal = b"\x1b]11;rgb:0000/0000/0000\x07\x1bP1$r0m\x1b\\"
        self.paste(literal)
        self.assertEqual(self.text().encode(), b"originalAB" + literal)

    def test_nonprintable_unicode_never_emits_raw_terminal_controls(self):
        self.seed("A\ufdd0\ufddb\u009b\u2028B")
        self.request("point", byte=len("A\ufdd0\ufddb\u009b\u2028".encode()))
        self.assertEqual(self.text(), "A\ufdd0\ufddb\u009b\u2028B")
        self.write(b"\x18\x06")
        self.paste("/tmp/\ufdd0\ufddb\u009b\u2028-tail.py".encode())
        until(lambda: b"-tail.py" in self.output)
        rendered = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", bytes(self.output))
        self.assertFalse([byte for byte in rendered if byte < 32 or byte == 127],
                         "Unicode display fallbacks must contain printable bytes only")
        self.write(b"\x07")
        self.assertEqual(self.text(), "A\ufdd0\ufddb\u009b\u2028B")

    def test_overlong_or_overflowing_escape_sequences_do_not_leak_digits(self):
        self.seed("")
        self.write(b"\x1b[" + b"1" * 100 + b"u")
        self.write(b"\x1b[" + b"2" * 600)
        self.write(b"2" * 600 + b"u")
        self.write(b"\x1b[4294967296;5u\x1b[4294967297~")
        self.write(b"ok")
        self.assertEqual(self.text(), "ok")
        self.seed("abc", point=2)
        self.write(b"\x1b[<0;4294967297;1M\x1b[<0;1;4294967297M")
        self.write(b"\x1b[<4294967296;1;1M")
        self.assertEqual(self.point(), 2)
        self.assertEqual(self.text(), "abc")

    def test_extended_associated_text_keeps_all_32_scalars_across_packets(self):
        self.seed("")
        self.write(b"\x1b[0;;" + b":".join([b"26085"] * 12) + b"u")
        self.assertEqual(self.text(), "日" * 12)
        # Seven-digit scalars exercise the maximum supported field widths.
        payload = b"\x1b[0;;" + b":".join([b"1114109"] * 32) + b"u"
        self.write(payload[:64])
        time.sleep(0.02)
        self.write(payload[64:150])
        time.sleep(0.02)
        self.write(payload[150:])
        self.assertEqual(self.text(), "日" * 12 + "\U0010fffd" * 32)
        # The scalar count remains bounded and rejection must be atomic.
        self.write(b"\x1b[0;;" + b":".join([b"26085"] * 33) + b"uz")
        self.assertEqual(self.text(), "日" * 12 + "\U0010fffd" * 32 + "z")

    def test_incomplete_and_overlong_csi_resynchronize_at_escape_and_controls(self):
        for length in (100, 600):
            incomplete = b"\x1b[" + b"1" * length
            for recovery, expected in (
                (b"\x1b[120;5u1", "unchanged"),  # Fresh CSI-u C-x 1
                (b"\x18" + b"1", "unchanged"),  # CAN is also a legacy C-x
                (b"\x07ok", "okunchanged"),      # C-g cancels immediately
                (b"\x1aok", "okunchanged"),      # SUB/undefined C-z then text
            ):
                with self.subTest(length=length, recovery=recovery):
                    self.seed("unchanged")
                    self.write(incomplete + recovery)
                    self.assertEqual(self.text(), expected)

    def test_unsupported_functional_modifiers_never_become_plain_delete(self):
        self.seed("abc")
        for modifier in (9, 17, 25, 13, 21, 77, 145):
            with self.subTest(modifier=modifier):
                self.write(f"\x1b[3;{modifier}~\x1b[3;{modifier}:1~".encode())
                self.assertEqual(self.text(), "abc")
                self.assertEqual(self.point(), 0)

    def test_extended_f8_capture_release_cancel_and_bracketed_subpaste(self):
        encoded_f8 = b"\x1b[19;1:1~"
        release_f8 = b"\x1b[19;1:3~"
        literal = b"\x1b[19;1:1~\x1b[103;5u\x1b[120;5:3u\x07"
        for opener in (b"\x1b[19~", encoded_f8):
            with self.subTest(opener=opener):
                self.seed("before", point=6)
                self.write(opener + release_f8 + b"a\r\tb")
                self.write(b"\x1b[57442;1:3u")
                self.write(b"\x1b[200~" + literal + b"\x1b[201~")
                for byte in encoded_f8:
                    self.write(bytes([byte]))
                self.write(release_f8)
                self.assertEqual(self.text(), "beforea\n\tb" + literal.decode())
        self.seed("unchanged")
        self.write(encoded_f8 + release_f8 + b"cancel me")
        self.write(b"\x1b[103;5:1u\x1b[103;5:3u")
        self.assertEqual(self.text(), "unchanged")

    def test_incomplete_paste_is_atomic_across_long_pauses(self):
        payload = b"    one\n\t\x18\x03two\x7f\x1b[31m\n"
        self.write(b"\x1b[200~" + payload[:12])
        time.sleep(2.2)  # The old decoder silently committed at 2 seconds.
        self.assertEqual(self.observed_text(), "")
        self.assertIsNone(self.terminal.poll())
        self.write(payload[12:] + b"\x1b[20")
        time.sleep(0.12)
        self.assertEqual(self.observed_text(), "")
        self.write(b"1~")
        until(lambda: self.text().encode() == payload)
        self.assertIsNone(self.terminal.poll())

    def test_invalid_paste_is_rejected_without_partial_edits(self):
        self.paste(b"partial\x00content")
        until(lambda: b"Paste cancelled" in self.output)
        self.assertEqual(self.text(), "")
        self.paste(b"bad\xffutf8")
        self.write(b"X")
        until(lambda: self.text() == "X")

    def test_invalid_utf8_before_c1_closer_does_not_swallow_following_keys(self):
        for broken in (b"\xe6", b"\xf0\x90", b"\xed\xa0", b"\xe0\x80"):
            with self.subTest(broken=broken):
                self.seed("original", point=8)
                # The extra 7-bit closer also releases a stuck decoder on failure.
                self.write(b"\x9b200~discard" + broken + b"\x9b201~X\x1b[201~Y")
                self.assertEqual(self.text(), "originalXY")

    def test_oversized_paste_is_discarded_until_its_end(self):
        # A control byte uses six JSON bytes: exercise the actual wire limit.
        payload = b"\x01" * ((16 * 1024 * 1024) // 6 + 1024)
        self.paste(payload)
        self.write(b"X")
        until(lambda: self.text() == "X", timeout=15)
        self.assertIn(b"Paste cancelled", self.output)

    def test_large_tab_paste_uses_actual_json_escape_size(self):
        # Tabs occupy two JSON bytes, not six. This fits well below 16 MiB but
        # the old conservative estimate wrongly discarded the whole paste.
        payload = b"\t" * (3 * 1024 * 1024)
        self.paste(payload)
        self.request("save")
        self.assertEqual((self.directory / "test.py").read_bytes(), payload)
        self.assertNotIn(b"Paste cancelled", self.output)

    def test_sgr_selection_move_copy_and_context_clipboard(self):
        self.seed("abcdef\nsecond\n")
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "bcd")
        x, y = self.position(2)
        self.sgr(0, x, y)
        x, y = self.position(0, 1)
        self.sgr(32, x, y)
        self.sgr(0, x, y, release=True)
        until(lambda: self.text() == "aef\nbcdsecond\n")
        self.request("command", name="undo")
        self.assertEqual(self.text(), "abcdef\nsecond\n")
        self.request("point", byte=0)
        time.sleep(0.3)
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "bcd")
        x, y = self.position(2)
        self.sgr(0, x, y)
        x, y = self.position(0, 1)
        self.sgr(48, x, y)
        self.sgr(16, x, y, release=True)
        until(lambda: self.text() == "abcdef\nbcdsecond\n")
        self.seed("abcdef")
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "bcd")
        self.context_action(0, 2)
        until(lambda: self.request("selection")["result"] == "bcd")
        # Copy keeps its selection. A new mouse click chooses the paste point.
        self.sgr(0, 6, 0)
        self.sgr(0, 6, 0, release=True)
        until(lambda: self.point() == 6)
        self.context_action(2, 6)
        until(lambda: self.text() == "abcdefbcd")

    def test_context_clipboard_is_independent_of_keyboard_kill_ring(self):
        self.seed("keyboard")
        self.request("command", name="mark-whole-buffer")
        self.request("command", name="copy-region-as-kill")
        self.seed("abcdef")
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "bcd")
        self.context_action(0, 2)
        until(lambda: self.request("selection")["result"] == "bcd")
        self.sgr(0, 6, 0)
        self.sgr(0, 6, 0, release=True)
        until(lambda: self.point() == 6)
        self.context_action(2, 6)
        until(lambda: self.text() == "abcdefbcd")
        self.write(b"\x19")  # C-y still uses the old keyboard kill ring.
        until(lambda: self.text() == "abcdefbcdkeyboard")
        # Updating the keyboard ring must likewise leave the mouse copy intact.
        self.seed("new-keyboard")
        self.request("command", name="mark-whole-buffer")
        self.request("command", name="copy-region-as-kill")
        self.seed("123", point=3)
        self.context_action(0, 3)  # Copy without a selection keeps the clipboard.
        self.context_action(2, 3)
        until(lambda: self.text() == "123bcd")
        self.assertNotIn(b"Yank", self.output)
        self.assertNotIn(b"kill ring", self.output)

    def test_context_menu_arrow_keys_activate_without_editing_buffer(self):
        self.seed("abcdef")
        self.select(1, 4)
        until(lambda: self.request("selection")["result"] == "bcd")
        self.sgr(2, 2, 0)
        self.write(b"\x1b[B\r")  # Down selects Cut, Enter activates it.
        until(lambda: self.text() == "aef")
        self.sgr(2, 3, 0)
        self.write(b"\x1b[B\x1b[B\r")
        until(lambda: self.text() == "aefbcd")

    def test_right_click_outside_selection_pastes_at_clicked_position(self):
        self.seed("abcdef")
        self.select(1, 3)
        until(lambda: self.request("selection")["result"] == "bc")
        self.context_action(0, 1)
        until(lambda: self.request("selection")["result"] == "bc")
        # No preceding left click: opening the menu outside the selected range
        # must move point and clear that selection before Paste executes.
        self.context_action(2, 5)
        until(lambda: self.text() == "abcdebcf")
        self.assertEqual(self.point(), 7)
        self.request("command", name="undo")
        self.assertEqual(self.text(), "abcdef")

    def test_middle_click_pastes_at_pointer_and_ignores_status_rows(self):
        self.seed("abcdef")
        self.select(1, 3)
        until(lambda: self.request("selection")["result"] == "bc")
        self.context_action(0, 1)
        # The insertion caret is at byte 3, but middle-click targets byte 5.
        self.sgr(1, 5, 0)
        self.sgr(1, 5, 0, release=True)
        until(lambda: self.text() == "abcdebcf")
        self.assertEqual(self.point(), 7)
        for row in (22, 23):
            self.sgr(1, 5, row)
            self.sgr(1, 5, row, release=True)
        self.assertEqual(self.text(), "abcdebcf")
        self.request("command", name="undo")
        self.assertEqual(self.text(), "abcdef")

    def test_selection_drag_does_not_switch_to_another_pane(self):
        self.seed("source buffer")
        self.request("command", name="split-window-right")
        self.request("command", name="other-window")
        other = self.directory / "other.py"
        other.write_text("other buffer")
        self.request("open", path=str(other))
        self.request("command", name="other-window")
        self.sgr(0, 1, 0)
        self.sgr(32, 4, 0)
        until(lambda: self.request("selection")["result"] == "our")
        self.sgr(32, 45, 0)
        self.sgr(0, 45, 0, release=True)
        self.assertEqual(self.text(), "source buffer")
        self.assertEqual(self.request("selection")["result"], "our")
        self.request("command", name="other-window")
        self.assertEqual(self.text(), "other buffer")
        self.assertEqual(self.request("selection")["result"], "")

    def test_horizontal_wheel_and_side_buttons_do_not_edit_or_move_point(self):
        self.seed("first\nsecond\nthird\nfourth\n", point=0)
        for button in (66, 67, 128, 129):
            self.sgr(button, 4, 1)
            self.sgr(button, 4, 1, release=True)
        self.assertEqual(self.point(), 0)
        self.assertEqual(self.text(), "first\nsecond\nthird\nfourth\n")

    def test_context_cut_and_paste_preserve_tabs_and_raw_newlines(self):
        payload = "A\t 日本  \r\n"
        self.seed(payload + "Z")
        self.sgr(0, 0, 0)
        self.sgr(32, 0, 1)
        self.sgr(0, 0, 1, release=True)
        until(lambda: self.request("selection")["result"] == payload)
        self.context_action(1, 2)
        until(lambda: self.text() == "Z")
        self.sgr(0, 1, 0)
        self.sgr(0, 1, 0, release=True)
        until(lambda: self.point() == 1)
        self.context_action(2, 1)
        until(lambda: self.text() == "Z" + payload)
        self.request("save")
        self.assertEqual((self.directory / "test.py").read_bytes(), ("Z" + payload).encode())
        self.request("command", name="undo")
        self.assertEqual(self.text(), "Z")

    def test_legacy_x10_mouse_and_wide_character_hit_testing(self):
        self.seed("a\t日本e\u0301\n")
        x, y = self.position(5)
        self.write(b"\x1b[M")
        time.sleep(0.15)
        self.write(bytes((32, x + 33, y + 33)))
        self.write(b"\x1b[M" + bytes((35, x + 33, y + 33)))
        until(lambda: self.point() == 2)  # The middle cell of 日 maps to its start.
        x, y = self.position(8)
        self.sgr(0, x, y)
        self.sgr(0, x, y, release=True)
        until(lambda: self.point() == len("a\t日本".encode()))

    def test_dired_and_find_file_complete_utf8_paths_over_pty(self):
        folder = self.directory / "日本 語"
        folder.mkdir()
        (folder / "あ 1.txt").write_text("first")
        (folder / "い 2.txt").write_text("second")
        # C-x d, a UTF-8 prefix, TAB and RET can arrive in one SSH packet.
        self.write(b"\x18d" + "日".encode() + b"\t\r")
        listing = self.request("info")["result"]
        self.assertEqual(listing["mode"], "dired-mode")
        self.assertEqual(listing["directory"], str(folder.resolve()))
        self.write(b"n\r")
        self.assertEqual(self.text(), "second")
        # RET on the prefilled directory reuses its listing. From there
        # C-x C-f should open a completed file in that same directory.
        self.write(b"\x18\x06\r")
        self.assertEqual(self.request("info")["result"]["id"], listing["id"])
        self.write(b"\x18\x06" + "あ".encode() + b"\t\r")
        self.assertEqual(self.text(), "first")

    def test_long_minibuffer_keeps_tail_and_cursor_visible(self):
        saved_arguments = sys.argv[:]
        try:
            sys.argv = [sys.argv[0], BINARY]
            from test_terminal_colors import TerminalModel
        finally:
            sys.argv = saved_arguments
        self.write(b"\x18\x06")  # C-x C-f opens the filename prompt.
        path = "/" + "日本語/" * 24 + "visible-tail.py"
        self.paste(path.encode())
        def tail_visible():
            screen = TerminalModel().feed(bytes(self.output))
            return screen.row_text(23).rstrip().endswith("visible-tail.py")
        until(tail_visible)
        screen = TerminalModel().feed(bytes(self.output))
        self.assertEqual((screen.row, screen.col), (23, 79))
        self.write(b"\x01")  # C-a returns to the start without losing the input.
        until(lambda: TerminalModel().feed(bytes(self.output)).row_text(23).startswith("Find file: /日本語/"))
        self.write(b"\x07")
        self.assertEqual(self.text(), "")

    def test_putty_function_key_sequences(self):
        self.seed("first\nlast", point=7)
        self.write(b"\x1b[11~")
        until(lambda: self.point() == 0)
        self.write(b"\x1b[12~")
        until(lambda: self.point() == 10)
        self.write(b"\x1b[13~")
        until(lambda: self.point() == 6)
        self.write(b"\x1b[14~")
        until(lambda: self.point() == 10)

    def test_idle_output_stays_quiet_and_resize_restores_screen(self):
        self.seed("idle")
        time.sleep(0.3)
        size = len(self.output)
        time.sleep(0.75)
        self.assertEqual(len(self.output), size)
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        # Resize must also work if the launcher does not deliver SIGWINCH.
        until(lambda: b"\x1b[30;1H" in self.output)
        self.terminal.terminate()
        self.assertEqual(self.terminal.wait(timeout=5), 0)
        self.assertEqual(termios.tcgetattr(self.slave), self.before)
        until(lambda: b"\x1b[?1002l" in self.output and b"\x1b[?1006l" in self.output)

    def test_tiny_and_large_terminal_sizes_never_paint_outside_viewport(self):
        saved_arguments = sys.argv[:]
        try:
            sys.argv = [sys.argv[0], BINARY]
            from test_terminal_colors import TerminalModel
        finally:
            sys.argv = saved_arguments
        self.seed("日本語\twide\nsecond\nthird")
        self.write(b"\x182\x183")
        self.assertEqual(self.text(), "日本語\twide\nsecond\nthird")
        for rows, columns in ((1, 1), (2, 1), (3, 2), (4, 5), (7, 11),
                              (31, 101), (200, 500), (211, 511), (24, 80)):
            with self.subTest(rows=rows, columns=columns):
                start = len(self.output)
                fcntl.ioctl(self.slave, termios.TIOCSWINSZ,
                            struct.pack("HHHH", rows, columns, 0, 0))
                # Painting is capped at 200x500 on very large terminals.
                if (rows, columns) == (211, 511):
                    self.write(b"\x06\x02")  # Same capped geometry needs no clear.
                    self.assertEqual(self.text(), "日本語\twide\nsecond\nthird")
                    continue
                until(lambda: b"\x1b[2J" in self.output[start:] and
                      self.output[start:].endswith(b"\x1b[1;1H"))
                screen = TerminalModel().feed(bytes(self.output[start:]))
                for row, column in screen.cells:
                    self.assertTrue(0 <= row < min(rows, 200), (row, column))
                    self.assertTrue(0 <= column < min(columns, 500), (row, column))
                self.assertEqual((screen.row, screen.col), (0, 0))
        self.write(b"\x18o\x180\x181")
        self.assertEqual(self.text(), "日本語\twide\nsecond\nthird")

    def test_split_separator_is_painted_excluded_from_clicks_and_removed(self):
        saved_arguments = sys.argv[:]
        try:
            sys.argv = [sys.argv[0], BINARY]
            from test_terminal_colors import TerminalModel
        finally:
            sys.argv = saved_arguments
        self.seed("a" * 100)
        self.write(b"\x183")
        self.assertEqual(self.text(), "a" * 100)

        def separator_row(expected):
            # The PTY reader may have stopped mid-CSI or mid-row. Check all
            # three cells in one immutable snapshot once the frame is complete.
            data = bytes(self.output)
            if not data.endswith(b"H"):
                return False
            screen = TerminalModel().feed(data)
            return screen is not None and "".join(
                screen.cells.get((0, col), ("",))[0] for col in (38, 39, 40)
            ) == expected

        until(lambda: separator_row("a|a"))
        self.request("point", byte=3)
        self.write(b"\x18o")
        self.request("point", byte=9)
        self.sgr(0, 39, 0)
        self.sgr(0, 39, 0, release=True)
        self.assertEqual(self.point(), 9)  # The separator is not buffer text.
        self.sgr(0, 38, 0)
        self.sgr(0, 38, 0, release=True)
        self.assertEqual(self.point(), 38)
        self.write(b"\x180")
        self.assertEqual(self.text(), "a" * 100)
        until(lambda: separator_row("aaa"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
