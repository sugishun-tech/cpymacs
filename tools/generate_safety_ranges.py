#!/usr/bin/env python3
"""Regenerate the shared Unicode 17.0 safety policy from verified local UCD files.

No downloads occur. --check compares exact output bytes without writing files.
Exit codes: 0 = generated or identical, 1 = generated files differ, 2 = error.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
VERSION = "17.0.0"
SOURCE = f"https://www.unicode.org/Public/{VERSION}/ucd/"
SHA256 = {
    "UnicodeData.txt": "2e1efc1dcb59c575eedf5ccae60f95229f706ee6d031835247d843c11d96470c",
    "DerivedCoreProperties.txt": "24c7fed1195c482faaefd5c1e7eb821c5ee1fb6de07ecdbaa64b56a99da22c08",
    "PropList.txt": "130dcddcaadaf071008bdfce1e7743e04fdfbc910886f017d9f9ac931d8c64dd",
}
CATEGORIES = {"Cc", "Cf", "Zs", "Zl", "Zp"}


def codepoints(sources: dict[str, str]) -> set[int]:
    selected = set()
    pending = None
    for line in sources["UnicodeData.txt"].splitlines():
        if not line:
            continue
        fields = line.split(";")
        point, name, category = int(fields[0], 16), fields[1], fields[2]
        if name.endswith(", First>"):
            if pending is not None:
                raise ValueError("Nested UnicodeData range")
            pending = (point, category)
        elif name.endswith(", Last>"):
            if pending is None or pending[0] > point or pending[1] != category:
                raise ValueError("Invalid UnicodeData range")
            if category in CATEGORIES:
                selected.update(range(pending[0], point + 1))
            pending = None
        elif category in CATEGORIES:
            selected.add(point)
    if pending is not None:
        raise ValueError("Unclosed UnicodeData range")
    for filename, wanted in (("DerivedCoreProperties.txt", "Default_Ignorable_Code_Point"),
                             ("PropList.txt", "Noncharacter_Code_Point")):
        for line in sources[filename].splitlines():
            body = line.partition("#")[0].strip()
            if not body:
                continue
            fields = [field.strip() for field in body.split(";")]
            if fields[1] != wanted:
                continue
            limits = fields[0].split("..")
            first, last = int(limits[0], 16), int(limits[-1], 16)
            if not 0 <= first <= last <= 0x10FFFF:
                raise ValueError("Invalid property range")
            selected.update(range(first, last + 1))
    selected.add(0xFFFD)
    selected.difference_update((0x09, 0x0A, 0x0D, 0x20))
    return selected


def generate(sources: dict[str, str]) -> dict[Path, bytes]:
    ranges: list[list[int]] = []
    for point in sorted(codepoints(sources)):
        if ranges and point == ranges[-1][1] + 1:
            ranges[-1][1] = point
        else:
            ranges.append([point, point])
    header = (
        "/* Unicode 17.0.0: Cc/Cf/Zs/Zl/Zp, Default_Ignorable_Code_Point,\n"
        " * Noncharacter_Code_Point, U+FFFD; excluding TAB, LF, CR, ASCII SPACE.\n"
        f" * Source: {SOURCE}\n"
        " * Generated, keep in sync with tools/safety_ranges.json. */\n"
        "static const CodepointRange safety_ranges[]={\n"
        + "".join(f"    {{0x{first:X}u,0x{last:X}u}},\n" for first, last in ranges)
        + "};\n"
    )
    policy = {"unicode_version": VERSION,
              "sources": [SOURCE + filename for filename in SHA256], "ranges": ranges}
    return {ROOT / "include/safety_ranges.h": header.encode("utf-8"),
            ROOT / "tools/safety_ranges.json": (json.dumps(policy, indent=2) + "\n").encode("utf-8")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ucd-dir", type=Path, required=True, help="directory containing the three pinned UCD files")
    parser.add_argument("--check", action="store_true", help="compare exact bytes and leave generated files untouched")
    args = parser.parse_args()
    try:
        sources = {}
        for filename, expected in SHA256.items():
            data = (args.ucd_dir / filename).read_bytes()
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected:
                raise ValueError(f"SHA-256 mismatch for {filename}: expected {expected}, got {actual}")
            sources[filename] = data.decode("utf-8", errors="strict")
        outputs = generate(sources)
        if args.check:
            different = [str(path.relative_to(ROOT)) for path, data in outputs.items()
                         if not path.is_file() or path.read_bytes() != data]
            if different:
                print("DIFFER: " + ", ".join(different))
                return 1
            print("PASS: Unicode 17.0.0 source SHA-256 verified; C header and JSON are byte-identical")
        else:
            for path, data in outputs.items():
                path.write_bytes(data)
            print("Generated: " + ", ".join(str(path.relative_to(ROOT)) for path in outputs))
        return 0
    except (OSError, ValueError, IndexError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
