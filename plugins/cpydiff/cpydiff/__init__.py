"""cpydiff: line-oriented comparison and merge for cpymacs."""
__version__ = "0.2.1"

_MAX_BYTES = 16 << 20
_MAX_LINES = 250_000
_MAX_HUNKS = 20_000
_VIEW = "cpydiff-mode"
_DIR_VIEW = "cpydiff-directory-mode"
_PAGE = 200  # cpymacs' maximum visible height
_TITLES = {
    "ediff": ("File A", "File B"),
    "ediff-files": ("File A", "File B"),
    "ediff-buffers": ("Buffer A", "Buffer B"),
    "ediff-directories": ("Directory A", "Directory B"),
    "ediff-merge": ("Common ancestor", "File A", "File B (merge target)"),
}


class _Stop(Exception):
    """Recoverable command refusal."""


def _lines(text):
    # str.splitlines also breaks at U+2028, form feed, etc. The editor doesn't.
    count = text.count("\n") + text.count("\r") - text.count("\r\n")
    if count + int(bool(text) and not text.endswith(("\n", "\r"))) > _MAX_LINES:
        raise _Stop("More than 250000 physical lines")
    if not any(c in text for c in "\v\f\x1c\x1d\x1e\x85\u2028\u2029"):
        return tuple(text.splitlines(keepends=True))
    import re
    return tuple(m[0] for m in re.finditer(r"[^\r\n]*(?:\r\n?|\n|\Z)", text) if m[0])


def _size(s):
    return len(s.encode("utf-8"))


def _offsets(lines):
    from array import array
    from itertools import accumulate
    offsets = array("I", accumulate(map(_size, lines), initial=0))
    if offsets[-1] > _MAX_BYTES or len(lines) > _MAX_LINES:
        raise _Stop("Result exceeds 16 MiB or 250000 lines")
    return offsets


def _keys(lines, ignore):
    if not ignore:
        return lines
    return tuple(s.replace(" ", "").replace("\t", "") for s in lines)


def _anchors(a, b, lo, hi, left, right):
    """Patience anchors: a longest increasing chain of unique pairs."""
    from bisect import bisect_left

    def unique(seq, x, y):
        indexes = {}
        for i in range(x, y):
            item = seq[i]
            indexes[item] = -1 if item in indexes else i
        return indexes

    aa, bb = unique(a, lo, hi), unique(b, left, right)
    tails, links = [], []
    for line, i in aa.items():
        if i < 0:
            continue
        j = bb.get(line, -1)
        if j < 0:
            continue
        k = bisect_left(tails, j)
        link = (i, j, links[k - 1] if k else None)
        if k == len(tails):
            tails.append(j)
            links.append(link)
        else:
            tails[k], links[k] = j, link
    result = []
    link = links[-1] if links else None
    while link:
        i, j, link = link
        result.append((i, j))
    result.reverse()
    return result


def _myers(a, b, lo, hi, left, right, budget):
    """Return matching runs or None. Cap both diagonal visits and snake work."""
    n, m = hi - lo, right - left
    if abs(n - m) > 96:
        return None
    prev = {1: (0, None)}
    for d in range(min(n + m, 96) + 1):
        row = {}
        for k in range(-d, d + 1, 2):
            budget[0] -= 1
            if budget[0] < 0:
                return None
            if k == -d or (k != d and prev[k - 1][0] < prev[k + 1][0]):
                x, link = prev[k + 1]
            else:
                x, link = prev[k - 1]
                x += 1
            y = x - k
            start = x
            while x < n and y < m and a[lo + x] == b[left + y]:
                x += 1
                y += 1
                budget[0] -= 1
                if budget[0] < 0:
                    return None
            if x > start:
                link = (lo + start, left + start - k, x - start, link)
            if x >= n and y >= m:
                runs = []
                while link:
                    i, j, length, link = link
                    runs.append((i, j, length))
                return runs[::-1]
            row[k] = x, link
        prev = row
    return None


def _trim(a, b, i, j, k, l):
    while i < j and k < l and a[i] == b[k]:
        i += 1
        k += 1
    while i < j and k < l and a[j - 1] == b[l - 1]:
        j -= 1
        l -= 1
    return i, j, k, l


def _diff(a, b):
    """Disjoint half-open (A0,A1,B0,B1,coarse) ranges. Never edit coarse gaps."""
    from difflib import SequenceMatcher
    changes = []
    budget = [600_000]
    small = 400_000

    def emit(i, j, k, l, coarse=False):
        if i != j or k != l:
            if len(changes) >= _MAX_HUNKS:
                raise _Stop("More than 20000 differences")
            changes.append((i, j, k, l, coarse))

    def gap(i, j, k, l, anchors=False):
        nonlocal small
        i, j, k, l = _trim(a, b, i, j, k, l)
        n, m = j - i, l - k
        if not n or not m or n == m == 1:
            emit(i, j, k, l)
            return
        # Equal-length sparse substitutions can be resolved without a full
        # occurrence index. Fall back on any possible cross-match or shift.
        if n == m:
            mismatches = []
            for u in range(n):
                if a[i+u] != b[k+u]:
                    mismatches.append(u)
                    if len(mismatches) > 256:
                        break
            if len(mismatches) <= 256 and {a[i+u] for u in mismatches}.isdisjoint(
                    b[k+u] for u in mismatches):
                start = last = mismatches[0]
                for u in mismatches[1:]:
                    if u > last + 1:
                        emit(i+start, i+last+1, k+start, k+last+1)
                        start = u
                    last = u
                emit(i+start, i+last+1, k+start, k+last+1)
                return
        if n * m <= min(8192, small) and max(n, m) <= 192:
            small -= n * m + 32
            for op, x, y, u, v in SequenceMatcher(None, a[i:j], b[k:l],
                                                  autojunk=False).get_opcodes():
                if op != "equal":
                    emit(i + x, i + y, k + u, k + v)
            return
        if anchors:
            pairs = _anchors(a, b, i, j, k, l)
            if pairs:
                for x, y in pairs:
                    if i != x or k != y:
                        gap(i, x, k, y)
                    i, k = x + 1, y + 1
                gap(i, j, k, l)
                return
        runs = _myers(a, b, i, j, k, l, budget)
        if runs is None:
            # Proving disjointness is cheap even when edit distance is huge.
            emit(i, j, k, l, not set(a[i:j]).isdisjoint(b[k:l]))
            return
        for x, y, length in runs:
            emit(i, x, k, y)
            i, k = x + length, y + length
        emit(i, j, k, l)

    gap(0, len(a), 0, len(b), True)
    return changes


def _valid_join(prev, following):
    return (not prev or not following or
            (prev.endswith(("\n", "\r")) and
             not (prev.endswith("\r") and following.startswith("\n"))))


def _splice(dst, i, j, source, k, l):
    """Validate physical line boundaries before creating a replacement."""
    prev = dst[i - 1] if i else ""
    after = dst[j] if j < len(dst) else ""
    if not _valid_join(prev, source[k] if k < l else after) or (
            k < l and not _valid_join(source[l - 1], after)):
        raise _Stop("Ambiguous line boundary (CR + LF or missing newline)")
    return "".join(source[k:l])


class _Merge:
    """Base-coordinate interval sweep. No conflict markers enter either input."""

    def __init__(self, base, a, b):
        edits = []
        for side, lines in enumerate((a, b)):
            for i, j, k, l, coarse in _diff(base, lines):
                if coarse:
                    raise _Stop("Unresolved large region; cannot auto-merge")
                edits.append((i, j, side, k, l))
        edits.sort()
        self.parts, self.conflicts = [], []
        outputs = ([], [])
        pos = index = 0

        def common(lines):
            if lines:
                self.parts.append(lines)
                for out in outputs:
                    out.extend(lines)

        def conflict(x, y, original):
            if len(self.conflicts) >= _MAX_HUNKS:
                raise _Stop("More than 20000 conflicts")
            self.parts.append(len(self.conflicts))
            self.conflicts.append((x, y, original))
            outputs[0].extend(x)
            outputs[1].extend(y)

        def aligned(x, y, original):
            # Resolve unilateral changes even when the opposite edit is
            # part of a longer, overlapping run of substitutions.
            start = 0
            for n, (ax, by, old) in enumerate(zip(x, y, original)):
                if ax != by and ax != old and by != old:
                    continue
                if start < n:
                    conflict(x[start:n], y[start:n], original[start:n])
                common((by if ax == old else ax,))
                start = n + 1
            if start < len(x):
                conflict(x[start:], y[start:], original[start:])

        while index < len(edits):
            start, end = edits[index][:2]
            group = [[], []]
            # An insertion touching a replacement is ambiguous, even at EOF.
            # Independent nonempty edits on adjacent lines stay independent.
            touches = start == end
            while index < len(edits):
                i, j, side, k, l = edits[index]
                if i > end or (i == end and i != j and not touches):
                    break
                if j > end:
                    end, touches = j, False
                elif i == j == end:
                    touches = True
                group[side].append((i, j, k, l))
                index += 1
            common(base[pos:start])
            variants = []
            original = base[start:end]
            for lines, delta in zip((a, b), group):
                result = []
                cursor = start
                for i, j, k, l in delta:
                    result.extend(base[cursor:i])
                    result.extend(lines[k:l])
                    cursor = j
                result.extend(base[cursor:end])
                variants.append(tuple(result))
            x, y = variants
            if x == y or x == original or y == original:
                common(y if x == original else x)
            elif all(j - i == l - k for side in group for i, j, k, l in side):
                aligned(x, y, original)
            else:
                conflict(x, y, original)
            pos = end
        common(base[pos:])
        self.views = tuple(map(tuple, outputs))
        for lines in self.views:
            _offsets(lines)
        self.ranges = []
        i = k = 0
        for part in self.parts:
            if isinstance(part, int):
                x, y, _ = self.conflicts[part]
                self.ranges.append((i, i + len(x), k, k + len(y), False))
                i += len(x)
                k += len(y)
            else:
                i += len(part)
                k += len(part)
        self.choices = {}

    def result(self):
        if len(self.choices) != len(self.conflicts):
            raise _Stop("Choose a, b or o for every conflict first")
        out = []
        for part in self.parts:
            if isinstance(part, int):
                part = self.conflicts[part][self.choices[part]]
            if out and part and not _valid_join(out[-1], part[0]):
                raise _Stop("Merge would join physical lines; edit manually")
            out.extend(part)
        _offsets(out)
        return tuple(out)

def _safe(s):
    # Keep filenames, text controls and bidi overrides out of the terminal.
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in s)


def _plain(s):
    return _safe(s.replace("\\", "\\\\")).replace('"', "\\x22").replace(
        "'", "\\x27").replace("#", "\\x23")


def _body(line):
    if line.endswith("\r\n"):
        return line[:-2], "CRLF"
    if line.endswith("\n"):
        return line[:-1], "LF"
    if line.endswith("\r"):
        return line[:-1], "CR"
    return line, "EOF"


def _slice(line, col):
    # Limit work even for multi-megabyte physical lines.
    if line is None:
        return "", ""
    length = len(line)
    _, ending = _body(line[-2:])
    length -= {"CRLF": 2, "CR": 1, "LF": 1, "EOF": 0}[ending]
    end = min(col + 256, length)
    return line[col:end], ending if end == length else "..."


def _inline(x, y):
    """Use native string faces for changed spans. Always show the delimiters."""
    from difflib import SequenceMatcher
    a, ae = x
    b, be = y
    lo, hi, left, right = _trim(a, b, 0, len(a), 0, len(b))
    aa, bb = [_plain(a[:lo])], [_plain(b[:left])]
    if (hi - lo) * (right - left) <= 4096:
        ops = SequenceMatcher(None, a[lo:hi], b[left:right], autojunk=False).get_opcodes()
    else:
        ops = [("replace", 0, hi - lo, 0, right - left)]
    for op, i, j, k, l in ops:
        for dest, piece in ((aa, a[lo+i:lo+j]), (bb, b[left+k:left+l])):
            value = _plain(piece)
            dest.append(value if op == "equal" else '"' + value + '"')
    for dest, tail, ending in ((aa, a[hi:], ae), (bb, b[right:], be)):
        dest.append(_plain(tail))
        if ending:
            dest.append(" " + (f'[{ending}]' if ae == be else f'"[{ending}]"'))
    return "".join(aa), "".join(bb)


class _Layout:
    """Run-length alignment. Window generation never expands hidden runs."""

    def __init__(self, lines, hunks, fold):
        from functools import lru_cache
        self.lines, self.hunks = lines, hunks
        self.starts, self.spans, self.at = [], [], []
        self.total = 0
        self.inline = lru_cache(maxsize=512)(_inline)
        a, b = lines
        self.equal = {h for h, (i, j, k, l, _) in enumerate(hunks)
                      if j - i == l - k and a[i:j] == b[k:l]}

        def add(i, j, k, l, tag):
            # Even after copying a deletion, the empty region must remain
            # selectable so that r a / r b can restore it.
            length = 1 if tag == -2 else max(j - i, l - k, int(tag >= 0))
            if length:
                self.starts.append(self.total)
                self.spans.append((i, j, k, l, tag))
                self.total += length

        def same(i, k, n):
            if fold and n > 7:
                add(i, i + 3, k, k + 3, -1)
                add(i + 3, i + n - 3, k + 3, k + n - 3, -2)
                add(i + n - 3, i + n, k + n - 3, k + n, -1)
            else:
                add(i, i + n, k, k + n, -1)

        x = y = 0
        for h, (i, j, k, l, _) in enumerate(hunks):
            same(x, y, i - x)
            self.at.append(self.total)
            add(i, j, k, l, h)
            x, y = j, l
        same(x, y, len(lines[0]) - x)

    def draw(self, top, col, current, choices, refine=True):
        from bisect import bisect_right
        a, b = self.lines
        out = ([], [])
        select = []
        for row in range(top, min(self.total, top + _PAGE)):
            t = bisect_right(self.starts, row) - 1
            i, j, k, l, h = self.spans[t]
            d = row - self.starts[t]
            if h == -2:
                for side in out:
                    side.append(f"# ... {j-i} unchanged lines (f)")
                continue
            x, y = i + d, k + d
            first = _slice(a[x] if x < j else None, col)
            second = _slice(b[y] if y < l else None, col)
            if h < 0:
                for side, num, (s, eol) in zip(out, (x, y), (first, second)):
                    side.append(f"# {num+1:4}  {_safe(s)} [{eol}]")
                continue
            active = h == current
            if active:
                select.append(row - top)
            flag = ">" if active else " "
            if self.hunks[h][4]:
                flag += "?"
            elif choices is not None:
                flag += "ABO"[choices[h]] if h in choices else "!"
            elif h in self.equal:
                flag += "="
            else:
                flag += "+" if i == j else "-" if k == l else "~"
            if refine:
                pair = self.inline(first, second)
            else:
                pair = [f"{_plain(text)} [{eol}]" for text, eol in (first, second)]
            for side, num, stop, string in zip(out, (x, y), (j, l), pair):
                side.append(f"{flag}{num+1:4}  {string}" if num < stop else flag + "   .")
        return out, select


def _scan(directory):
    import os
    import stat
    items = {}
    pending = [""]
    while pending:
        path = pending.pop()
        with os.scandir(os.path.join(directory, path)) as it:
            for entry in it:
                if len(items) >= 10_000:
                    raise _Stop("Directory exceeds 10000 entries")
                name = os.path.join(path, entry.name)
                try:
                    name.encode("utf-8")
                except UnicodeError:
                    raise _Stop("Non-UTF-8 filename") from None
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(name)
                    kind = "dir"
                elif stat.S_ISREG(info.st_mode):
                    kind = "file"
                else:
                    kind = "skip"
                items[name] = (kind, info.st_size)
    return items


def _different(p, q, size):
    import os
    import stat
    from contextlib import ExitStack
    with ExitStack() as stack:
        def reader(path):
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            stream = stack.enter_context(os.fdopen(fd, "rb"))
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                raise _Stop("Directory changed during scan")
            return stream

        a, b = reader(p), reader(q)
        left = size
        while left > 0:
            chunk = min(left, 65536)
            x, y = a.read(chunk), b.read(chunk)
            if len(x) != chunk or len(y) != chunk:
                raise _Stop("File changed during scan")
            if x != y:
                return True
            left -= chunk
    return False


def _directories(roots):
    """Byte comparison of regular files. Do not follow links or open devices."""
    import os
    a, b = map(_scan, roots)
    remaining = 256 << 20
    rows = []
    for name in sorted(a.keys() | b.keys()):
        x, y = a.get(name), b.get(name)
        if "skip" in (x and x[0], y and y[0]):
            status = "SKIP"
        elif x is None or y is None:
            status = "A only" if x else "B only"
        elif x[0] != y[0]:
            status = "TYPE"
        elif x[0] == "dir":
            continue
        elif x[1] != y[1]:
            status = "DIFF"
        elif x[1] > remaining:
            status = "LIMIT"
        else:
            remaining -= x[1]
            paths = [os.path.join(root, name) for root in roots]
            if not _different(*paths, x[1]):
                continue
            status = "DIFF"
        rows.append((status, name))
    return rows


class _Doc:
    def __init__(self, api):
        self.info = api.buffer
        if self.info["size"] > _MAX_BYTES:
            raise _Stop("Input exceeds 16 MiB")
        self.lines = _lines(api.get_text())
        self.offsets = _offsets(self.lines)

    def matches(self, info):
        return all(self.info[key] == info[key] for key in ("id", "path", "revision"))


def _select(api, ident):
    """Select by stable id. switch-to-buffer would silently create missing names."""
    current = api.buffer
    if current["id"] == ident:
        return current
    match = next((b for b in api.buffers() if b["id"] == ident), None)
    if match:
        api.run_command("switch-to-buffer", match["name"])
        current = api.buffer
        if current["id"] == ident:
            return current
    raise _Stop("Buffer was closed; quit and restart")


def _inventory(api):
    return {b["id"]: b for b in api.buffers()}


def _root(origin):
    import os
    return origin["directory"] or os.path.dirname(origin["path"]) or os.getcwd()


def _file(api, path):
    import os
    import stat
    # Match the editor's canonical parent + leaf for new files. A live
    # buffer may not yet exist on disk, or disk contents may have grown.
    # _Doc applies the size limit to the actual buffer in either case.
    parent, leaf = os.path.split(path)
    if leaf:
        if os.path.islink(path):
            canonical = os.path.realpath(path, strict=True)
        else:
            try:
                canonical = os.path.join(os.path.realpath(parent, strict=True), leaf)
            except FileNotFoundError:
                # cpymacs retains the absolute spelling until the parent exists.
                canonical = path
        if any(b["path"] == canonical for b in api.buffers()):
            return canonical
    info = os.stat(path)
    if not stat.S_ISREG(info.st_mode):
        raise _Stop("Expected an existing regular file")
    if info.st_size > _MAX_BYTES + 3:
        raise _Stop("File exceeds 16 MiB")
    return path


_HELP = (
    ("SPC n / DEL p  next / prev", "j         jump to number"),
    ("v / V     scroll 8 rows", "< / >     pan 12 characters"),
    ("C-n / C-p scroll one", "C-l or .  center current"),
    ("a         A -> B", "b         B -> A"),
    ("ra / rb   restore A or B", "wa / wb   save A or B"),
    ("u / U     undo / redo", "!         recompute"),
    ("##        ignore space/tab", "f         fold / unfold"),
    ("~         swap A and B", "|         toggle split"),
    ("*         fine differences", "h         toggle highlight"),
    ("TAB       select save side", "C-x C-s   save selected"),
    ("+ add   - delete   ~ edit", '? coarse   "..." changed'),
    ("3-way: a/b/o pick A/B/base", "m apply to B   t preview"),
    ("Directory: RET open pair", "d         back to list"),
    ("?         return", "q         close (no save)"),
)


class _Session:
    def __init__(self, api, command):
        self.api, self.command = api, command
        self.origin = api.buffer
        self.initial = _inventory(api)
        self.owned = {}
        self.rendered = {}
        self.visited = {}
        self.args = []
        self.split = self.help = self.preview = False
        self.ignore, self.fold = False, True
        self.refine = self.highlight = True
        self.directory = None
        self.docs, self.undo, self.redo = [], [], []
        self.layout = self.merge = None
        self.index = self.top = self.col = 0
        self.target = 1
        self.side_by_side = True
        self.generation = 0
        self.original = None
        self.stale = False
        self.closed = False
        self.ready = False

    def _new(self, key, mode):
        api = self.api
        names = {b["name"] for b in api.buffers()}
        n = 1
        while (name := f"*cd-{key}{n}*") in names:
            n += 1
        api.log(name, "")
        api.run_command("switch-to-buffer", name)
        self.owned[key] = api.buffer
        self.rendered.pop(key, None)
        api.set_mode(mode, "cpydiff", 1, "DIFF TYPE LIMIT SKIP")

    def _check(self, key):
        info = _select(self.api, self.owned[key]["id"])
        if (info["name"] != self.owned[key]["name"] or info["path"] or
                info["modified"] or info["revision"] != self.owned[key]["revision"] or
                info["mode"] not in (_DIR_VIEW, _VIEW) or not self.api.get_option("read_only")):
            raise _Stop("View changed outside cpydiff; quit with M-x ediff-quit")

    def _jump(self, value):
        try:
            if not (value.isascii() and value.isdecimal() and len(value) <= 8
                    and 1 <= int(value) <= self._count()):
                raise _Stop("Number outside range")
            self._left()
            self._step("jump", int(value))
            self.draw()
        except Exception as exc:
            self.api.status("Ediff | " + _safe(str(exc)[:500]))

    def _visit(self, values):
        api = self.api
        docs = []
        for value in values:
            if self.command == "ediff-buffers":
                info = next((b for b in self.initial.values() if b["name"] == value), None)
                if not info:
                    raise _Stop("No such existing buffer")
                _select(api, info["id"])
            else:
                path = _file(api, value)
                existing = _inventory(api)
                api.open_file(path)
                info = api.buffer
                if info["id"] not in existing and not info["modified"] and not info["revision"]:
                    self.visited[info["id"]] = info
            if api.buffer["id"] in [v["id"] for v in self.owned.values()]:
                raise _Stop("Cannot compare a view with itself")
            duplicate = next((doc for doc in docs if doc.matches(api.buffer)), None)
            docs.append(duplicate or _Doc(api))
        return docs

    def _split(self):
        api = self.api
        try:
            api.run_command("split-window-right" if self.side_by_side else "split-window-below")
        except RuntimeError:
            return
        api.run_command("other-window")
        try:
            if "B" in self.owned:
                self._check("B")
            else:
                self._new("B", _VIEW)
        except Exception as exc:
            api.run_command("delete-window")
            if isinstance(exc, RuntimeError) and "Buffer limit reached" in str(exc):
                return
            raise
        self.split = True
        api.run_command("other-window", count=-1)

    def start(self):
        import os
        if self.command != "ediff-buffers":
            # Resolve both arguments before visiting A can change the base.
            root = _root(self.origin)
            self.args = tuple(os.path.join(root, os.path.expanduser(p)) for p in self.args)
        if self.command == "ediff-directories":
            roots = tuple(os.path.realpath(p) for p in self.args)
            self.directory = (roots, _directories(roots), 0)
        else:
            self._build(self._visit(self.args))
        self._new("A", _DIR_VIEW if self.directory else _VIEW)
        if not self.directory:
            self._split()
        self.draw()
        self.ready = True

    def _build(self, docs, ignore=False, keep=False):
        merge = None
        if len(docs) == 3:
            if docs[0].info["id"] == docs[2].info["id"]:
                raise _Stop("The ancestor cannot also be the merge target")
            merge = _Merge(*(doc.lines for doc in docs))
            lines, hunks = merge.views, merge.ranges
            if keep and self.merge and all(old is new for old, new in zip(self.docs, docs)):
                merge.choices.update(self.merge.choices)
        else:
            lines = tuple(doc.lines for doc in docs)
            hunks = _diff(*(_keys(seq, ignore) for seq in lines))
        layout = _Layout(lines, hunks, self.fold)
        self.generation += 1
        self.original = (lines, hunks) if not merge else None
        self.layout, self.merge, self.docs = layout, merge, docs
        self.ignore, self.stale, self.preview = ignore, False, False
        self.index = min(self.index, max(len(hunks) - 1, 0))
        self.center()

    def _realign(self, docs, side, index):
        # A single native edit or its undo only changes one region. Keep
        # Ediff numbering and shift subsequent offsets on that side alone.
        delta = len(docs[side].lines) - len(self.docs[side].lines)
        hunks = list(self.layout.hunks)
        if delta:
            for h in range(index, len(hunks)):
                region = list(hunks[h])
                if h != index:
                    region[2 * side] += delta
                region[2 * side + 1] += delta
                hunks[h] = tuple(region)
        self.layout = _Layout(tuple(doc.lines for doc in docs), hunks, self.fold)
        self.docs, self.index, self.stale = docs, index, False
        self.center()

    def _reload(self, expected=None, region=None):
        docs = []
        for doc in self.docs:
            info = _select(self.api, doc.info["id"])
            docs.append(doc if doc.matches(info) else _Doc(self.api))
        changed = [i for i, (a, b) in enumerate(zip(self.docs, docs)) if a is not b]
        external = (bool(changed) if expected is None else
                    changed != [expected] or
                    docs[expected].info["revision"] != self.docs[expected].info["revision"] + 1)
        if external or (self.stale and expected is None):
            self.undo.clear()
            self.redo.clear()
        if not external and region and region[0] == self.generation:
            self._realign(docs, expected, region[1])
        else:
            self._build(docs, self.ignore, keep=not external)
        return external

    def _guard(self):
        if self.stale:
            raise _Stop("Stale comparison; press !")
        live = _inventory(self.api)
        for doc in self.docs:
            info = live.get(doc.info["id"])
            if not info:
                raise _Stop("Buffer was closed; quit and restart")
            if not doc.matches(info):
                self.stale = True
                raise _Stop("Source changed; press ! before editing")
            doc.info["modified"] = info["modified"]

    def _count(self):
        return len(self.layout.hunks) if self.docs else len(self.directory[1])

    def center(self):
        self.col = 0
        if self.docs and self.layout.at:
            self.top = max(0, self.layout.at[self.index] - 2)
        elif not self.docs:
            self.top = max(0, self.index - 2)
        else:
            self.top = 0

    def _return_to_view(self):
        _select(self.api, self.owned["A"]["id"])

    def _left(self):
        api = self.api
        if self.split and api.buffer["id"] == self.owned["B"]["id"]:
            api.run_command("other-window", count=-1)
        if api.buffer["id"] != self.owned["A"]["id"]:
            raise _Stop("Use M-x ediff-quit to close the previous session")
        if self.split:
            api.run_command("other-window")
            try:
                if api.buffer["id"] != self.owned["B"]["id"]:
                    raise _Stop("Window layout changed; M-x ediff-quit")
                self._check("B")
            finally:
                api.run_command("other-window", count=-1)
        self._check("A")

    def _render(self, key, header, rows, select):
        api = self.api
        self._check(key)
        text = "\n".join([header, *rows])
        old = self.owned[key]
        signature = (text, select, api.buffer["point"], api.buffer["mark_active"])
        if self.rendered.get(key) == signature:
            return
        api.log(old["name"], text)
        self.owned[key] = api.buffer
        if select:
            # Native selected faces retain lexical foregrounds in batch views.
            start = _size(header) + 1 + sum(_size(s) + 1 for s in rows[:select[0]])
            end = start + sum(_size(s) + 1 for s in rows[select[0]:select[-1]+1]) - 1
            api.point = end
            api.run_command("set-mark-command")
            api.point = start
        self.rendered[key] = (text, select, api.buffer["point"], api.buffer["mark_active"])

    def draw(self, note=""):
        self._left()
        api = self.api
        count = self._count()
        counter = f"{self.index+1 if count else 0}/{count}"
        if self.help:
            out = tuple(map(list, zip(*_HELP)))
            if not self.split:
                out = (list(("  ".join(row) for row in _HELP)),)
            headers, selected = ("Ediff | Keys", "Ediff | Keys"), []
            message = "Ediff | ? return, q close"
        elif not self.docs:
            roots, items, _ = self.directory
            rows = [f"{status:6}  {_safe(name[:1024])}"
                    for status, name in items[self.top:self.top + _PAGE]]
            header = f"Dirs {counter} | {_safe(roots[0])} <> {_safe(roots[1])}"
            out, headers = (rows or ["No differences"],), (header,)
            selected = [self.index - self.top] if count else []
            message = f"Ediff dirs {counter} | n/p j RET open r rescan q close"
        else:
            choices = self.merge.choices if self.merge else None
            out, selected = self.layout.draw(self.top, self.col, self.index, choices, self.refine)
            if not self.highlight:
                selected = []
            mode = "ignore SP/TAB" if self.ignore else "exact"
            if self.merge:
                unresolved = count - len(choices)
                mode = f"{unresolved} unresolved"
                if self.preview:
                    mode = "result"
                message = f"Merge {counter} {mode} | a/b/o choose t preview m apply to B"
                if not self.preview and self.index in choices:
                    message = f"Merge {counter} picked {'ABO'[choices[self.index]]} | {mode} | t preview m apply"
            else:
                if count and self.index in self.layout.equal:
                    mode = "identical block | ra/rb restore"
                message = f"Ediff {counter} {mode} | a A>B b B>A wa/wb save ? q"
                if count and self.layout.hunks[self.index][4]:
                    message = f"Ediff {counter} | coarse region, copying disabled"
            if not count and not self.merge:
                message = "Ediff 0/0 | identical (" + mode + ") | q close"
            headers = [f"{'AB'[i]} {counter} {'*' if doc.info['modified'] else '-'} "
                       + ("SAVE " if self.target == i and not self.merge else "")
                       + _safe(doc.info["name"][:256]) for i, doc in enumerate(self.docs[-2:])]
            if self.merge:
                headers = [f"{'AB'[i]} {counter} {mode} | " + _safe(doc.info["name"][:256])
                           for i, doc in enumerate(self.docs[-2:])]
            if not self.split:
                side = self.target
                headers, out = [headers[side]], [out[side]]
                message = "Single pane | TAB side, s split | " + message
            if self.col:
                message = f"col +{self.col} | " + message
        if self.split:
            api.run_command("other-window")
            try:
                self._render("B", headers[1], out[1], selected)
            finally:
                api.run_command("other-window", count=-1)
        self._render("A", headers[0], out[0], selected)
        api.status(_safe(note or message))


    def _replace(self, side, i, j, source, k, l):
        api = self.api
        doc = self.docs[-2 + side]
        start, end = doc.offsets[i], doc.offsets[j]
        replacement = _splice(doc.lines, i, j, source, k, l)
        if (doc.info["size"] - (end - start) + _size(replacement) > _MAX_BYTES or
                len(doc.lines) - (j - i) + (l - k) > _MAX_LINES):
            raise _Stop("Copy would exceed the document limit")
        _select(api, doc.info["id"])
        if api.get_option("read_only"):
            raise _Stop("Destination is read-only")
        if api.get_text(start, end) != "".join(doc.lines[i:j]):
            raise _Stop("Target does not match the comparison")
        self.stale = True
        api.replace(start, end, replacement)
        self.target = side
        self.undo.append((side, (self.generation, self.index)))
        self.redo.clear()

    def _apply(self):
        result = self.merge.result()
        self._guard()
        dst = self.docs[-1]
        i, j, k, l = _trim(dst.lines, result, 0, len(dst.lines), 0, len(result))
        if i == j and k == l:
            # B can already have unsaved edits. Finish staging and enable
            # normal saves without replacing text or consuming native undo.
            self._build(self.docs[-2:])
            self.target = 1
            self.undo.clear()
            self.redo.clear()
            return "Merge already matches B | A vs B | C-x C-s save B"
        # Reject an unrepresentable post-merge comparison before editing B.
        _diff(self.docs[-2].lines, result)
        self._replace(1, i, j, result, k, l)
        self.docs = self.docs[-2:]
        self.merge = None
        self.preview = False
        self.undo = [(1, None)]
        self.index = 0
        if self._reload(1):
            return "Applied to B; hook changed text. Review before saving."
        return "Merged into B (unsaved) | A vs B | u undo | C-x C-s save B"

    def _choose(self, action):
        self._guard()
        if not self._count():
            raise _Stop("No difference selected")
        if self.preview:
            raise _Stop("Press t to leave preview")
        start = self.layout.at[self.index]
        i, j, k, l, coarse = self.layout.hunks[self.index]
        if not start - 2 <= self.top < start + max(1, j-i, l-k):
            raise _Stop("Press . to return to the selected block first")
        if coarse:
            raise _Stop("Coarse region; edit manually")
        if self.merge:
            if action not in ("a", "b", "o"):
                raise _Stop("Choose a, b or o in a merge")
            choices = self.merge.choices
            value = "abo".index(action)
            previous = choices.get(self.index)
            if value != previous:
                self.undo.append((self.index, previous, value))
                self.redo.clear()
                choices[self.index] = value
            return f"Conflict {self.index+1}: chose {('A','B','base')[value]} | n next, m apply"
        if action == "o":
            raise _Stop("Base is available in 3-way merge only")
        if action in ("ra", "rb"):
            side = int(action == "rb")
            lines, hunks = self.original
            source = lines[side]
            x, y = hunks[self.index][2 * side:2 * side + 2]
        else:
            side = int(action == "a")
            source = self.docs[1-side].lines
            x, y = (i, j) if side else (k, l)
        start, end = (k, l) if side else (i, j)
        if self.docs[side].lines[start:end] == source[x:y]:
            return "Region already matches"
        self._replace(side, start, end, source, x, y)
        if self._reload(side, (self.generation, self.index)):
            return "A hook changed the result. Review the buffer before saving."

    def _history(self, redo):
        source, dest = (self.redo, self.undo) if redo else (self.undo, self.redo)
        if not source:
            raise _Stop("No cpydiff " + ("redo" if redo else "undo"))
        self._guard()
        entry = source[-1]
        if self.merge:
            if self.preview:
                raise _Stop("Press t to leave preview")
            index, old, new = entry
            self.index = index
            value = new if redo else old
            if value is None:
                self.merge.choices.pop(index, None)
            else:
                self.merge.choices[index] = value
            self.center()
        else:
            side, region = entry
            doc = self.docs[side]
            _select(self.api, doc.info["id"])
            if self.api.get_option("read_only"):
                raise _Stop("Destination is read-only")
            self.stale = True
            self.api.run_command("redo" if redo else "undo")
            self.target = side
            if self._reload(side, region):
                return "Hook changed the result; session history reset"
        dest.append(source.pop())

    def _save(self, side):
        if not self.docs or self.merge:
            raise _Stop("Apply a merge or open a file pair first")
        self._guard()
        doc = self.docs[side]
        info = _select(self.api, doc.info["id"])
        if not info["path"]:
            raise _Stop("Unnamed buffer; quit and use C-x C-w in that buffer")
        if not info["modified"]:
            return "Selected buffer is unchanged"
        self.api.save_file()
        # A refused side-specific save must not silently redirect C-x C-s
        # while the old target is still shown in the view.
        self.target = side
        saved = self.api.buffer
        if doc.matches(saved):
            doc.info = saved
        else:
            self._reload()
        if saved["modified"]:
            return f"Saved {'AB'[self.target]} | after_save hook edits remain unsaved"
        return f"Saved {'AB'[self.target]} | " + info["path"]

    def _open_pair(self):
        import os
        roots, rows, _ = self.directory
        if not rows or rows[self.index][0] != "DIFF":
            raise _Stop("Select a DIFF entry with two regular files")
        name = rows[self.index][1]
        paths = [os.path.join(root, name) for root in roots]
        if any(os.path.realpath(path) != os.path.join(os.path.realpath(root), name)
               for root, path in zip(roots, paths)):
            raise _Stop("Link or directory changed; rescan")
        try:
            self._build(self._visit(paths))
        except Exception:
            self._return_to_view()
            self._release()
            raise
        self.directory = roots, rows, self.index
        self.index = 0
        self.center()
        self._return_to_view()
        self.api.set_mode(_VIEW, "cpydiff", 1)
        self._split()

    def _back(self):
        if not self.directory or not self.docs:
            raise _Stop("No parent directory comparison")
        if self.split:
            self.api.run_command("other-window")
            self.api.run_command("delete-window")
            self.split = False
        if "B" in self.owned:
            self._drop("B")
            self.rendered.pop("B", None)
        self.api.set_mode(_DIR_VIEW, "cpydiff", 1, "DIFF TYPE LIMIT SKIP")
        self.docs, self.layout, self.original = [], None, None
        self.undo.clear()
        self.redo.clear()
        self.ignore, self.target = False, 1
        self.index = self.directory[2]
        self.center()
        self._release()

    def _step(self, key, count):
        if key == "?" or self.help:
            self.help = not self.help
            return
        if key in ("n", "p", "jump"):
            if self.preview:
                raise _Stop("Press t to leave preview")
            limit = self._count()
            if not limit:
                raise _Stop("No differences")
            value = count - 1 if key == "jump" else self.index + (count if key == "n" else -count)
            self.index = min(max(0, value), limit - 1)
            self.center()
        elif key == ".":
            self.center()
        elif key in ("v", "V", "up", "down"):
            delta = {"v": 8, "V": -8, "up": -1, "down": 1}[key] * count
            if self.docs:
                self.top = max(0, min(self.layout.total - 1, self.top + delta))
            else:
                self.index = max(0, min(self._count() - 1, self.index + delta))
                self.center()
        elif key in ("save", "wa", "wb"):
            return self._save(self.target if key == "save" else int(key == "wb"))
        elif not self.docs:
            if key == "enter":
                self._open_pair()
            elif key in ("r", "!"):
                roots = self.directory[0]
                self.directory = (roots, _directories(roots), 0)
                self.index = 0
                self.center()
            else:
                raise _Stop("Directory: n p j RET r ? q")
        elif key in ("<", ">"):
            self.col = max(0, min(_MAX_BYTES, self.col + count * (12 if key == ">" else -12)))
        elif key in ("r", "!"):
            if self._reload():
                return "Refreshed from current buffers; session history reset"
        elif key == "tab":
            self.target ^= 1
        elif key == "s":
            if not self.split:
                self._split()
        elif key == "|":
            if self.split:
                self.api.run_command("other-window")
                self.api.run_command("delete-window")
                self.split = False
            self.side_by_side = not self.side_by_side
            self._split()
            if not self.split:
                self.side_by_side = not self.side_by_side
                self._split()
                return "Not enough room for that split"
        elif key == "~" and not self.merge:
            self._guard()

            def swapped(hunks):
                return [(k, l, i, j, coarse) for i, j, k, l, coarse in hunks]

            self.layout = _Layout(self.layout.lines[::-1], swapped(self.layout.hunks), self.fold)
            lines, hunks = self.original
            self.original = (lines[::-1], swapped(hunks))
            self.docs.reverse()
            self.target ^= 1
            for history in (self.undo, self.redo):
                history[:] = [(1-side, region) for side, region in history]
            self.center()
        elif key == "d":
            self._back()
        elif key == "*":
            self.refine = not self.refine
        elif key == "h":
            self.highlight = not self.highlight
        elif key == "f":
            self.fold = not self.fold
            self.layout = _Layout(self.layout.lines, self.layout.hunks, self.fold)
            self.center()
        elif key == "w" and not self.merge:
            self._guard()
            self._build(self.docs, not self.ignore)
        elif key in ("a", "b", "o", "ra", "rb"):
            return self._choose(key)
        elif key in ("u", "U"):
            return self._history(key == "U")
        elif key == "m" and self.merge:
            return self._apply()
        elif key == "t" and self.merge:
            self._guard()
            if self.preview:
                self.layout = _Layout(self.merge.views, self.merge.ranges, self.fold)
            else:
                result = self.merge.result()
                self.layout = _Layout((result, result), [], False)
            self.preview = not self.preview
            self.center()
        else:
            raise _Stop("Not available here; ? for keys")

    def action(self, key):
        api = self.api
        if key in ("quit", "q"):
            self.close()
            return
        self._left()
        if key == "j" and not self.help:
            if not self._count() or self.preview:
                raise _Stop("No selectable difference")
            if api.argument_count == 1:
                api.prompt(f"Jump to number (1-{self._count()}): ", self._jump)
                return
            key = "jump"
        try:
            note = self._step(key, api.argument_count)
        finally:
            self._return_to_view()
        self.draw(note)

    def _drop(self, key):
        """Delete only our clean, unrenamed, fileless diagnostic buffers."""
        api = self.api
        old = self.owned.pop(key)
        info = _inventory(api).get(old["id"])
        if (info and info["name"] == old["name"] and not info["path"] and
                not info["modified"] and info["revision"] == old["revision"]):
            api.run_command("kill-buffer", info["name"])
        elif info and info["mode"] in (_DIR_VIEW, _VIEW):
            # Someone edited or saved the view. Keep it and its undo log,
            # but release the session keymap to make ordinary typing possible.
            original = api.buffer["id"]
            try:
                _select(api, info["id"])
                api.run_command("normal-mode")
            finally:
                _select(api, original)

    def _release(self):
        api = self.api
        existing = _inventory(api)
        for ident, old in self.visited.items():
            info = existing.get(ident)
            if (info and not info["modified"] and info["revision"] == 0 and
                    info["path"] == old["path"] and info["name"] == old["name"]):
                api.run_command("kill-buffer", info["name"])
        self.visited.clear()

    def close(self):
        if self.closed:
            return
        self.closed = True
        api = self.api
        warnings = []
        wanted = self.owned.get("A", {}).get("id")
        right = self.owned.get("B", {}).get("id")
        found = False
        # There is no public pane inventory. Find our pane in display order.
        if wanted:
            for _ in range(api.buffer["window_count"]):
                if api.buffer["id"] == wanted:
                    found = True
                    break
                api.run_command("other-window")
        if found and self.split:
            api.run_command("other-window")
            if api.buffer["id"] == right:
                api.run_command("delete-window")
            else:
                api.run_command("other-window", count=-1)
                warnings.append("changed layout retained")
        if found or not self.ready:
            try:
                info = _select(api, self.origin["id"])
                if info["revision"] == self.origin["revision"]:
                    api.point = self.origin["point"]
            except _Stop:
                warnings.append("original buffer closed")
        for key in list(self.owned):
            self._drop(key)
        self._release()
        api.status("Ediff closed" + (" | " + ", ".join(warnings) if warnings else ""))


_KEYS = {key: key for key in "npabjvVuU!q?f<>.omtds|~*h"}
_KEYS.update({" ": "n", "DEL": "p", "<delete>": "p", "<backspace>": "p",
              "C-l": ".", "^": "V", "r a": "ra", "r b": "rb",
              "w a": "wa", "w b": "wb", "# #": "w", "W": "w",
              "RET": "enter", "TAB": "tab", "C-x C-s": "save", "C-n": "down",
              "C-p": "up", "<down>": "down", "<up>": "up", "C-v": "v",
              "M-v": "V", "<next>": "v", "<prior>": "V", "C-/": "u",
              "C-_": "u", "C-x u": "u", "C-?": "U", "ESC": "q"})
_DIR_KEYS = {key: action for key, action in _KEYS.items()
             if action in ("n", "p", "j", ".", "v", "V", "up", "down", "enter", "?", "q")}
_DIR_KEYS.update({"r": "!", "g": "!"})


class _Controller:
    session = None
    bound = busy = False

    def _bind(self, api):
        if self.bound:
            return
        for mode, keys in ((_VIEW, _KEYS), (_DIR_VIEW, _DIR_KEYS)):
            for token, action in keys.items():
                name = "cpydiff-key-" + str(ord(action) if len(action) == 1 else action)
                api.add_command(name, lambda ed, k=action: self.call(ed, k))
                api.bind_key(token, name, mode=mode)
        self.bound = True

    def _ask(self, api, cmd, values=()):
        # No session or temporary buffers exist yet. Dropping the callback
        # on C-g discards even a partially answered sequence of prompts.
        import os
        title = _TITLES[cmd][len(values)]
        origin = api.buffer
        buffers = [origin, *(b for b in api.buffers() if b["id"] != origin["id"])]
        kind = {"ediff-directories": "directory", "ediff-buffers": "buffer"}.get(cmd, "file")
        field = "name" if kind == "buffer" else "path"
        default = next((b[field] for b in buffers if b[field] and b[field] not in values), "")
        if kind == "directory":
            default = ""
        root = _root(origin)
        initial = "" if kind == "buffer" else os.path.join(root, "")
        shown = os.path.basename(default) if kind == "file" and os.path.dirname(default) == root else default
        if len(shown) > 64:
            shown = "…" + shown[-63:]
        label = title + (f" (default {_safe(shown)})" if default else "") + ": "

        def accept(value):
            try:
                if not value or (kind == "file" and value == initial and default):
                    value = default
                if not value:
                    raise _Stop("Enter a value or press C-g")
                if kind == "buffer":
                    if not any(b["name"] == value for b in api.buffers()):
                        raise _Stop("No such existing buffer")
                else:
                    value = os.path.join(root, os.path.expanduser(value))
                    if kind == "file":
                        _file(api, value)
                    elif not os.path.isdir(value):
                        raise _Stop("Not a directory")
            except (OSError, ValueError, _Stop) as exc:
                self._ask(api, cmd, values)
                api.status("Ediff | " + _safe(str(exc)[:500]))
                return
            answers = values + (value,)
            if len(answers) < len(_TITLES[cmd]):
                self._ask(api, cmd, answers)
            else:
                self.call(api, cmd, answers)

        api.prompt(label, accept, initial, kind=kind)

    def call(self, api, cmd, answers=None):
        if self.busy:
            api.status("Ediff is busy")
            return
        self.busy = True
        try:
            if cmd in _TITLES:
                if self.session:
                    raise _Stop("Already comparing; use M-x ediff-quit first")
                self._bind(api)
                if answers is None:
                    if api.argument is None:
                        self._ask(api, cmd)
                        return
                    import json
                    values = json.loads(api.argument)
                    if not (isinstance(values, list) and len(values) == len(_TITLES[cmd])
                            and all(isinstance(s, str) and s and "\0" not in s for s in values)):
                        raise _Stop("Expected a JSON array of names or paths")
                    answers = values
                session = self.session = _Session(api, cmd)
                session.args = answers
                session.start()
            elif self.session:
                self.session.action(cmd)
            else:
                api.status("No active Ediff session")
        except Exception as exc:
            session = self.session
            if session and not session.closed and not session.ready:
                try:
                    session.close()
                except Exception:
                    pass
            api.status("Ediff | " + _safe(str(exc)[:500]))
        finally:
            if self.session and self.session.closed:
                self.session = None
            self.busy = False


def install(api):
    """Only commands are registered at startup. No edit hooks or global keys."""
    # An existing init.py may still explicitly load the bundled plugin.
    if getattr(api, "_cpydiff_installed", False):
        return
    controller = _Controller()
    for name in (*_TITLES, "ediff-quit"):
        action = "quit" if name == "ediff-quit" else name
        api.add_command(name, lambda ed, cmd=action: controller.call(ed, cmd))
    api._cpydiff_installed = True

