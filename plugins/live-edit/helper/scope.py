"""Plan 5 step 14, the leftover fixes: what a plain name in a view's code is, read from the file itself.

SourceKit-LSP can't place a name in an app target without a build server (G9), so a caller's argument `model` in the
app stopped with "Names in the app can't be edited" (51 follows in the step 14 census), whatever `model` was. Read by
syntax instead, the name is one of: a stored property of the type around it (followed on when that type is a view), a
local (`let`, `if let`, `case .x(let …)`, `for … in`), a closure's parameter, or a function's parameter. The nearest
declaration in an enclosing scope wins, as in Swift.

The same reading finds a view built into a local (`let activity = ActivityRow(…)`, then `activity` in the body), which
the tag chain names `activity`: the call it was built from is where its arguments are.

Text-level, like `names.owner` and `inits`: string literals and `//` comments are blanked before braces are counted.
Anything it can't read is None, and the callers keep their old answer.
"""
from __future__ import annotations

import re
from pathlib import Path

TYPE_OPEN = re.compile(r"\b(struct|class|enum|actor|extension)\s+([\w.]+)")
MODIFIERS = r"(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|fileprivate|internal|package|static|class|lazy|weak|" \
            r"unowned|nonisolated|override|final)(?:\(set\))?\s+)*"
FUNC_OPEN = re.compile(r"(?:\bfunc\s+[\w`]+\s*(?:<[^>]*>)?|\binit[?!]?\s*(?:<[^>]*>)?|\bsubscript\s*(?:<[^>]*>)?)\s*$")


def blank(line: str) -> str:
    """The line with its string literals and `//` comment turned into spaces, so their braces don't count."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c == '"':
            j = i + 1
            while j < n and line[j] != '"':
                j += 2 if line[j] == "\\" else 1
            out.append(" " * (min(j, n - 1) - i + 1))
            i = j + 1
            continue
        if line.startswith("//", i):
            out.append(" " * (n - i))
            break
        out.append(c)
        i += 1
    return "".join(out)[:n]


def char_col(line: str, col: int) -> int:
    """0-based character index of a 1-based UTF-8 column."""
    return len(line.encode("utf-8")[: max(col - 1, 0)].decode("utf-8", errors="ignore"))


def utf8_col(line: str, index: int) -> int:
    return len(line[:index].encode("utf-8")) + 1


def _decl_patterns(name: str) -> list[tuple[str, re.Pattern]]:
    n = re.escape(name)
    return [
        ("closure", re.compile(r"\{\s*(?:\[[^\]]*\]\s*)?\(?\s*(?:[\w$]+\s*(?::[^,)]*)?,\s*)*" + n
                               + r"\s*(?::[^,)]*)?(?:,\s*[\w$]+\s*(?::[^,)]*)?)*\s*\)?\s*(?:->\s*[^{]*?)?\bin\b")),
        ("for", re.compile(r"\bfor\s+(?:case\s+)?(?:let\s+|var\s+)?\(?(?:\w+\s*,\s*)*" + n + r"\b[^{]*\bin\b")),
        ("binding", re.compile(r"\b(?:let|var)\s+\(?(?:\w+\s*,\s*)*" + n + r"\b(?!\s*\()")),
        ("param", re.compile(r"(?:^|[(,]\s*|^\s*)(?:[\w`]+\s+)?" + n + r"\s*:(?!:)")),
    ]


def _in_parameter_list(text: list[str], idx: int, pos: int) -> bool:
    """Whether (idx, pos) is inside the parameter list of a `func`, `init` or `subscript` (which may span lines)."""
    depth = 0
    i, p = idx, pos
    while i >= 0 and idx - i < 40:
        line = text[i]
        for k in range(p - 1, -1, -1):
            ch = line[k]
            if ch in ")]":
                depth += 1
            elif ch in "([":
                if depth == 0:
                    return ch == "(" and bool(FUNC_OPEN.search(line[:k]))
                depth -= 1
            elif ch in "{}":
                return False
        i -= 1
        p = len(text[i]) if i >= 0 else 0
    return False


def function_parameter(lines: list[str], line: int, name: str) -> bool:
    """Whether `name` on `line` (1-based) is declared as a parameter of a function, init or subscript there: a
    `func tile(for item: Item)`, or a line inside a parameter list such as `symbol: String, title: String, …`."""
    if not 0 < line <= len(lines):
        return False
    text = [blank(x) for x in lines[max(0, line - 41):line]]
    idx = len(text) - 1
    for m in re.finditer(r"(?:[\w`]+\s+)?\b" + re.escape(name) + r"\s*:(?!:)", text[idx]):
        if _in_parameter_list(text, idx, m.start()):
            return True
    return False


def declaration(lines: list[str], line: int, col: int, name: str) -> dict | None:
    """The declaration of the plain name used at line:col (1-based, UTF-8 column): {"line", "column", "kind",
    "declaration", "owner", "ownerKind"}, kind one of "stored", "local", "closure", "param"; None when it isn't declared in
    this file (a global, another file's static, a member of `self`'s supertype)."""
    if not 0 < line <= len(lines):
        return None
    text = [blank(x) for x in lines]
    pats = _decl_patterns(name)
    d = 0  # read backwards: `}` opens a scope we're outside of, `{` closes one we're inside
    type_line = None
    for i in range(line - 1, -1, -1):
        t = text[i]
        end = char_col(lines[i], col) if i == line - 1 else len(t)
        # Declarations on this line are visible when the scope they're in is still open at the use: walk the line from the
        # right, keeping each brace's effect, and test a match where it starts.
        depth_at = {}
        dd = d
        for k in range(end - 1, -1, -1):
            ch = t[k]
            if ch == "}":
                dd += 1
            elif ch == "{":
                dd -= 1
            depth_at[k] = dd
        best = None
        for kind, pat in pats:
            for m in pat.finditer(t[:end]):
                # A closure's `{` opens the parameter's own scope, so only what follows it counts.
                level = depth_at.get(m.start() + 1 if kind == "closure" else m.start(), dd)
                if level > 0:
                    continue
                spots = [x.start() for x in re.finditer(r"\b" + re.escape(name) + r"\b", m.group(0))]
                if not spots:
                    continue
                at = m.start() + (spots[0] if kind == "param" else spots[-1])
                if kind == "param" and not _in_parameter_list(text, i, at):
                    continue
                if best is None or at > best[1]:
                    best = (kind, at)
        if best is not None:
            kind, at = best
            out = {"line": i + 1, "column": utf8_col(lines[i], at), "declaration": lines[i].strip()[:160]}
            if kind == "binding":
                owner_line = _owner_line(text, i)
                if owner_line is not None:
                    m = TYPE_OPEN.search(text[owner_line])
                    out.update(kind="stored", owner=m.group(2).split(".")[-1], ownerKind=m.group(1))
                else:
                    out["kind"] = "local"
            else:
                out["kind"] = {"closure": "closure", "for": "local", "param": "param"}[kind]
            return out
        d = dd
        if d < 0 and type_line is None and TYPE_OPEN.search(t) and "{" in t:
            type_line = i
            break  # a type's own members, declared anywhere in it, are read below
    if type_line is None:
        return None
    return _member(lines, text, type_line, name)


def _owner_line(text: list[str], i: int) -> int | None:
    """The line opening the type whose body holds line `i` directly (depth 1), or None when `i` is in a function,
    closure or accessor."""
    d = 0
    for k in range(i - 1, -1, -1):
        d += text[k].count("}") - text[k].count("{")
        if d < 0:
            return k if TYPE_OPEN.search(text[k]) else None
    return None


def _member(lines: list[str], text: list[str], open_line: int, name: str) -> dict | None:
    m = TYPE_OPEN.search(text[open_line])
    pat = re.compile(r"^\s*" + MODIFIERS + r"(?:let|var)\s+" + re.escape(name) + r"\b")
    depth = 0
    for i in range(open_line, len(text)):
        before = depth
        depth += text[i].count("{") - text[i].count("}")
        if i > open_line and before == 1 and pat.match(text[i]):
            return {"line": i + 1, "column": utf8_col(lines[i], text[i].find(name, text[i].find("let") if "let " in
                                                                             text[i] else text[i].find("var"))),
                    "declaration": lines[i].strip()[:160], "kind": "stored", "owner": m.group(2).split(".")[-1],
                    "ownerKind": m.group(1)}
        if i > open_line and depth <= 0:
            break
    return None


def classify(root: Path, real: Path, line: int, col: int, name: str) -> dict | None:
    """A `Names.classify`-shaped answer for a plain name, by syntax: kind "other" with where it is declared, or None."""
    try:
        lines = real.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        return None
    d = declaration(lines, line, col, name)
    if d is None:
        return None
    if d["kind"] == "stored" and re.search(r"\bstatic\s+(let|var)\b", d["declaration"]):
        return None  # a static member: a token or a constant, which needs the index (the app-target line stays)
    try:
        rel = str(real.relative_to(root))
    except ValueError:
        rel = str(real)
    return {"kind": "other", "definedIn": rel, "line": d["line"], "declaration": d["declaration"][:120], "by": "syntax",
            "scope": d["kind"], "owner": d.get("owner")}


def local_view(lines: list[str], line: int, col: int, name: str, owner: str) -> tuple[int, int] | None:
    """A view built into a local: the tag at line:col is the plain name `name`, declared `let name = <owner>(…)` in scope.
    Returns the 1-based line and UTF-8 column of that `<owner>(` call, or None."""
    if not re.fullmatch(r"[a-z_]\w*", name):
        return None
    d = declaration(lines, line, col, name)
    if d is None or d["kind"] != "local":
        return None
    i = d["line"] - 1
    m = re.search(r"\b(?:let|var)\s+" + re.escape(name) + r"\s*(?::[^=]+)?=\s*", lines[i])
    if not m:
        return None
    rest = lines[i][m.end():]
    call = re.match(r"(?:[\w]+\.)*" + re.escape(owner) + r"\b\s*(?:<[^>]*>)?\s*[({]", rest)
    if not call:
        return None
    return d["line"], utf8_col(lines[i], m.end())
