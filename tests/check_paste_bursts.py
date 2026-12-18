"""Optional multi-megabyte PTY check. Pass the path to the editor binary."""
import hashlib
import os
from unittest.mock import patch

from test_terminal_input import TerminalInputTests

BOM = b"\xef\xbb\xbf"
HEAD = b"original\r\n"
# Both multibyte lookalikes end in the raw CSI byte (0x9b).
UNIT = "   \t日本語\u65db19~\U0001f61b200~e\u0301\t\t  \r\r\n\n".encode()


def verify(policy, mode, bracketed):
    terminal = TerminalInputTests("test_terminal_paste_preserves_whitespace_and_normalizes_newlines")
    try:
        with patch.dict(os.environ, CPYMACS_PASTE_EOL=policy, CPYMACS_MODE=mode):
            terminal.setUp()
        path = terminal.directory / "multi.txt"
        path.write_bytes(BOM + HEAD)
        terminal.request("open", path=str(path))
        terminal.request("point", byte=len(HEAD))
        payload = UNIT * 70000 + b"tail  " + (b"\r\n" if bracketed else b"")
        converted = payload
        if policy == "target":
            converted = payload.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")
        if bracketed:
            terminal.paste(payload)
        else:
            terminal.write(b"\x1b[19~")
            terminal.write(payload)
            terminal.write(b"\x1b[19~")
        if policy == "literal" and mode == "safety":
            terminal.request("command", name="safety-check")
            terminal.request("command", name="safety-approve")
        terminal.request("save")
        saved = path.read_bytes()
        if saved != BOM + HEAD + converted:
            raise AssertionError(f"saved bytes differ for {mode} {policy} {bracketed=}")
        terminal.request("command", name="undo")
        terminal.assertEqual(terminal.text(), HEAD.decode())
        print(mode, policy, "bracket" if bracketed else "manual",
              len(payload), len(saved), hashlib.sha256(saved).hexdigest(), flush=True)
    finally:
        terminal.doCleanups()


if __name__ == "__main__":
    for eol in ("target", "literal"):
        for execution in ("fast", "safety"):
            for framed in (True, False):
                verify(eol, execution, framed)
