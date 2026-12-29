#!/usr/bin/env python3
"""Compare the production JSON Lines decoder with Python's independent parser.

Valid randomized documents, raw/escaped Unicode and malformed mutations must
retain their exact values or reject the complete request. The oracle applies
cpymacs' documented no-NUL, Unicode scalar and signed 64-bit integer policy.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest

BINARY = str(Path(sys.argv.pop(1)).resolve())


def invalid_constant(value):
    raise ValueError(f"Non-JSON constant: {value}")


def scalar_string(value):
    return "\x00" not in value and all(not 0xD800 <= ord(c) <= 0xDFFF for c in value)


def allowed(value):
    if isinstance(value, str):
        return scalar_string(value)
    if type(value) is int:
        return -(1 << 63) <= value < (1 << 63)
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, list):
        return all(allowed(item) for item in value)
    if isinstance(value, dict):
        return all(scalar_string(key) and allowed(item) for key, item in value.items())
    return True


def oracle(frame):
    try:
        value = json.loads(frame.decode("utf-8"), parse_constant=invalid_constant)
    except (UnicodeDecodeError, ValueError):
        return None
    return value if allowed(value) else None


def random_value(rng, depth=0):
    choice = rng.randrange(8 if depth < 3 else 6)
    if choice == 0:
        return None
    if choice == 1:
        return bool(rng.randrange(2))
    if choice == 2:
        return rng.choice((0, -(1 << 63), (1 << 63) - 1, rng.randrange(-(1 << 62), 1 << 62)))
    if choice == 3:
        return rng.uniform(-1e20, 1e20)
    if choice in (4, 5):
        alphabet = 'abcd0123 "\\/\t\r\n日🙂\u009b\u2028\ufeff\ufffd\U0001dab5\U0010ffff'
        return "".join(rng.choice(alphabet) for _ in range(rng.randrange(48)))
    if choice == 6:
        return [random_value(rng, depth + 1) for _ in range(rng.randrange(5))]
    return {f'k{index}日"\\': random_value(rng, depth + 1) for index in range(rng.randrange(5))}


class JsonProtocolTests(unittest.TestCase):
    def test_independent_json_oracle_and_mutation_recovery(self):
        rng = random.Random(0xC0DEC029)
        prefix = b'{"op":"get_text","no_snapshot":true,"id":'
        frames = []
        # Invalid constants/numeric spellings, controls, escapes and nested
        # separators must fail equally with ASCII and Unicode elsewhere.
        invalid = [
            b'NaN', b'Infinity', b'-Infinity', b'+1', b'01', b'-01', b'1.', b'.1',
            b'1e', b'1e+', b'1e-', b'1e1e2', b'0x10', b'--1', b'00.1',
            b'truefalse', b'True', b'undefined', b'NULL', b'[1,]', b'{"x":1,}',
            b'[1 2]', b'{"x" 1}', b'{1:2}', b'{"x":}', b'[,1]', b'{,}',
            b'/* comment */0', b'0// comment', b'0 false', b'"\x1f"',
            b'"\\ud800"', b'"\\udc00"', b'"\\ud800\\ud800"', b'"\\u0000"',
            b'{"k\\u0000suffix":1}', b'"\\x20"', b'"\\u012z"', b'"\\v"',
            b'9223372036854775808', b'-9223372036854775809',
            b'1e999', b'-1e999', b'1.7976931348623159e308',
        ]
        for payload in invalid:
            frames.append(prefix + payload + b'}')
            frames.append(prefix + b'{"unicode":"\xe6\x97\xa5","value":' + payload + b'}}')
        for payload in (b'1.7976931348623157e308', b'-1.7976931348623157e308',
                        b'0e999', b'1e-999', b'-1e-999'):
            frames.append(prefix + payload + b'}')
            frames.append(prefix + b'{"unicode":"\xe6\x97\xa5","value":[' + payload + b']}')
        mutations = b'{}[],:"\\u0123456789+-. eEtruefalsn/#\t\r\x00'
        for _ in range(1200):
            value = random_value(rng)
            spellings = []
            for ensure_ascii in (False, True):
                payload = json.dumps(value, ensure_ascii=ensure_ascii, separators=(",", ":")).encode()
                spellings.append(payload)
                frames.append(prefix + payload + b'}')
            for _ in range(8):
                changed = bytearray(rng.choice(spellings))
                index = rng.randrange(len(changed) + 1)
                operation = rng.randrange(3)
                if operation == 0:
                    changed[index:index] = bytes([rng.choice(mutations)])
                elif operation == 1 and index < len(changed):
                    del changed[index]
                elif index < len(changed):
                    changed[index] = rng.choice(mutations)
                frames.append(prefix + changed + b'}')
        expected = [oracle(frame) for frame in frames]
        environment = dict(os.environ, CPYMACS_RECOVERY="0")
        result = subprocess.run(
            [BINARY, "--batch", "--no-python", "--no-user-config"],
            input=b"\n".join(frames) + b"\n", stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=environment, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        responses = result.stdout.splitlines()
        self.assertEqual(len(responses), len(frames))
        accepted = rejected = 0
        for index, (frame, want, response) in enumerate(zip(frames, expected, responses)):
            got = json.loads(response)
            if want is None:
                rejected += 1
                self.assertFalse(got["ok"], (index, frame, got))
            else:
                accepted += 1
                self.assertTrue(got["ok"], (index, frame, got))
                self.assertEqual(got["result"], "", (index, frame, got))
                self.assertEqual("id" in got, "id" in want, (index, frame, got))
                self.assertEqual(got.get("id"), want.get("id"), (index, frame, got))
        self.assertGreater(accepted, 2400)
        self.assertGreater(rejected, 2400)
        self.assertNotIn(b"AddressSanitizer", result.stderr)
        self.assertNotIn(b"runtime error:", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
