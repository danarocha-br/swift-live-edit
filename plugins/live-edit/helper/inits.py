"""Plan 5 step 14, the init cache: how a view's own init sets a stored property, so following can go through it.

a large app's components are public, so each declares its own `init`; without this, every follow through one stopped with
"made through its own init" (46% of the step 14 census). For each `init` of the owner type (in the file that declares
the property) this reads its parameters (external label, internal name, default, whether it is a closure) and what its
body assigns to each stored property. A call is matched to an init by its argument labels; when several inits fit, the
references of each init decide (SourceKit-LSP), as the plan says. Cached per type, dropped when the file changes.

Text-level, like `names.owner`: one type per declaration, inits in the type's own body (an `init` in an extension of the
type in the same file counts too). Anything it can't read is "not understood", and following then stops as before.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Param:
    label: str | None  # the external label; None for `_`
    name: str  # the internal name
    has_default: bool
    closure: bool  # a function type: may be passed as a trailing closure, which the generator's leaves leave out


@dataclass
class Init:
    line: int  # 1-based, the line of `init`
    column: int  # 1-based UTF-8 column of `init`
    params: list[Param]
    sets: dict[str, str] = field(default_factory=dict)  # stored property -> the assigned expression, as written
    delegate: list[tuple[str | None, str]] | None = None  # `self.init(title: t, …)`: its (label, expression) arguments


_CACHE: dict[tuple[str, str], tuple[int, list[Init] | None]] = {}


def _match(text: str, i: int, open_: str, close: str) -> int:
    """Index of the bracket closing the one at `i`, skipping string literals; -1 if unbalanced."""
    depth, j, n = 0, i, len(text)
    while j < n:
        c = text[j]
        if c == '"':
            j += 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
        elif c == "/" and text.startswith("//", j):
            j = text.find("\n", j)
            if j < 0:
                return -1
        elif c == open_:
            depth += 1
        elif c == close:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _split_top(s: str) -> list[str]:
    """`a: Int, b: (Int, Int) -> Void = { _, _ in }` -> the two parameters (commas inside brackets kept)."""
    out, depth, cur = [], 0, []
    pairs = {"(": ")", "[": "]", "{": "}", "<": ">"}
    for c in s:
        if c in pairs:
            depth += 1
        elif c in pairs.values() and depth > 0:
            depth -= 1
        if c == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
    if "".join(cur).strip():
        out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def parse_param(p: str) -> Param | None:
    p = re.sub(r"//[^\n]*", "", p).strip()
    m = re.match(r"^(?:(\w+)\s+)?(\w+)\s*:\s*(.*)$", p, re.S)
    if not m:
        return None
    ext, name, rest = m.group(1), m.group(2), m.group(3)
    label = name if ext is None else (None if ext == "_" else ext)
    # The default: a top-level `=` in the type part.
    depth, eq = 0, -1
    for k, c in enumerate(rest):
        if c in "([{<":
            depth += 1
        elif c in ")]}>" and depth > 0 and not (c == ">" and k > 0 and rest[k - 1] == "-"):
            depth -= 1
        elif c == "=" and depth == 0 and rest[k - 1:k + 1] != "->" and rest[k:k + 2] != "==":
            eq = k
            break
    type_part = rest if eq < 0 else rest[:eq]
    return Param(label=label, name=name, has_default=eq >= 0, closure="->" in type_part)


def parse_inits(text: str, owner: str) -> list[Init] | None:
    """Every `init` declared in `owner`'s body or in an extension of `owner` in this text; None when the type isn't here."""
    bodies = []
    for m in re.finditer(r"\b(struct|class|enum|extension)\s+([\w.]+)\b[^{]*\{", text):
        if m.group(2).split(".")[-1] != owner:
            continue
        start = m.end() - 1
        end = _match(text, start, "{", "}")
        if end > 0:
            bodies.append((start, end))
    if not bodies:
        return None
    out: list[Init] = []
    for start, end in bodies:
        depth_at = _depths(text, start, end)
        for m in re.finditer(r"\binit\s*[?!]?\s*(?:<[^>]*>\s*)?\(", text[start:end]):
            i = start + m.start()
            if depth_at.get(i) != 1:
                continue  # an init of a nested type, or inside a member
            po = start + m.end() - 1
            pc = _match(text, po, "(", ")")
            if pc < 0:
                continue
            params = [parse_param(p) for p in _split_top(text[po + 1:pc])]
            if any(p is None for p in params):
                continue
            bo = text.find("{", pc)
            be = _match(text, bo, "{", "}") if bo >= 0 else -1
            body = text[bo + 1:be] if be > 0 else ""
            line = text.count("\n", 0, i) + 1
            col = len(text[text.rfind("\n", 0, i) + 1:i].encode("utf-8")) + 1
            out.append(Init(line=line, column=col, params=params, sets=_assignments(body), delegate=_delegate(body)))
    return out


def _depths(text: str, start: int, end: int) -> dict[int, int]:
    """The brace depth at each `init` keyword between start and end, 1 being the type's own body."""
    out, depth, j = {}, 0, start
    while j < end:
        c = text[j]
        if c == '"':
            j += 1
            while j < end and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif text.startswith("init", j) and (j == 0 or not (text[j - 1].isalnum() or text[j - 1] in "_.")):
            out[j] = depth
        j += 1
    return out


def _assignments(body: str) -> dict[str, str]:
    """`self.title = title` and `title = title` at the init's top level -> {"title": "title"}; `_count = State(…)` ->
    {"count": "State(…)"}. The last assignment wins."""
    out: dict[str, str] = {}
    depth = 0
    for line in body.split("\n"):
        if depth == 0:
            m = re.match(r"^\s*(?:self\.)?(_?)(\w+)\s*=\s*(?!=)(.+?)\s*;?\s*$", line)
            if m and m.group(2) not in ("let", "var"):
                out[m.group(2)] = m.group(3).strip()
        depth += line.count("{") - line.count("}")
        depth = max(depth, 0)
    return out


def _delegate(body: str) -> list[tuple[str | None, str]] | None:
    """The arguments of a top-level `self.init(…)` in an init's body, as (label, expression); None when there is none."""
    depth = 0
    j = 0
    while j < len(body):
        c = body[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif depth == 0 and body.startswith("self.init", j):
            k = j + len("self.init")
            while k < len(body) and body[k] in " \t":
                k += 1
            if k < len(body) and body[k] == "(":
                e = _match(body, k, "(", ")")
                if e < 0:
                    return None
                out = []
                for a in _split_top(body[k + 1:e]):
                    m = re.match(r"^(\w+)\s*:(?!:)\s*(.+)$", a, re.S)
                    out.append((m.group(1), m.group(2).strip()) if m else (None, a.strip()))
                return out
        j += 1
    return None


_WRAPPED = re.compile(r"^\w+(?:<[^>]*>)?\(\s*(?:initialValue|wrappedValue)\s*:\s*(\w+)\s*\)$")


def source(inits: list[Init], init: Init, name: str, depth: int = 0) -> tuple[Param | None, str]:
    """Which of `init`'s parameters becomes the stored property `name`: (param, "") or (None, why), why being "unset" (the
    property keeps its own default), "expr" (worked out from the arguments) or "unknown" (can't tell). Follows a
    `self.init(…)` hand-on to the init it calls (plan 5 step 14 re-run, `OptionsRow`)."""
    expr = init.sets.get(name)
    if expr is not None:
        m = _WRAPPED.match(expr)
        pname = m.group(1) if m else expr
        p = next((q for q in init.params if q.name == pname), None)
        return (p, "") if p is not None else (None, "expr")
    if init.delegate is None:
        return None, "unset"
    if depth >= 4:
        return None, "unknown"
    slots = [(i, lab) for i, (lab, _) in enumerate(init.delegate)]
    targets = [(t, a) for t in inits if t is not init and (a := align(t, slots)) is not None]
    if len(targets) != 1:
        return None, "unknown"
    target, alignment = targets[0]
    tp, why = source(inits, target, name, depth + 1)
    if tp is None:
        return None, why
    if tp.name not in alignment:
        return None, "unset" if tp.has_default else "unknown"
    passed = init.delegate[alignment[tp.name]][1]
    m = _WRAPPED.match(passed)
    pname = m.group(1) if m else passed
    p = next((q for q in init.params if q.name == pname), None)
    return (p, "") if p is not None else (None, "expr")


def inits_of(file: Path, owner: str) -> list[Init] | None:
    """The cache: per (file, type), dropped when the file's mtime changes."""
    try:
        mtime = os.stat(file).st_mtime_ns
    except OSError:
        return None
    key = (str(file), owner)
    hit = _CACHE.get(key)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        text = file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    found = parse_inits(text, owner)
    _CACHE[key] = (mtime, found)
    return found


def arg_index(lf: dict) -> int | None:
    """The argument index in a leaf's id: `@0.DesignSystem.Card.2/t` -> 2 (the modifier may hold dots)."""
    prefix = f"@{lf.get('modifierIndex')}.{lf.get('modifier') or ''}."
    m = re.match(r"(\d+)", (lf.get("id") or "")[len(prefix):]) if (lf.get("id") or "").startswith(prefix) else None
    return int(m.group(1)) if m else None


def call_args(leaves: list[dict], owner_matches) -> list[tuple[int, str | None]]:
    """The root call's arguments as (index, label), from the generator's leaves (each argument gives one leaf or more; a
    closure argument gives none, so its index is missing)."""
    seen: dict[int, str | None] = {}
    for lf in leaves:
        if lf.get("modifierIndex") != 0 or not owner_matches(lf.get("modifier") or ""):
            continue
        k = arg_index(lf)
        if k is not None:
            seen.setdefault(k, lf.get("label"))
    return sorted(seen.items())


def align(init: Init, args: list[tuple[int, str | None]]) -> dict[str, int] | None:
    """Parameter name -> argument index when the call's arguments fit this init, else None. A missing index (a closure
    argument) fits a closure parameter; a parameter with a default or of function type may be left out (or be the trailing
    closure)."""
    out: dict[str, int] = {}
    slots = list(args)
    expected = 0
    pi = 0
    params = init.params
    k = 0
    while k < len(slots) or pi < len(params):
        if k < len(slots) and slots[k][0] > expected:
            # A gap: a closure argument the leaves left out; it takes the next closure parameter.
            while pi < len(params) and not params[pi].closure:
                if not params[pi].has_default:
                    return None
                pi += 1
            if pi >= len(params):
                return None
            pi += 1
            expected += 1
            continue
        if pi >= len(params):
            return None  # more arguments than parameters
        p = params[pi]
        if k < len(slots) and (slots[k][1] or None) == p.label:
            out[p.name] = slots[k][0]
            k += 1
            expected += 1
            pi += 1
        elif p.has_default or p.closure:
            pi += 1
        else:
            return None
    return out


def choose(inits: list[Init], args: list[tuple[int, str | None]], refs=None, call: tuple[str, int] | None = None):
    """The init a call uses, with its alignment: by labels, then (several fit) by each init's references to the call's
    line; None when none fits or several fit and references can't tell."""
    fits = [(i, a) for i in inits if (a := align(i, args)) is not None]
    if len(fits) == 1:
        return fits[0]
    if len(fits) > 1 and refs is not None and call is not None:
        by_refs = []
        for i, a in fits:
            r = refs(i)
            if r and any(x.get("path", "").endswith(call[0]) and x.get("line") == call[1] for x in r):
                by_refs.append((i, a))
        if len(by_refs) == 1:
            return by_refs[0]
    return None
