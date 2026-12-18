#!/usr/bin/env python3
"""Exercise the native terminal frontend in a real pseudoterminal."""
from __future__ import annotations
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import signal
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
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError('Condition did not become true before timeout')


class FrontendTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='cpymacs-ui-')
        self.directory=Path(self.temp.name)
        self.processes=[]
        self.errors=tempfile.TemporaryFile()

    def tearDown(self):
        for process in reversed(self.processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill();process.wait()
            if process.stdout:
                process.stdout.close()
        self.errors.seek(0)
        errors=self.errors.read().decode(errors='replace')
        self.errors.close()
        self.temp.cleanup()
        self.assertNotIn('AddressSanitizer',errors)
        self.assertNotIn('runtime error:',errors)

    def launch(self,args,**kwargs):
        process=subprocess.Popen(list(map(str,args)),stderr=self.errors,**kwargs)
        self.processes.append(process)
        return process

    def terminal(self,target,term="xterm-256color",locale=None,eol="target"):
        master,slave=pty.openpty()
        before=termios.tcgetattr(slave)
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',24,80,0,0))
        process=self.launch([BINARY,'--no-user-config',target],stdin=slave,stdout=slave,
                            env=dict(os.environ,TERM=term,CPYMACS_PASTE_EOL=eol,LC_ALL=locale or os.environ.get("LC_ALL",""),DISPLAY='invalid:73',WAYLAND_DISPLAY='wayland-test'))
        output=bytearray()
        stop=threading.Event()
        def drain():
            while not stop.is_set():
                try:
                    if select.select([master],[],[],0.05)[0]:
                        chunk=os.read(master,65536)
                        if not chunk:return
                        output.extend(chunk)
                except OSError:return
        reader=threading.Thread(target=drain,daemon=True)
        reader.start()
        until(lambda:b'\x1b[?2004h' in output)
        return process,master,slave,before,output,stop,reader

    def test_terminal_keys_unicode_paste_save_and_restore(self):
        target=self.directory/'terminal.txt'
        p,master,slave,before,output,stop,reader=self.terminal(target)
        try:
            os.write(master,b'hello\r\tworld')
            os.write(master,b'\x1b[200~'+('\n\u65e5\u672c\u8a9e\n').encode()+b'\x1b[201~')
            os.write(master,b'\x18\x13')
            until(lambda:target.exists() and target.read_text()=='hello\n    world\n\u65e5\u672c\u8a9e\n')
            os.write(master,b'\x18\x03')
            self.assertEqual(p.wait(timeout=8),0)
            time.sleep(0.05)
            self.assertEqual(termios.tcgetattr(slave),before)
            self.assertIn(b'\x1b[?2004l',output)
        finally:
            stop.set();reader.join(timeout=2);os.close(master);os.close(slave)

    def test_terminal_signal_restores_terminal(self):
        p,master,slave,before,output,stop,reader=self.terminal(self.directory/'signal.txt')
        try:
            p.send_signal(signal.SIGTERM)
            self.assertEqual(p.wait(timeout=8),0)
            self.assertEqual(termios.tcgetattr(slave),before)
        finally:
            stop.set();reader.join(timeout=2);os.close(master);os.close(slave)

    def test_c_locale_paste_and_interrupt_during_partial_input(self):
        for term in ("putty", "screen-256color", "tmux-256color", "linux", "xterm-256color"):
            with self.subTest(term=term):
                target = self.directory/(term+".txt")
                p,master,slave,before,output,stop,reader = self.terminal(target, term, "C")
                try:
                    text = "日\n\tA    \n続".encode()
                    os.write(master, b"\x1b[200~"+text+b"\x1b[201~\x18\x13")
                    until(lambda: target.exists() and target.read_bytes() == text)
                    until(lambda: "日".encode() in output)
                    os.write(master, b"\x1b[200~not committed")
                    until(lambda: b"Receiving paste" in output)
                    p.send_signal(signal.SIGHUP)
                    self.assertEqual(p.wait(timeout=8), 0)
                    self.assertEqual(termios.tcgetattr(slave), before)
                    self.assertEqual(target.read_bytes(), text)
                finally:
                    stop.set();reader.join(timeout=2);os.close(master);os.close(slave)

    def test_literal_paste_preserves_received_eols(self):
        target = self.directory/"literal.txt"
        bom = b"\xef\xbb\xbf"
        target.write_bytes(bom)
        p,master,slave,before,output,stop,reader = self.terminal(target,term="putty",eol="literal")
        try:
            payload = " \t日本\rB\r\nC\n\nZ   ".encode()
            os.write(master, b"\x1b[200~"+payload+b"\x1b[201~")
            os.write(master, b"\x1b[19~"+payload+b"\x1b[19~")
            os.write(master, b"\x18\x13")
            if os.environ.get("CPYMACS_MODE") == "safety":
                until(lambda: b"Save blocked:" in output)
                self.assertEqual(target.read_bytes(), bom)
                os.write(master, b"\x1bxsafety-check\r\x1bxsafety-approve\r\x18\x13")
            until(lambda: target.read_bytes() == bom + payload*2)
            self.assertNotIn(b"\x1b[?1002h", output)
            self.assertNotIn(b"\x1b[?1006h", output)
            os.write(master,b"\x18\x03")
            self.assertEqual(p.wait(timeout=8),0)
            self.assertEqual(termios.tcgetattr(slave),before)
        finally:
            stop.set();reader.join(timeout=2);os.close(master);os.close(slave)

    def test_nox_is_an_ordinary_filename(self):
        (self.directory/'nox').write_text('ordinary file\n',encoding='utf-8')
        result=subprocess.run([BINARY,'--batch','--no-python','nox'],cwd=self.directory,
                              input=b'{"op":"get_text","no_snapshot":true}\n',
                              stdout=subprocess.PIPE,stderr=self.errors,timeout=10,check=True)
        self.assertEqual(json.loads(result.stdout)['result'],'ordinary file\n')

    def test_removed_frontend_options_fail_clearly(self):
        for option in ('--nox','-nox','-nw'):
            with self.subTest(option=option):
                result=subprocess.run([BINARY,option],capture_output=True,timeout=5)
                self.assertEqual(result.returncode,2)
                self.assertIn(b'unknown option',result.stderr)

    def test_no_terminal_does_not_start_configuration(self):
        config=self.directory/'config.py'
        marker=self.directory/'loaded'
        config.write_text(f'from pathlib import Path\nPath({str(marker)!r}).touch()\n')
        result=subprocess.run([BINARY,'--config',str(config)],stdin=subprocess.DEVNULL,
                              capture_output=True,timeout=5)
        self.assertEqual(result.returncode,2)
        self.assertIn(b'needs a TTY',result.stderr)
        self.assertFalse(marker.exists())

    def test_conflicting_backend_modes_fail(self):
        result=subprocess.run([BINARY,'--batch','--server',str(self.directory/'socket')],
                              capture_output=True,timeout=5)
        self.assertEqual(result.returncode,2)
        self.assertIn(b'mutually exclusive',result.stderr)

    def test_idle_backend_stops_on_signal_without_closing_input(self):
        for sig in (signal.SIGTERM,signal.SIGINT):
            with self.subTest(signal=sig):
                p=self.launch([BINARY,'--batch','--no-python'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
                try:
                    p.stdin.write(b'{"op":"get_text","no_snapshot":true}\n')
                    p.stdin.flush()
                    self.assertTrue(json.loads(p.stdout.readline())['ok'])
                    # Stop while read() waits for the rest of an unfinished frame.
                    p.stdin.write(b'{"op":');p.stdin.flush();time.sleep(0.03)
                    p.send_signal(sig)
                    self.assertEqual(p.wait(timeout=3),0)
                finally:
                    p.stdin.close()


if __name__=='__main__':unittest.main(verbosity=2)
