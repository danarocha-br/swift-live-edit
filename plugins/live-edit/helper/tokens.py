"""The token line (spec 9.10, the syntax fallback; plan 4 step 13, §12.4 item 5): which types look like design tokens.

A type (enum, struct, class, or an extension on `Color`, `ShapeStyle` or `Font`) with at least 3 constant static members of
`CGFloat`, `Double`, `Color`, `Font` or `Font.Weight`, used at value sites from at least 2 files. Read from the source text
only (no SwiftSyntax, no build): a line on the page, never used to decide an edit. The config's `tokens` entry (rule 1) and
the component rules are slice 5's (G9).

Slice 5 (plan 5 step 2): a type counts when it has at least 2 such members (so `TypeWeight`'s regular and semibold count)
and is used from at least 5 files, so a `*Metrics` enum read by 2 or 3 files of one feature is a metric, not a token
(for example `IconTileMetrics`, `CardRowMetrics`, `OnboardingMetrics` were token types under the old "2 files" [mine]). A
type's family comes from its members' type when that names one (`Font.Weight` → weight, `Color` → colour), else from its
uses: `.font(`/`.system(size` → fontSize, `frame(` → size. Each type carries its file and its members' values.

Issue #4 (a large app): a type is keyed by its declaration (file and name), not by its name alone, so a large app's 12
`private enum Metrics` in 9 files are not merged into one false 63-member token type. A `private` or `fileprivate` type
(or one nested in such a type), a member of a `private`/`fileprivate` extension, and a `private`/`fileprivate` member are
not tokens: other files can't name them, so offering one would not compile. The same goes for the colour list
(`fileprivate static var textOnTop` in a large app's `SnapshotChart.swift`). Extensions on `Color`, `ShapeStyle` or `Font`
still merge across files: they all add to one type.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import scope

NONE_LINE = "No design tokens found in this app; values are literals"
TOKEN_TYPES = {"CGFloat", "Double", "Color", "Font", "Font.Weight"}
SHOWN = 4  # types named on the line before "…"
MIN_MEMBERS = 2
MIN_FILES = 5  # [mine], plan 5 step 2

TYPE_DECL = re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|package|final|nonisolated)\s+)*"
                       r"(enum|struct|class)\s+([A-Z]\w*)")
EXT_DECL = re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|package)\s+)*extension\s+(Color|ShapeStyle|Font)\b")
MEMBER = re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|package|nonisolated)\s+)*static\s+let\s+"
                    r"(\w+)\s*(?::\s*([\w.]+))?\s*=\s*(.*)$")
NUMBER = re.compile(r"^-?\d[\d_]*(\.\d+)?\b")
PRIVATE = re.compile(r"\b(?:private|fileprivate)\s")  # in the modifiers before a declaration's keyword; not `private(set)`
FAMILIES = (("radius", re.compile(r"cornerRadius|RoundedRectangle")), ("spacing", re.compile(r"padding|spacing|Spacer")),
            ("fontSize", re.compile(r"\.font\(|\.system\(size|\.ui\(|\.display\(")), ("size", re.compile(r"frame\(")),
            ("colour", re.compile(r"foregroundStyle|foregroundColor|\.fill\(|background|\.tint\(")))


def _files(root: Path, scopes: list[str]) -> list[Path]:
    out: set[Path] = set()
    for scope in scopes:
        base = root / scope.split("*")[0].rstrip("/")
        if base.is_dir():
            out.update(p for p in base.rglob("*.swift")
                       if not any(part in ("Tests", ".build", "LiveEditRuntime") or part.endswith("Tests") for part in p.parts))
    return sorted(out)


def _constant(annotation: str | None, init: str) -> bool:
    """A constant of a token type: annotated as one, or a number (Double) or a `Color`/`Font` value by its initializer."""
    if annotation:
        return annotation in TOKEN_TYPES
    init = init.strip()
    return bool(NUMBER.match(init)) or init.startswith(("Color(", "Color.", "Font.", ".system("))


def _private(line: str, keyword: str) -> bool:
    """The declaration on this line is `private` or `fileprivate`: other files can't name it."""
    return bool(PRIVATE.search(line[:line.find(keyword)]))


def _declared(lines: list[str]) -> list[tuple[str, bool, list[tuple[str, str | None, str]], bool]]:
    """(type name, is an extension, its token members as (name, annotation, initializer), is private) for each type or
    extension in one file, members at depth 1. A type is private when it, or a type it is nested in, is `private` or
    `fileprivate`; `private`/`fileprivate` members, and every member of a private extension, are left out."""
    found, private_spans = [], []
    for i, line in enumerate(lines):
        m, ext = TYPE_DECL.match(line), EXT_DECL.match(line)
        if not (m or ext) or "{" not in line:
            continue
        name = m.group(2) if m else ext.group(1)
        private = _private(line, m.group(1) if m else "extension") or any(a < i <= b for a, b in private_spans)
        members, depth, end = [], 0, len(lines) - 1
        for j in range(i, len(lines)):
            before = depth
            # A brace in a string or `//` comment is not a scope; counting it moves this private span.
            code = scope.blank(lines[j])
            depth += code.count("{") - code.count("}")
            mm = MEMBER.match(lines[j])
            if mm and before == 1 and _constant(mm.group(2), mm.group(3)) and not (ext and private) \
                    and not _private(lines[j], "static"):
                members.append((mm.group(1), mm.group(2), mm.group(3).strip()))
            if j > i and depth <= 0:
                end = j
                break
        if private:
            private_spans.append((i, end))
        found.append((name, bool(ext), members, private))
    return found


def from_config(root: Path, entries: list[dict]) -> dict:
    """Spec 9.10 rule 1: the config's `tokens` entry names each type, its file and family; the line says so."""
    types = []
    for e in entries:
        try:
            lines = (root / e["file"]).read_text(encoding="utf-8", errors="ignore").split("\n")
        except OSError:
            continue
        for name, ext, ms, _ in _declared(lines):
            if name != e["type"]:
                continue
            values = {m: float(n.group(0).replace("_", "")) for m, _, init in ms if (n := NUMBER.match(init))}
            types.append({"name": name, "members": len(ms), "files": None, "family": e.get("family"), "file": e["file"],
                          "values": values, "extension": ext, "rule": "config"})
            break
    named = ", ".join(f"{t['name']} ({t['members']})" for t in types[:SHOWN]) + ("…" if len(types) > SHOWN else "")
    n = len(types)
    line = f"Found {n} token type{'s' if n != 1 else ''} in the config: {named}" if types else NONE_LINE
    return {"line": line, "types": types}


def survey(root: Path, scopes: list[str], config_tokens: list[dict] | None = None) -> dict:
    """The panel's token line and what it found: {"line", "types": [{"name", "members", "files", "family"}]}. The config's
    `tokens` entry (rule 1) wins over the syntax fallback (rule 2) when it is given."""
    if config_tokens:
        return from_config(root, config_tokens)
    files = _files(root, scopes)
    texts = {f: f.read_text(encoding="utf-8", errors="ignore") for f in files}
    # Keyed by declaration: (file, name) for a type, so same-named types in different files stay apart; ("", name) for
    # an extension, since every extension on `Color` adds to the one `Color`.
    members: dict[tuple[str, str, bool], set[str]] = {}
    details: dict[tuple[str, str, bool], dict] = {}
    for f, text in texts.items():
        rel = str(f.relative_to(root))
        for name, ext, ms, private in _declared(text.split("\n")):
            if private:
                continue
            key = ("" if ext else rel, name, ext)
            members.setdefault(key, set()).update(m[0] for m in ms)
            d = details.setdefault(key, {"file": rel, "values": {}, "annotations": set()})
            for m_name, annotation, init in ms:
                if annotation:
                    d["annotations"].add(annotation)
                num = NUMBER.match(init)
                if num:
                    d["values"][m_name] = float(num.group(0).replace("_", ""))
    types = []
    for key, ms in sorted(members.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        _, name, ext = key
        if len(ms) < MIN_MEMBERS:
            continue
        alt = "|".join(sorted(map(re.escape, ms)))
        use = re.compile((r"(?<![\w.])\.(" if ext else r"\b(?:" + re.escape(name) + r")\.(") + alt + r")\b")
        used_in, families = set(), {}
        for f, text in texts.items():
            for line in text.split("\n"):
                if MEMBER.match(line) or not use.search(line):
                    continue
                used_in.add(f)
                for family, rx in FAMILIES:
                    if rx.search(line):
                        families[family] = families.get(family, 0) + 1
                        break
        if len(used_in) < MIN_FILES:
            continue
        family = max(families, key=families.get) if families else None
        d = details[key]
        if d["annotations"] == {"Font.Weight"}:
            family = "weight"
        elif d["annotations"] == {"Color"}:
            family = "colour"
        types.append({"name": name, "members": len(ms), "files": len(used_in), "family": family, "file": d["file"],
                      "values": d["values"], "extension": ext, "rule": "syntax"})
    types.sort(key=lambda t: (-t["members"], t["name"]))
    if not types:
        return {"line": NONE_LINE, "types": []}
    named = ", ".join(f"{t['name']} ({t['members']})" for t in types[:SHOWN]) + ("…" if len(types) > SHOWN else "")
    n = len(types)
    return {"line": f"Found {n} token type{'s' if n != 1 else ''}: {named}", "types": types}


COLOUR_EXT = re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|package)\s+)*extension\s+(Color|ShapeStyle)\b")
COLOUR_MEMBER = re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|package|nonisolated)\s+)*static\s+(?:let|var)\s+"
                           r"(\w+)\s*(?::\s*Color)?\s*(?:=|\{)\s*(.*)$")
GROUP = re.compile(r"^\s*//\s*(?:MARK:\s*-?\s*)?([\w ]+?)\s*$")
HEX = re.compile(r"\b(dark|light):\s*0x([0-9A-Fa-f]{8})")


def colours(root: Path, scopes: list[str]) -> list[dict]:
    """The app's colour tokens (spec 6.2 "Lists"): each static member of an extension on `Color` or `ShapeStyle`, with the
    group named by the comment line above it (a large app's tokens-gen writes `// accent`), and its dark and light values when
    written as `Color(dark: 0x…, light: 0x…)` (the swatch in the current appearance; otherwise no swatch). A `private` or
    `fileprivate` member, or any member of such an extension, is left out: it wouldn't compile at another file's row."""
    out: list[dict] = []
    for f in _files(root, scopes):
        lines = f.read_text(encoding="utf-8", errors="ignore").split("\n")
        for i, line in enumerate(lines):
            if not COLOUR_EXT.match(line) or "{" not in line or _private(line, "extension"):
                continue
            depth, group = 0, None
            for j in range(i, len(lines)):
                before = depth
                depth += lines[j].count("{") - lines[j].count("}")
                if before == 1:
                    g = GROUP.match(lines[j])
                    if g and not lines[j].strip().startswith("///"):
                        group = g.group(1).strip()
                    m = COLOUR_MEMBER.match(lines[j])
                    if m and not _private(lines[j], "static"):
                        hexes = {k: "#" + v for k, v in HEX.findall(m.group(2))}
                        out.append({"name": "." + m.group(1), "group": group, "dark": hexes.get("dark"),
                                    "light": hexes.get("light"), "file": str(f.relative_to(root)), "line": j + 1})
                if j > i and depth <= 0:
                    break
    return out if len(out) >= 3 else []  # Maccy's one `.random` is not a set of colour tokens
