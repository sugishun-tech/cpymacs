#!/usr/bin/env python3
"""Startup policy, environment precedence and native-frontend forwarding."""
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
import time
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())


class ExecutionModes(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cpymacs-modes-")
        self.directory = Path(self.temporary.name)
        self.environment = dict(os.environ, CPYMACS_RECOVERY="0", TERM="xterm-256color")
        self.environment.pop("CPYMACS_MODE", None)
        self.environment["CPYMACS_RECOVERY_DIR"] = str(self.directory / "recovery")

    def tearDown(self):
        self.temporary.cleanup()

    def run_backend(self, *arguments, environment=None, requests=None):
        frames = requests or [{"op": "hello"}]
        result = subprocess.run(
            [BINARY, "--batch", "--no-python", "--no-user-config", *map(str, arguments)],
            input=b"".join(json.dumps(frame).encode() + b"\n" for frame in frames),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=self.directory,
            env=self.environment if environment is None else environment, timeout=10,
        )
        self.assertNotIn(b"AddressSanitizer", result.stderr)
        self.assertNotIn(b"runtime error:", result.stderr)
        return result

    def assert_mode(self, expected, *arguments, environment=None):
        result = self.run_backend(*arguments, environment=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        self.assertTrue(response["ok"])
        self.assertEqual(response["execution_mode"], expected)
        self.assertEqual(response["state"]["execution_mode"], expected)
        self.assertIn("[" + expected.upper() + "]", response["state"]["panes"][0]["modeline"])

    def test_default_is_fast(self):
        self.assert_mode("fast")
        self.assert_mode("fast", environment=dict(self.environment, CPYMACS_MODE=""))

    def test_explicit_modes(self):
        self.assert_mode("fast", "--fast")
        self.assert_mode("safety", "--safety")
        self.assert_mode("safety", "--safety", "--safety")

    def test_environment_selects_mode(self):
        for mode in ("fast", "safety"):
            with self.subTest(mode=mode):
                self.assert_mode(mode, environment=dict(self.environment, CPYMACS_MODE=mode))

    def test_explicit_mode_overrides_environment(self):
        for value in ("fast", "safety", "invalid"):
            for mode in ("fast", "safety"):
                with self.subTest(environment=value, argument=mode):
                    self.assert_mode(mode, "--" + mode,
                                     environment=dict(self.environment, CPYMACS_MODE=value))

    def test_invalid_environment_does_not_start_configuration(self):
        marker = self.directory / "configuration-ran"
        config = self.directory / "init.py"
        config.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
        result = subprocess.run([BINARY, "--batch", "--no-user-config", "--config", str(config)],
                                input=b"", capture_output=True,
                                env=dict(self.environment, CPYMACS_MODE="saefty"), timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"CPYMACS_MODE must be fast or safety", result.stderr)
        self.assertFalse(marker.exists())

    def test_conflicting_flags_fail(self):
        for flags in (("--fast", "--safety"), ("--safety", "--fast")):
            result = self.run_backend(*flags)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"mutually exclusive", result.stderr)

    def test_connect_cannot_override_server_policy(self):
        for flag in ("--fast", "--safety"):
            result = subprocess.run([BINARY, "--connect", str(self.directory / "socket"), flag],
                                    input=b"", capture_output=True, env=self.environment, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"cannot change backend configuration or mode", result.stderr)

    def test_flag_after_double_dash_is_a_filename(self):
        target = self.directory / "--safety"
        target.write_text("ordinary filename\n")
        result = self.run_backend("--", "--safety", requests=[{"op": "hello"},
                                                            {"op": "get_text", "no_snapshot": True}])
        self.assertEqual(result.returncode, 0, result.stderr)
        first, second = map(json.loads, result.stdout.splitlines())
        self.assertEqual(first["execution_mode"], "fast")
        self.assertEqual(second["result"], "ordinary filename\n")

    def test_no_snapshot_hello_reports_mode_without_rendering(self):
        result = self.run_backend("--safety", requests=[{"op": "hello", "no_snapshot": True}])
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        self.assertEqual(response["execution_mode"], "safety")
        self.assertNotIn("state", response)

    def test_mode_is_not_mutable_through_protocol(self):
        for mode in ("fast", "safety"):
            result = self.run_backend("--" + mode, requests=[
                {"op": "set_execution_mode", "mode": "safety" if mode == "fast" else "fast"},
                {"op": "hello"},
            ])
            self.assertEqual(result.returncode, 0, result.stderr)
            rejected, hello = map(json.loads, result.stdout.splitlines())
            self.assertFalse(rejected["ok"])
            self.assertEqual(hello["execution_mode"], mode)

    def test_native_frontend_forwards_mode_and_save_policy(self):
        cases = (("safety", ["--safety"], "fast"),
                 ("fast", ["--fast"], "safety"),
                 ("safety", [], "safety"), ("fast", [], None))
        for index, (mode, flags, environment_mode) in enumerate(cases):
            with self.subTest(mode=mode, flags=flags, environment=environment_mode):
                target = self.directory / f"terminal-{index}.txt"
                target.write_bytes(b"original\n")
                environment = dict(self.environment)
                if environment_mode is not None:
                    environment["CPYMACS_MODE"] = environment_mode
                master, slave = pty.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 120, 0, 0))
                with tempfile.TemporaryFile() as errors:
                    process = subprocess.Popen([BINARY, "--no-python", "--no-user-config", *flags, str(target)],
                                               stdin=slave, stdout=slave, stderr=errors, env=environment)
                    output = bytearray()

                    def wait_for(predicate):
                        deadline = time.monotonic() + 8
                        while time.monotonic() < deadline:
                            if predicate():
                                return
                            if process.poll() is not None:
                                errors.seek(0)
                                self.fail(f"Frontend exited {process.returncode}: {errors.read()!r}")
                            if select.select([master], [], [], 0.05)[0]:
                                output.extend(os.read(master, 65536))
                        self.fail(f"Frontend condition timed out: {bytes(output[-1500:])!r}")

                    try:
                        wait_for(lambda: b"\x1b[?2004h" in output and
                                 ("[" + mode.upper() + "]").encode() in output)
                        os.write(master, b"\x1b[200~" + "x\u200by".encode() + b"\x1b[201~\x18\x13")
                        if mode == "safety":
                            wait_for(lambda: b"Save blocked" in output)
                            self.assertEqual(target.read_bytes(), b"original\n")
                        else:
                            wait_for(lambda: target.read_bytes() == "x\u200byoriginal\n".encode())
                            self.assertFalse((self.directory / ".cpymacs-backups").exists())
                    finally:
                        if process.poll() is None:
                            process.send_signal(signal.SIGTERM)
                        try:
                            code = process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait()
                            raise
                        os.close(master)
                        os.close(slave)
                    self.assertEqual(code, 0)
                    errors.seek(0)
                    stderr = errors.read()
                    self.assertNotIn(b"AddressSanitizer", stderr)
                    self.assertNotIn(b"runtime error:", stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
