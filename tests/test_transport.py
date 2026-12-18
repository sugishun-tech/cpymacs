"""End-to-end backend startup, interrupted I/O and terminal teardown."""
import json
import os
from pathlib import Path
import pty
import select
import signal
import socket
import subprocess
import sys
import tempfile
import termios
import time
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())


class Transport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.recovery = self.root / "recovery"
        self.env = dict(os.environ, HOME=temp.name, XDG_CONFIG_HOME=temp.name,
                        CPYMACS_RECOVERY="1", CPYMACS_RECOVERY_DIR=str(self.recovery),
                        TERM="xterm-256color", LC_ALL="C.UTF-8")

    def start(self, *args, **kwargs):
        proc = subprocess.Popen([BINARY, *args], stderr=subprocess.PIPE,
                                env=self.env, **kwargs)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream:
                    stream.close()

        self.addCleanup(cleanup)
        return proc

    def terminal(self, *args):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        self.original = termios.tcgetattr(slave)
        self.slave = slave
        self.master = master
        return self.start(*args, stdin=slave, stdout=slave)

    def read_until(self, marker):
        deadline = time.monotonic() + 5
        data = bytearray()
        while marker not in data:
            self.assertTrue(select.select([self.master], [], [], max(0, deadline-time.monotonic()))[0],
                            f"no {marker!r} after {data[-120:]!r}")
            data.extend(os.read(self.master, 65536))
        return data

    def failure(self, proc, message):
        self.assertEqual(proc.wait(timeout=3), 1)
        self.assertEqual(termios.tcgetattr(self.slave), self.original)
        self.read_until(b"\x1b[?1049l")
        errors = proc.stderr.read()
        self.assertIn(b"backend disconnected", errors)
        self.assertIn(message, errors)

    def test_plugin_stdio_cannot_consume_or_inject_frames(self):
        config = self.root / "stdio.py"
        config.write_text(
            'import os, subprocess, sys\n'
            'os.write(1, b"native message\\n")\n'
            'subprocess.run([sys.executable, "-c", "print(123)"], check=True)\n'
            'assert os.read(0, 1) == b""\n'
            'api.status("ready")\n')
        proc = self.start("-q", "--batch", "--config", config, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        out, err = proc.communicate(b'{"op":"hello"}\n', timeout=8)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(len(out.splitlines()), 1, out[:100])
        self.assertEqual(json.loads(out)["state"]["message"], "ready")
        self.assertIn(b"native message", err)
        self.assertIn(b"123", err)

    def test_sigterm_during_slow_startup_drains_snapshot_after_terminal_restore(self):
        config = self.root / "slow.py"
        marker = self.root / "loading"
        config.write_text(f"from pathlib import Path\nimport time\nPath({str(marker)!r}).touch()\ntime.sleep(0.3)\n")
        proc = self.terminal("-q", "--config", config)
        self.read_until(b"\x1b[?2004h")
        until = time.monotonic() + 4
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.01)
        self.assertTrue(marker.exists())
        proc.terminate()
        self.read_until(b"\x1b[?1049l")
        self.assertEqual(termios.tcgetattr(self.slave), self.original)
        self.assertEqual(proc.wait(timeout=5), 0)
        self.assertEqual(proc.stderr.read(), b"")

    def test_startup_exit_status_is_visible(self):
        config = self.root / "exit.py"
        config.write_text("import os\nos._exit(42)\n")
        self.failure(self.terminal("-q", "--config", config), b"exited with status 42")

    def test_idle_child_death_restores_tty_without_another_key(self):
        config = self.root / "pid.py"
        pid = self.root / "backend.pid"
        config.write_text(f"import os, pathlib\npathlib.Path({str(pid)!r}).write_text(str(os.getpid()))\n")
        proc = self.terminal("-q", "--config", config)
        self.read_until(b"scratch")
        os.kill(int(pid.read_text()), signal.SIGKILL)
        self.failure(proc, b"signal 9")

    def test_connect_reaches_socket_without_backend_options(self):
        # Exercise the same launcher even where Unix listeners are unavailable.
        proc = self.terminal("--connect", str(self.root / "missing.sock"))
        status = proc.wait(timeout=3)
        errors = proc.stderr.read()
        self.assertEqual(status, 1, errors)
        self.assertIn(b"cpymacs connection:", errors)
        self.assertEqual(termios.tcgetattr(self.slave), self.original)

    def test_truncated_reply_restores_tty(self):
        path = str(self.root / "test.sock")
        try:
            server = socket.socket(socket.AF_UNIX)
        except PermissionError:
            self.skipTest("Unix listeners denied; partial EOF also covered by native socketpair")
        with server:
            server.bind(path)
            server.listen(1)
            server.settimeout(5)
            proc = self.terminal("--connect", path)
            ready, _, _ = select.select([server, proc.stderr], [], [], 5)
            if server not in ready:
                message = os.read(proc.stderr.fileno(), 4096) if proc.stderr in ready else b"timeout"
                self.fail(f"frontend did not connect: {message!r}")
            with server.accept()[0] as peer:
                peer.settimeout(5)
                with peer.makefile("rb") as stream:
                    self.assertEqual(json.loads(stream.readline())["op"], "snapshot")
                peer.sendall(b'{"ok":true')
            self.failure(proc, b"Protocol error")

    def test_termination_during_backpressure_checkpoints_latest_edit(self):
        proc = self.start("-q", "--safety", "--batch", "--no-python",
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        for text in ("first", "x" * (2**20)):
            proc.stdin.write(json.dumps(dict(op="insert", text=text, no_snapshot=True)).encode()+b"\n")
            proc.stdin.flush()
            self.assertTrue(json.loads(proc.stdout.readline())["ok"])
        # Leave this response unread. A partial write must not start an endless
        # retry after SIGTERM while the peer still has the read side open.
        proc.stdin.write(b'{"op":"get_text","no_snapshot":true}\n')
        proc.stdin.flush()
        self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
        time.sleep(0.08)
        proc.terminate()
        self.assertEqual(proc.wait(timeout=3), 0)
        snapshots = list(self.recovery.glob("session-*.cpr"))
        self.assertEqual(len(snapshots), 1)
        self.assertTrue(snapshots[0].read_bytes().endswith(b"first" + b"x" * (2**20)))


if __name__ == "__main__":
    unittest.main()
