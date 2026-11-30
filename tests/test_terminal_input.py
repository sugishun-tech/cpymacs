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
            'from cpymacs import api\nimport json\nfrom pathlib import Path\n'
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
        self.assertIn(b"Paste cancelled", self.output)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
