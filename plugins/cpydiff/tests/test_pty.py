"""Drive the Linux terminal frontend and its embedded Python, including redraws."""
import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time
import unittest
from pathlib import Path

from support import EXE, environment


class Terminal(unittest.TestCase):
    def start(self, mode):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.a, self.b = self.home/"左.txt", self.home/"right.txt"
        self.a.write_bytes("共通\r\nA1\r\n同\r\nA2\r\n".encode())
        self.b.write_bytes("共通\r\nB1\r\n同\r\nB2\r\n".encode())
        master, slave = pty.openpty()
        self.master = master
        self.resize(24, 112)
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.p = subprocess.Popen([EXE, "--"+mode, self.a], stdin=slave, stdout=slave,
                                  stderr=slave, cwd=self.home, env=environment(self.home),
                                  start_new_session=True)
        self.addCleanup(self.stop)

    def stop(self):
        if self.p.poll() is None:
            os.killpg(self.p.pid, signal.SIGTERM)
            self.p.wait(timeout=5)

    def resize(self, rows, cols):
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH",rows,cols,0,0))

    def expect(self, text, send=b""):
        if send:
            os.write(self.master, send)
        buf = bytearray()
        until = time.monotonic()+6
        while time.monotonic() < until:
            if select.select([self.master],[],[],0.15)[0]:
                buf.extend(os.read(self.master, 65536))
                clean = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", buf).decode("utf-8","replace")
                if text in clean:
                    return clean
        self.fail(f"Terminal did not show {text!r}, tail {bytes(buf[-600:])!r}")

    def test_real_keys(self):
        self.start("safety")
        self.expect("左.txt")
        self.expect("File A",b"\x1bxediff-files\r")
        self.expect("File B",b"\r")
        text = self.expect("Ediff 1/2",b"\x1b[200~right.txt\x1b[201~\r")
        self.assertIn("共通",text)
        self.assertIn("B",text)
        self.expect("Ediff 2/2",b"n")
        self.expect("Ediff 1/2",b"p")
        self.expect("Jump to number",b"j")
        self.expect("Ediff 2/2",b"2\r")
        self.resize(30,132)
        os.kill(self.p.pid,signal.SIGWINCH)
        self.expect("SAVE right.txt")
        self.expect("Ediff 1/1",b"a")
        self.expect("Ediff 2/2",b"u" + b"n")
        self.expect("Ediff 1/1",b"U")
        self.assertEqual(self.b.read_bytes(),"共通\r\nB1\r\n同\r\nB2\r\n".encode())
        self.expect("Saved B",b"\x18\x13")
        self.assertEqual(self.b.read_bytes(),"共通\r\nB1\r\n同\r\nA2\r\n".encode())
        self.expect("identical",b"b")
        self.expect("Ediff 1/1",b"u")
        self.expect("Ediff closed",b"q")
        self.expect("npa",b"npa")
        self.expect("Undo",b"\x1f\x1f\x1f")
        os.write(self.master,b"\x18\x03")
        self.assertEqual(self.p.wait(timeout=5),0)

    def test_cancel_and_unsaved(self):
        self.start("fast")
        self.expect("左.txt")
        self.expect("File A",b"\x1bxediff\r")
        self.expect("Quit",b"\x07")
        self.expect("Ediff closed",b"\x03\x0b")
        self.expect("XYZ",b"XYZ")
        self.expect("Buffer A",b"\x1bxediff-buffers\r")
        text = self.expect("Ediff 1/1",b"\r*scratch*\r")
        self.assertIn("XYZ", text)
        self.expect("Ediff closed",b"q")
        self.expect("Undo",b"\x1f\x1f\x1f")
        os.write(self.master,b"\x18\x03")
        self.assertEqual(self.p.wait(timeout=5),0)
