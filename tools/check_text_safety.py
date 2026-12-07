#!/usr/bin/env python3
"""Inspect UTF-8 text, or the staged Git blobs, without changing any files.

Exit codes: 0 = no new finding, 1 = findings, 2 = unable to complete a check.
The Unicode policy is pinned in the adjacent safety_ranges.json. Python's own
Unicode database supplies descriptive names only, never detection decisions.

Explicit files are always text and strictly checked. In --staged mode known
source/config extensions are also always text. Other blobs containing NUL or
invalid UTF-8 are reported as skipped binary files; explicit Git binary
attributes are honored for those other files. Symlinks and submodules are
reported as skipped and never followed. Use explicit files for unusual text
formats whose encoding must be checked. --syntax additionally compiles .py
and .pyi bytes using this Python interpreter, but never executes the code.
A file or baseline with more than 65,536 special characters fails closed with
exit 2, keeping diagnostic memory bounded rather than silently omitting them.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

MAX_BYTES = 64 * 1024 * 1024
MAX_SPECIAL_CHARACTERS = 65536
TEXT_SUFFIXES = frozenset(
    ".py .pyi .pyx .pxd .pxi .c .h .cc .cpp .cxx .hpp .rs .go .java .kt .swift "
    ".js .jsx .mjs .cjs .ts .tsx .html .htm .xml .xhtml .css .scss .sass .less "
    ".json .jsonl .yaml .yml .toml .ini .cfg .conf .txt .md .rst .adoc .csv .tsv "
    ".sh .bash .zsh .fish .ps1 .bat .cmd .sql .rb .php .lua .pl .pm .ex .exs "
    ".erl .hrl .hs .lhs .ml .mli .fs .fsx .clj .cljs .lisp .el .scm .r .R "
    ".tex .bib .cmake .gradle .properties .dockerfile .service .socket .env"
    .lower().split()
)
TEXT_NAMES = frozenset({"makefile", "gnumakefile", "dockerfile", "cmakelists.txt",
                        ".gitignore", ".gitattributes", ".gitmodules", ".editorconfig",
                        ".env", "license", "copying", "readme"})
EOLS = re.compile(r"\r\n|\r|\n")


class CheckError(Exception):
    pass


@dataclass
class Scan:
    lines: list[tuple[bytes, list[dict]]]
    endings: set[str]
    invalid: dict | None = None
    bom: bool = False
    special_characters: int = 0


def load_policy() -> tuple[str, re.Pattern]:
    try:
        policy = json.loads(Path(__file__).with_name("safety_ranges.json").read_text(encoding="utf-8"))
        ranges = policy["ranges"]
        previous = -1
        parts = []
        for first, last in ranges:
            if not isinstance(first, int) or not isinstance(last, int) or not previous < first <= last <= 0x10FFFF:
                raise ValueError("invalid or unordered range")
            parts.append(re.escape(chr(first)) + ("-" + re.escape(chr(last)) if first != last else ""))
            previous = last
        if not parts:
            raise ValueError("empty policy")
        return str(policy["unicode_version"]), re.compile("[" + "".join(parts) + "]")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise CheckError(f"Cannot load Unicode policy: {exc}") from exc


def character_name(character: str) -> str:
    special = {0: "NUL", 0x1B: "ESCAPE / terminal control", 0xFEFF: "embedded BOM / ZERO WIDTH NO-BREAK SPACE"}
    return special.get(ord(character), unicodedata.name(character, "invisible, format or non-ASCII whitespace"))


def scan(data: bytes, pattern: re.Pattern) -> Scan:
    bom = data.startswith(b"\xef\xbb\xbf")
    prefix = 3 if bom else 0
    try:
        text = data[prefix:].decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return Scan([], set(), {"kind": "invalid_utf8", "byte_offset": prefix + exc.start,
                               "message": "Invalid UTF-8; no decoding or replacement was applied"}, bom)
    result = Scan([], set(), bom=bom)
    start = 0
    byte_start = prefix
    line = 1
    # CR, LF, and CRLF alone are physical EOLs. Unicode separators remain data.
    for ending in EOLS.finditer(text):
        body = text[start:ending.start()]
        encoded = body.encode("utf-8")
        inspect_line(result, body, encoded, byte_start, line, pattern)
        result.endings.add({"\n": "LF", "\r\n": "CRLF", "\r": "CR"}[ending.group()])
        byte_start += len(encoded) + len(ending.group())
        start = ending.end()
        line += 1
    body = text[start:]
    inspect_line(result, body, body.encode("utf-8"), byte_start, line, pattern)
    return result


def inspect_line(result: Scan, body: str, encoded: bytes, byte_start: int, line: int,
                 pattern: re.Pattern) -> None:
    issues = []
    previous = 0
    offset = byte_start
    for match in pattern.finditer(body):
        result.special_characters += 1
        if result.special_characters > MAX_SPECIAL_CHARACTERS:
            raise CheckError(f"More than {MAX_SPECIAL_CHARACTERS} special characters; diagnostic limit exceeded")
        offset += len(body[previous:match.start()].encode("utf-8"))
        character = match.group()
        issues.append({"kind": "nul" if character == "\x00" else "suspicious_character",
                       "line": line, "column": match.start() + 1, "byte_offset": offset,
                       "codepoint": f"U+{ord(character):04X}", "name": character_name(character)})
        offset += len(character.encode("utf-8"))
        previous = match.end()
    if issues:
        result.lines.append((hashlib.sha256(encoded).digest(), issues))


def compare(path: str, data: bytes, baseline: bytes | None, pattern: re.Pattern,
            syntax: bool) -> dict:
    current = scan(data, pattern)
    findings = []
    old = scan(baseline, pattern) if baseline is not None else Scan([], set())
    allowance = Counter(digest for digest, issues in old.lines
                        if not any(issue["kind"] == "nul" for issue in issues))
    existing = 0
    if current.invalid:
        findings.append(current.invalid)
    else:
        for digest, issues in current.lines:
            # A NUL is unsupported text even if it was already present.
            if allowance[digest] and not any(issue["kind"] == "nul" for issue in issues):
                allowance[digest] -= 1
                existing += len(issues)
            else:
                findings.extend(issues)
        if len(current.endings) > 1 and current.endings - old.endings:
            findings.append({"kind": "mixed_line_endings", "endings": sorted(current.endings),
                             "message": "New mixed CR/LF/CRLF line endings"})
        if syntax and Path(path).suffix.lower() in {".py", ".pyi"}:
            try:
                compile(data, path, "exec", dont_inherit=True)
            except (SyntaxError, ValueError, OverflowError) as exc:
                findings.append({"kind": "python_syntax", "line": getattr(exc, "lineno", None),
                                 "column": getattr(exc, "offset", None),
                                 "message": str(exc).splitlines()[0]})
    return {"path": path, "status": "findings" if findings else "clean", "findings": findings,
            "existing_special_characters": existing, "line_endings": sorted(current.endings),
            "utf8_bom": current.bom, "bytes": len(data)}


def git(repo: str, *arguments: str, input_data: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(["git", "-C", repo, *arguments], input=input_data,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                                env=dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1"))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f"Git failed: {exc}") from exc
    if result.returncode:
        message = result.stderr.decode("utf-8", "backslashreplace").strip()
        raise CheckError(f"Git {' '.join(arguments[:2])} failed: {message}")
    return result.stdout


def staged_entries(repo: str) -> list[dict]:
    fields = git(repo, "diff", "--cached", "--raw", "-z", "--no-abbrev", "--no-ext-diff",
                 "--find-renames", "--diff-filter=ACMRU").split(b"\x00")
    result = []
    at = 0
    while at < len(fields) and fields[at]:
        header = fields[at].split()
        at += 1
        if len(header) != 5 or not header[0].startswith(b":") or at >= len(fields):
            raise CheckError("Unexpected Git raw diff framing")
        old_mode, mode, old_oid, oid, status = header
        path = fields[at]
        at += 1
        old_path = path
        if status[:1] in {b"R", b"C"}:
            if at >= len(fields):
                raise CheckError("Incomplete Git rename framing")
            path = fields[at]
            at += 1
        result.append({"path_bytes": path, "path": os.fsdecode(path), "old_path": os.fsdecode(old_path),
                       "mode": mode.decode("ascii"), "oid": oid.decode("ascii"),
                       "old_oid": old_oid.decode("ascii") if status[:1] != b"C" else "0" * len(old_oid),
                       "change": status.decode("ascii")})
    return result


def staged_attributes(repo: str, entries: list[dict]) -> dict[bytes, dict[str, str]]:
    if not entries:
        return {}
    raw = git(repo, "check-attr", "--cached", "-z", "--stdin", "text", "diff", "binary",
              input_data=b"".join(item["path_bytes"] + b"\x00" for item in entries))
    fields = raw.split(b"\x00")
    if fields[-1] != b"" or (len(fields) - 1) % 3:
        raise CheckError("Unexpected Git attribute framing")
    result: dict[bytes, dict[str, str]] = {}
    for at in range(0, len(fields) - 1, 3):
        result.setdefault(fields[at], {})[fields[at + 1].decode("ascii")] = fields[at + 2].decode("utf-8", "replace")
    return result


def read_blob(repo: str, oid: str, limit: int) -> bytes:
    if not oid.strip("0"):
        return b""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
        raise CheckError("Unexpected Git object ID")
    size = int(git(repo, "cat-file", "-s", oid))
    if size > limit:
        raise CheckError(f"Blob is {size} bytes; --max-bytes limit is {limit}")
    content = git(repo, "cat-file", "blob", oid)
    if len(content) != size:
        raise CheckError("Git blob size changed or its output was incomplete")
    return content


def known_text(path: str, attributes: dict[str, str]) -> bool:
    name = Path(path).name.lower()
    return (Path(path).suffix.lower() in TEXT_SUFFIXES or name in TEXT_NAMES
            or attributes.get("text") == "set"
            or attributes.get("diff", "unspecified") not in {"unset", "unspecified"})


def inspect_staged(repo: str, pattern: re.Pattern, syntax: bool, limit: int) -> list[dict]:
    entries = staged_entries(repo)
    attributes = staged_attributes(repo, entries)
    results = []
    for item in entries:
        path = item["path"]
        base = {"path": path, "change": item["change"]}
        if item["change"].startswith("U"):
            results.append({**base, "status": "error", "error": "Unmerged index entry"})
            continue
        if item["mode"] in {"120000", "160000"}:
            reason = "symbolic link; target not followed" if item["mode"] == "120000" else "submodule"
            results.append({**base, "status": "skipped", "reason": reason})
            continue
        attrs = attributes.get(item["path_bytes"], {})
        forced_text = known_text(path, attrs)
        if not forced_text and (attrs.get("binary") == "set" or attrs.get("text") == "unset" or attrs.get("diff") == "unset"):
            results.append({**base, "status": "skipped", "reason": "binary Git attribute"})
            continue
        try:
            data = read_blob(repo, item["oid"], limit)
            if not forced_text:
                try:
                    if b"\x00" in data:
                        raise UnicodeError("NUL")
                    data.decode("utf-8", errors="strict")
                except UnicodeError:
                    results.append({**base, "status": "skipped", "reason": "binary/non-UTF-8 blob with no text declaration"})
                    continue
            baseline = read_blob(repo, item["old_oid"], limit)
            results.append({**compare(path, data, baseline, pattern, syntax), "change": item["change"]})
        except (CheckError, ValueError) as exc:
            results.append({**base, "status": "error", "error": str(exc)})
    return results


def read_file(path: str, limit: int) -> bytes:
    try:
        with open(path, "rb") as source:
            data = source.read(limit + 1)
        if len(data) > limit:
            raise CheckError(f"File exceeds --max-bytes limit ({limit})")
        return data
    except OSError as exc:
        raise CheckError(str(exc)) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", metavar="FILE")
    parser.add_argument("--staged", action="store_true", help="inspect index blobs relative to HEAD, including unborn repositories")
    parser.add_argument("--repo", default=".", help="Git working directory for --staged (default: current directory)")
    parser.add_argument("--baseline", metavar="FILE", help="compare one explicit file with this reviewed earlier version")
    parser.add_argument("--syntax", action="store_true", help="also compile .py/.pyi with the current interpreter, without executing")
    parser.add_argument("--json", action="store_true", help="emit one machine-readable JSON result")
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES, help=f"per-file read limit (default: {MAX_BYTES})")
    args = parser.parse_args(argv)
    if args.max_bytes <= 0 or (args.staged and (args.files or args.baseline)) or (not args.staged and not args.files):
        parser.error("choose FILE... or --staged, with a positive --max-bytes")
    if args.baseline and len(args.files) != 1:
        parser.error("--baseline requires exactly one input FILE")
    version = "unknown"
    try:
        version, pattern = load_policy()
        if args.staged:
            files = inspect_staged(args.repo, pattern, args.syntax, args.max_bytes)
        else:
            baseline = read_file(args.baseline, args.max_bytes) if args.baseline else None
            if baseline is not None and scan(baseline, pattern).invalid:
                raise CheckError("Baseline is not valid UTF-8; no comparison was attempted")
            files = []
            for path in args.files:
                try:
                    files.append(compare(path, read_file(path, args.max_bytes), baseline, pattern, args.syntax))
                except CheckError as exc:
                    files.append({"path": path, "status": "error", "error": str(exc)})
    except (CheckError, MemoryError, RecursionError) as exc:
        files = [{"path": None, "status": "error", "error": str(exc) or type(exc).__name__}]
    findings = sum(len(item.get("findings", [])) for item in files)
    errors = sum(item["status"] == "error" for item in files)
    skipped = sum(item["status"] == "skipped" for item in files)
    code = 2 if errors else 1 if findings else 0
    report = {"unicode_version": version, "mode": "staged" if args.staged else "files", "files": files,
              "findings": findings, "errors": errors, "skipped": skipped, "exit_code": code}
    if args.json:
        print(json.dumps(report, ensure_ascii=True))
    else:
        for item in files:
            label = ascii(item["path"]) if item["path"] is not None else "checker"
            if item["status"] == "error":
                print(f"ERROR {label}: {ascii(item['error'])}")
            elif item["status"] == "skipped":
                print(f"SKIP {label}: {item['reason']}")
            for issue in item.get("findings", []):
                location = f":{issue['line']}:{issue.get('column', 1)}" if issue.get("line") else ""
                description = (issue["codepoint"] + " " + issue["name"] if "codepoint" in issue else issue["message"])
                print(f"CHECK {label}{location}: {ascii(description)}")
        print(f"Checked {len(files) - skipped} file(s): {findings} finding(s), {errors} error(s), {skipped} skipped")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
