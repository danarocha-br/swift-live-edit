"""The panel's rows (plan 5 step 2; spec 6.2, 6.4, 6.6, 6.8): one row per value leaf of the selected view, with the control
spec 6.2's table gives its kind, its options, shortcuts and marks, or the reason it is read-only. Replaces slice 1's eight
fixed `FIELDS`.

The same classification decides the page's controls and checks an edit (`allowed`), so a value the page wouldn't offer is
refused by the helper too.

Controls: `number` (a free number, dragged by override where the route allows), `tokens` (a list of the same family, never
a free number), `system` (other SwiftUI values of the same type), `text`, `segments` (an interpolation: literal parts
editable, `\\(…)` chips read-only), `readonly` (with `hint`). Rows are sorted editable first; the page folds the rest.
"""
from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import scope
from .names import APP_TARGET_LINE, WARMING

# System constants offered in place (spec 6.2 "System constant": only other SwiftUI values of the same type).
SYSTEM = {
    "weight": [".ultraLight", ".thin", ".light", ".regular", ".medium", ".semibold", ".bold", ".heavy", ".black"],
    "textStyle": [".largeTitle", ".title", ".title2", ".title3", ".headline", ".subheadline", ".body", ".callout",
                  ".footnote", ".caption", ".caption2"],
    "design": [".default", ".rounded", ".serif", ".monospaced"],
    "alignment": [".leading", ".center", ".trailing", ".top", ".bottom", ".topLeading", ".topTrailing", ".bottomLeading",
                  ".bottomTrailing", ".firstTextBaseline", ".lastTextBaseline"],
    "edges": [".all", ".horizontal", ".vertical", ".top", ".bottom", ".leading", ".trailing"],
}
SYSTEM_COLOURS = {".black", ".white", ".gray", ".red", ".orange", ".yellow", ".green", ".mint", ".teal", ".cyan", ".blue",
                  ".indigo", ".purple", ".pink", ".brown", ".clear", ".primary", ".secondary", ".accentColor"}
TOKEN_FAMILIES = {"spacing", "radius", "fontSize", "weight", "size"}  # numbers that a token family can stand for

# Reasons (spec section 8's closed list, slice 5 additions there in the hand-over).
R_EXPRESSION = "comes from an expression"  # spec 6.6
R_CALL = "comes from a call"  # final (round 2)
R_FILL = "Fill: it takes the space it's given"  # final (round 2) (spec 6.2: "Fill", read-only)
R_INTERPOLATION = "The parts in `\\(…)` come from the app's data. Ask Claude to change them."  # final (round 2) (spec 6.6)
R_SYSTEM = "a system value with no list here"  # final (round 2)
R_SYSTEM_FONT = "a system font; change its size and weight"  # final (round 2) (step 3)
R_COLOUR_NO_TOKENS = "This app has no colour tokens to switch to. Ask Claude for a new colour."  # final (round 2)
R_DATA = "a parameter, local or computed value"  # slice 1's (names.classify)
R_PARAMETER = "a parameter of `{owner}`: set where it's used"  # plan 5 step 2 final (round 2), until step 14
R_METHOD = "a method of `{owner}`, passed as a function"  # plan 6 step 8 (a carried finding) final (round 2)
R_PLAIN_FIELD = "a field of `{owner}`"  # spec 6.2 "Field of a plain struct": read-only, showing the source
R_ESCAPE = "The text has an escape the panel can't show. Ask Claude to change it."  # final (round 2)
R_METRIC_EXPRESSION = "a constant that is an expression"  # spec 6.2 "Constant that is an expression": read-only (final (round 2))
R_CANT_COUNT = "Can't count uses: the build server isn't working"  # plan 5 step 5 (G9) final (round 2)
NOTE_METRIC = "`{name}` = {value} · used {n} time{s} · the edit lands on its declaration, {where}"  # final (round 2)
NOTE_RELOADS = "A font change reloads the view; it can't be dragged."  # final (round 2) (plan 5 step 3: fonts aren't in liveCalls)
FONT_FAMILIES = {"fontSize", "weight", "fontHelper", "textStyle", "design"}

LABELS = {
    ("padding", "spacing"): "Padding", ("padding", "edges"): "Padding edges", ("cornerRadius", None): "Radius",
    ("foregroundStyle", None): "Colour", ("foregroundColor", None): "Colour", ("background", None): "Background",
    ("fill", None): "Fill colour", ("tint", None): "Tint", ("stroke", None): "Stroke", ("strokeBorder", None): "Stroke",
    ("opacity", None): "Opacity", ("shadow", None): "Shadow", ("offset", None): "Offset", ("lineSpacing", None): "Line spacing",
    ("lineLimit", None): "Line limit", ("fontWeight", None): "Weight", ("fontDesign", None): "Design",
}
FAMILY_LABELS = {"fontSize": "Font size", "weight": "Weight", "fontHelper": "Font", "textStyle": "Text style", "design": "Design",
                 "radius": "Radius", "spacing": "Spacing", "alignment": "Alignment", "text": "Text", "colour": "Colour",
                 "number": "Number", "edges": "Edges"}
SIZE_LABELS = {"width": "Width", "height": "Height", "minWidth": "Min width", "maxWidth": "Max width", "minHeight": "Min height",
               "maxHeight": "Max height", "idealWidth": "Ideal width", "idealHeight": "Ideal height"}


@dataclass
class Cx:
    """What classifying one selection needs, read once."""
    names: object  # names.Names (or a fake with `classify` and `references`)
    real: Path  # the view's file
    root: Path  # the worktree
    token_types: list[dict] = field(default_factory=list)  # tokens.survey types (+ the config's, step 8)
    colours: list[dict] = field(default_factory=list)  # tokens.colours
    decl: object = None  # fn(rel, line, name) -> the generator's decl-plan answer (step 5)

    def types_of(self, family: str) -> list[dict]:
        return [t for t in self.token_types if t.get("family") == family and not t.get("extension")]

    def token_values(self, family: str) -> list[tuple[float, str]]:
        """(value, `Type.member`) for every numeric token of a family, sorted by value."""
        out = []
        for t in self.types_of(family):
            for name, v in (t.get("values") or {}).items():
                out.append((v, f"{t['name']}.{name}"))
        return sorted(out)

    def is_token_type(self, owner: str | None, owner_kind: str | None) -> bool:
        if owner_kind == "extension" and owner in ("Color", "ShapeStyle", "Font", "Font.Weight"):
            return True
        return any(t["name"] == owner for t in self.token_types)


def label_of(leaf: dict) -> str:
    mod, fam, lab = leaf.get("modifier", ""), leaf.get("family"), leaf.get("label")
    # Inside a call, the innermost call names the value when it is one the panel knows (`.white.opacity(0.4)` in a fill).
    inner = next((p["fixed"] for p in reversed(leaf.get("parents") or []) if p["kind"] == "call"), None)
    if inner and (inner, None) in LABELS and fam not in ("colour", "fontHelper"):
        return LABELS[(inner, None)]
    if mod == "frame" and lab in SIZE_LABELS:
        return SIZE_LABELS[lab]
    if fam in ("fontSize", "weight", "fontHelper", "textStyle", "design") and mod in ("font", "fontWeight", "fontDesign"):
        return FAMILY_LABELS[fam]
    if (mod, fam) in LABELS:
        return LABELS[(mod, fam)]
    if (mod, None) in LABELS:
        return LABELS[(mod, None)]
    if mod == "Image" and lab == "systemName":
        return "Symbol"
    if fam == "text":
        return "Text"
    if lab:
        return lab[:1].upper() + lab[1:]
    if fam and fam != "number" and fam in FAMILY_LABELS:
        return FAMILY_LABELS[fam]
    return mod[:1].upper() + mod[1:] if mod else "Value"


def number(text: str) -> float | None:
    try:
        return float(text.replace("_", ""))
    except ValueError:
        return None


def shortcuts(cx: Cx, family: str | None, value: float) -> tuple[list[dict], bool]:
    """Spec 6.2: an exact token match adds "use `Space.s4`" (every token of that value, by name); no match adds the two
    nearest tokens of the family and marks the number hardcoded. Never converts by itself."""
    if family not in TOKEN_FAMILIES:
        return [], False
    values = cx.token_values(family)
    if not values:
        return [], False
    exact = [name for v, name in values if v == value]
    if exact:
        return [{"value": n, "label": f"use {n}"} for n in exact], False
    # The two nearest values; every token at either value, by name (spec 6.2: equal tokens both appear).
    nearest = sorted(sorted({v for v, _ in values}, key=lambda v: (abs(v - value), v))[:2])
    near = [(v, n) for v, n in values if v in nearest]
    return [{"value": n, "label": f"{n} ({v:g})"} for v, n in near], True


def colour_options(cx: Cx, current: str | None) -> list[dict]:
    """Every colour token, the current token's group first (spec 6.2 "Lists"), with its dark and light swatches."""
    group = next((c["group"] for c in cx.colours if c["name"] == current), None)
    first = [c for c in cx.colours if c["group"] == group and group is not None]
    rest = [c for c in cx.colours if c not in first]
    return [{"value": c["name"], "group": c["group"], "dark": c["dark"], "light": c["light"]} for c in first + rest]


def decode_string(text: str) -> str | None:
    """A Swift string literal's text, when its escapes are JSON's too (`\\"`, `\\\\`, `\\n`, `\\t`); else None."""
    if "\\u{" in text or "\\(" in text or text.startswith("#") or text.startswith('"""'):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def row(cx: Cx, leaf: dict) -> dict:
    """One leaf's row."""
    kind, fam, text = leaf["kind"], leaf.get("family"), leaf["text"]
    r = {"field": leaf["id"], "label": label_of(leaf), "old": text, "kind": kind, "family": fam, "line": leaf["line"],
         "column": leaf["column"], "modifier": leaf.get("modifier"), "argLabel": leaf.get("label"), "readOnly": True}
    parents = leaf.get("parents") or []
    if parents:
        r["parents"] = parents
    t = next((p for p in reversed(parents) if p["kind"] == "ternary"), None)
    if t:
        r["branch"] = {"condition": t["fixed"], "branch": t.get("branch"), "line": t.get("conditionLine"),
                       "column": t.get("conditionColumn"), "expression": t["text"]}
    a = next((p for p in reversed(parents) if p["kind"] == "arithmetic"), None)
    if a:
        r["arithmetic"] = {"expression": a["text"], "operator": a["fixed"]}

    def ro(hint: str) -> dict:
        r.update(control="readonly", readOnly=True, hint=hint)
        return r

    if kind == "literal":
        v = number(text)
        if v is None:
            return ro(R_EXPRESSION)
        r.update(control="number", readOnly=False, value=v)
        # An operand of arithmetic (`InfoBannerMetrics.icon - 2`) is not itself a size: no token shortcuts for it.
        sc, hard = ([], False) if a else shortcuts(cx, fam, v)
        if sc:
            r["shortcuts"] = sc
        if hard:
            r["mark"] = "hardcoded"
        return r
    if kind == "bool":
        # Plan 5 step 14 re-run: `showsAddButton: false` is a value; it offers its two.
        r.update(control="system", readOnly=False, options=[{"value": "true"}, {"value": "false"}])
        return r
    if kind in ("string", "localized"):
        s = decode_string(text)
        if s is None:
            return ro(R_ESCAPE)
        r.update(control="text", readOnly=False, old=s, string=True)
        if kind == "localized":
            r["localized"] = True
        return r
    if kind == "interpolation":
        r.update(control="segments", readOnly=False, hint=R_INTERPOLATION,
                 segments=[{"field": f"{leaf['id']}#{s['index']}", "kind": s["kind"], "text": s["text"]}
                           for s in leaf.get("segments") or []])
        r["readOnly"] = not any(s["kind"] == "text" for s in r["segments"])
        return r
    if kind == "infinity":
        r["old"] = "Fill"
        r["source"] = text
        return ro(R_FILL)
    if kind == "helper":
        return helper_row(cx, leaf, r)
    if kind == "colour":
        return colour_row(cx, r, None)
    if kind == "call":
        return ro(R_CALL)
    if kind in ("member", "name"):
        return name_row(cx, leaf, r)
    return ro(R_EXPRESSION)


FONT_FUNC = re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|package|internal|nonisolated)\s+)*static\s+func\s+(\w+)\s*\(.*->\s*Font\b")


def helper_row(cx: Cx, leaf: dict, r: dict) -> dict:
    """Spec 6.2 "Fonts offer size, weight, and `.ui` or `.display`"; in general (plan 5 §9 item 3): the sibling static
    functions on the same `Font` extension that return `Font`. `.system` is SwiftUI's: its size and weight are the fields."""
    name = leaf["text"]
    if name == "system" or "nameLine" not in leaf:
        r.update(control="readonly", hint=R_SYSTEM_FONT)
        return r
    c = cx.names.classify(str(cx.real), leaf["nameLine"], leaf["nameColumn"], name)
    if c.get("warming"):
        r.update(control="readonly", hint=WARMING, warming=True)
        return r
    rel, line = c.get("definedIn"), c.get("line")
    if c.get("kind") in ("app", "unknown") or not rel or not line:
        r.update(control="readonly", hint=c.get("reason") or APP_TARGET_LINE)
        return r
    p = Path(rel) if Path(rel).is_absolute() else cx.root / rel
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        r.update(control="readonly", hint=R_CALL)
        return r
    from .names import owner  # noqa: PLC0415
    kind, ext = owner(lines, line - 1)
    if kind != "extension" or ext not in ("Font", "SwiftUI.Font"):
        r.update(control="readonly", hint=R_CALL)
        return r
    bal, start = 0, None
    for i in range(line - 2, -1, -1):
        bal += lines[i].count("{") - lines[i].count("}")
        if bal > 0:
            start = i
            break
    found, depth = [], 0
    for i in range(start or 0, len(lines)):
        before = depth
        depth += lines[i].count("{") - lines[i].count("}")
        m = FONT_FUNC.match(lines[i])
        if m and before == 1:
            found.append(m.group(1))
        if i > (start or 0) and depth <= 0:
            break
    if name not in found or len(found) < 2:
        r.update(control="readonly", hint=R_CALL)
        return r
    r.update(control="tokens", readOnly=False, options=[{"value": f, "label": "." + f} for f in found])
    return r


def metric_row(cx: Cx, leaf: dict, r: dict, c: dict, name: str) -> dict:
    """Spec 6.2's `*Metrics` rows, by the declaration's value: a plain number accepts a number or a token of the use's family
    (the name survives: `inset = Space.s1`); a token alias accepts tokens of its type only; a text literal is a text field;
    an expression is read-only. "used N times" from SourceKit-LSP's references; when it can't answer, read-only (G9)."""
    rel, line = c.get("definedIn"), c.get("line")
    r.update(kind="metric", metric={"name": leaf["text"], "owner": c.get("owner"), "definedIn": rel, "line": line})
    decl = cx.decl(rel, line, name) if (cx.decl and rel and line) else None
    if not decl or not decl.get("ok"):
        r.update(control="readonly", hint=(decl or {}).get("error") or R_METRIC_EXPRESSION)
        return r
    value, vkind = decl["old"], decl["kind"]
    r["metric"].update(value=value, valueKind=vkind)
    r["leaf"] = leaf["id"]  # slice 7 step 10: the property row this value belongs to finds it by its leaf
    r["field"] = f"={rel}:{line}:{name}"
    r["line"], r["column"] = decl["line"], decl["column"]
    r["old"] = value
    p = Path(rel) if Path(rel).is_absolute() else cx.root / rel
    refs = None
    try:
        text_line = p.read_text(encoding="utf-8").split("\n")[line - 1]
        m = re.search(r"\bstatic\s+(?:let|var)\s+(" + re.escape(name) + r")\b", text_line)
        if m:
            col = len(text_line[: m.start(1)].encode("utf-8")) + 1
            refs = cx.names.references(str(p), line, col)
    except (OSError, IndexError):
        refs = None
    if refs is None:
        r.update(control="readonly", hint=R_CANT_COUNT)
        return r
    readers = sorted({x["path"].replace(str(cx.root) + "/", "") for x in refs} - {rel})
    r["metric"].update(uses=len(refs), readers=readers)
    n = len(refs)
    r["note"] = NOTE_METRIC.format(name=leaf["text"], value=value, n=n, s="" if n == 1 else "s", where=f"{rel}:{line}")
    fam = leaf.get("family")
    if vkind == "literal":
        v = number(value)
        r.update(control="number", readOnly=False, value=v)
        sc, hard = shortcuts(cx, fam, v) if v is not None else ([], False)
        if sc:
            r["shortcuts"] = sc
        if hard:
            r["mark"] = "hardcoded"
        r["familyTokens"] = [n for _, n in cx.token_values(fam)] if fam in TOKEN_FAMILIES else []
        return r
    if vkind == "member":
        base = value.split(".")[0]
        t = next((t for t in cx.token_types if t["name"] == base), None)
        if t:
            r.update(control="tokens", readOnly=False, options=[{"value": f"{base}.{m}"} for m in (t.get("values") or {})])
            return r
    if vkind == "string":
        s = decode_string(value)
        if s is not None:
            r.update(control="text", readOnly=False, old=s, string=True)
            return r
    r.update(control="readonly", hint=R_METRIC_EXPRESSION)
    return r


def colour_row(cx: Cx, r: dict, current: str | None) -> dict:
    """Spec 6.2: a colour shows its source and can only swap to a token; a new colour (offered when no token matches)
    goes through Claude."""
    r["newColour"] = current is None
    if not cx.colours:
        r.update(control="readonly", readOnly=True, hint=R_COLOUR_NO_TOKENS)
        return r
    r.update(control="tokens", readOnly=False, options=colour_options(cx, current))
    if current is None:
        r["mark"] = "no token"
    return r


def name_row(cx: Cx, leaf: dict, r: dict) -> dict:
    fam, text = leaf.get("family"), leaf["text"]
    name = text.split("(")[0].split(".")[-1]  # `model.icon(forBundleID:)` is asked as `icon`
    if "nameLine" not in leaf:
        r.update(control="readonly", hint=R_EXPRESSION)
        return r
    c = cx.names.classify(str(cx.real), leaf["nameLine"], leaf["nameColumn"], name)
    if c.get("kind") in ("app", "unknown") and not c.get("warming") and leaf.get("kind") == "name" \
            and re.fullmatch(r"[A-Za-z_]\w*", text):
        # Step 14's leftover: a plain name SourceKit-LSP can't place (the app target, G9) is read from the file itself:
        # a view's stored property is followed on, a local or a parameter stops as data. A static or a name declared in
        # another file keeps the app-target line.
        by_syntax = scope.classify(cx.root, cx.real, leaf["nameLine"], leaf["nameColumn"], name)
        if by_syntax is not None:
            c = {**by_syntax, "ms": c.get("ms")}
    elif c.get("kind") in ("app", "unknown") and not c.get("warming") and leaf.get("kind") == "member":
        by_syntax = member_by_syntax(cx, leaf, text)
        if by_syntax is not None:
            c = {**by_syntax, "ms": c.get("ms")}
    r["class"] = {k: c.get(k) for k in ("kind", "definedIn", "line", "declaration", "ms", "owner")}
    r["class"].update({k: c[k] for k in ("by", "scope") if k in c})
    k = c.get("kind")
    if k in ("app", "unknown") and not c.get("warming") and fam in SYSTEM and text.startswith(".") and text in SYSTEM[fam]:
        # No build server (G9): SourceKit-LSP can't place even SwiftUI's own names in an app target. An implicit member of
        # a type with a fixed SwiftUI list, named on that list, is that constant (plan 5 step 9, Maccy) [mine].
        k = "system"
        r["class"]["kind"] = "system"
        r["class"]["by"] = "syntax"
    if c.get("warming"):
        r.update(control="readonly", hint=WARMING, warming=True)
        return r
    if k == "system":
        if fam == "colour" or text in SYSTEM_COLOURS:
            return colour_row(cx, r, None)
        if fam in SYSTEM:
            r.update(control="system", readOnly=False, options=[{"value": o} for o in SYSTEM[fam]])
            return r
        base = text.rsplit(".", 1)[0] if "." in text.lstrip(".") and not text.startswith(".") else ""
        if "." in base:
            # Step 14, #12: `SnapshotHeaderMetrics.arrow.width` is CGSize's `width`, a system name, but the value is the
            # app's `SnapshotHeaderMetrics.arrow`; "a system value with no list here" read wrong.
            r.update(control="readonly", hint=R_PLAIN_FIELD.format(owner=base))
            return r
        r.update(control="readonly", hint=R_SYSTEM)
        return r
    if k == "token":
        if not cx.is_token_type(c.get("owner"), c.get("ownerKind")):
            return metric_row(cx, leaf, r, c, name)
        if fam == "colour" or c.get("ownerKind") == "extension" and c.get("owner") in ("Color", "ShapeStyle"):
            return colour_row(cx, r, text if text.startswith(".") else "." + name)
        r.update(control="tokens", readOnly=False, options=[{"value": o} for o in c.get("options") or []])
        return r
    if k == "app":
        r.update(control="readonly", hint=APP_TARGET_LINE)
        return r
    if k == "other":
        decl = c.get("declaration") or ""
        owner_name, is_view = owner_of(cx, c)
        if re.match(r"^(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|package)\s+)*(let|var)\s+" + re.escape(name)
                    + r"\s*:", decl) and owner_name:
            if is_view and not decl.startswith("@") and not computed(decl):
                # Plan 5 step 14: follow.py takes the owner and the name up to the caller's argument.
                r.update(control="readonly", hint=R_PARAMETER.format(owner=owner_name), parameter=True, owner=owner_name,
                         paramName=name)
            else:
                r.update(control="readonly", hint=R_PLAIN_FIELD.format(owner=owner_name) if not is_view else R_DATA)
            return r
        r.update(control="readonly", hint=c.get("reason") or R_DATA)
        return r
    r.update(control="readonly", hint=c.get("reason") or APP_TARGET_LINE)
    return r


def member_by_syntax(cx: Cx, leaf: dict, text: str) -> dict | None:
    """A member SourceKit-LSP can't place in the app target (G9), read from the file (the census's `ActivityRibbon` rows):
    a method's result (`TimeZone.autoupdatingCurrent.secondsFromGMT(for: d)`) is a call; `base.name` on a local, closure
    or function parameter (`context.date`) is data; on a stored property typed `T` (`let model: InboxModel`), a field of
    `T`. Anything else is None, and the app-target line stays."""
    if "(" in text:
        return {"kind": "other", "reason": R_CALL, "by": "syntax"}
    if any(p.get("kind") == "call" and (p.get("text") or "").startswith(text + ".") for p in leaf.get("parents") or []):
        # The receiver of a method call (`TimeZone.autoupdatingCurrent` in `….secondsFromGMT(for: d)`, the census's
        # `currentOffset`): the value is the call's result, not this member.
        return {"kind": "other", "reason": R_CALL, "by": "syntax"}
    m = re.fullmatch(r"([a-z_]\w*)\.(\w+)", text)
    if not m or m.group(1) == "self":
        return None
    base = m.group(1)
    try:
        lines = cx.real.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        return None
    line, col = leaf["nameLine"], leaf["nameColumn"]
    if not 0 < line <= len(lines):
        return None
    at = scope.char_col(lines[line - 1], col) - len(base) - 1
    if at < 0 or lines[line - 1][at:at + len(base) + 1] != base + ".":
        return None
    d = scope.declaration(lines, line, scope.utf8_col(lines[line - 1], at), base)
    if d is None:
        return None
    if d["kind"] in ("local", "closure", "param"):
        return {"kind": "other", "reason": R_DATA, "by": "syntax", "scope": d["kind"]}
    t = re.search(r"\b(?:let|var)\s+" + re.escape(base) + r"\s*:\s*([A-Z][\w.]*)\s*(?:$|[={/])", d["declaration"])
    if d["kind"] == "stored" and t and not re.search(r"\bstatic\b", d["declaration"]):
        owner = t.group(1).split(".")[-1]
        if is_method(Path(cx.root), owner, m.group(2)):
            # `openProject: projects.open`: `open` is `ProjectsModel.open(_:)`, passed as a function (slice 5 finding).
            return {"kind": "other", "reason": R_METHOD.format(owner=owner), "by": "syntax", "scope": "member"}
        return {"kind": "other", "reason": R_PLAIN_FIELD.format(owner=owner), "by": "syntax", "scope": "member"}
    return None


_METHODS: dict = {}
SKIP_DIRS = {".build", "DerivedData", ".git", "build", "Pods", "node_modules", ".swiftpm"}


def is_method(root: Path, owner: str, member: str) -> bool:
    """`member` is a `func` of `owner` (its declaration or an extension of it) somewhere in the worktree, read by syntax.
    Cached per worktree, type and member [mine]; a type with no such func, or none found, is not."""
    key = (str(root), owner, member)
    if key in _METHODS:
        return _METHODS[key]
    head = re.compile(r"^\s*(?:(?:public|private|fileprivate|internal|package|final|@\w+)\s+)*"
                      r"(?:struct|class|actor|enum|extension)\s+" + re.escape(owner) + r"\b")
    fn = re.compile(r"\bfunc\s+" + re.escape(member) + r"\s*[(<]")
    found = False
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            if not f.endswith(".swift"):
                continue
            try:
                text = (Path(dirpath) / f).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if owner not in text or member not in text:
                continue
            depth, inside, opened = 0, False, False
            for line in text.split("\n"):
                if not inside and head.match(line):
                    inside, depth, opened = True, 0, False
                if inside:
                    if depth >= 1 and fn.search(line):
                        found = True
                        break
                    depth += line.count("{") - line.count("}")
                    if depth > 0:
                        opened = True
                    elif opened:
                        inside = False
            if found:
                break
        if found:
            break
    _METHODS[key] = found
    return found


def computed(declaration: str) -> bool:
    """`private var selectionInk: Color { … }` is worked out, not passed in: never a parameter (plan 5 step 14 re-run).
    `var x: Int = 0 { didSet … }` is stored."""
    m = re.search(r"\bvar\s+\w+\s*:", declaration)
    if not m:
        return False
    rest = declaration[m.end():]
    brace = rest.find("{")
    return brace >= 0 and "=" not in rest[:brace]


def owner_of(cx: Cx, c: dict) -> tuple[str | None, bool]:
    """The type whose stored property the name is, and whether that type is a `View` (its stored `let`/`var` is then a
    parameter; spec 6.2 "Component parameter"), from the declaration's file."""
    rel, line = c.get("definedIn"), c.get("line")
    if not rel or not line:
        return None, False
    p = Path(rel) if Path(rel).is_absolute() else cx.root / rel
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        return None, False
    bal = 0
    for i in range(line - 2, -1, -1):
        bal += lines[i].count("{") - lines[i].count("}")
        if bal > 0:
            m = re.search(r"\b(struct|class|enum|extension)\s+(\w+)[^{]*", lines[i])
            if not m or m.group(1) not in ("struct", "class"):
                return None, False
            return m.group(2), bool(re.search(r":[^{]*\bView\b", lines[i]))
    return None, False


APPLIED_HIDDEN = "Applied · not visible now"  # spec 6.6


def arithmetic_result(cx: Cx, expression: str) -> float | None:
    """Spec 6.2 "Arithmetic shows the result": from literals and known token values only (`Space.s3 + 16` = 28); None when
    a leaf is state, data or a metric."""
    values = {name: v for t in cx.token_types for name, v in
              ((f"{t['name']}.{m}", v) for m, v in (t.get("values") or {}).items())}

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            return -ev(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            a, b = ev(n.left), ev(n.right)
            return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b, ast.Div: a / b if b else None}[type(n.op)]
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            v = values.get(f"{n.value.id}.{n.attr}")
            if v is None:
                raise ValueError
            return v
        raise ValueError
    try:
        r = ev(ast.parse(expression.replace("_", ""), mode="eval"))
    except (ValueError, SyntaxError, TypeError, ZeroDivisionError):
        return None
    return None if r is None else round(r, 4)


def mark_branches(out: list[dict], answers: dict[str, str], key_of) -> None:
    """Spec 6.6 / H4: each branch row says whether it is on screen, from the recorder's answer for its condition."""
    for r in out:
        b = r.get("branch")
        if not b or not b.get("line"):
            continue
        a = answers.get(key_of(b["line"], b["column"]))
        if a in ("true", "false"):
            r["branchMark"] = "showing" if (a == "true") == (b["branch"] == "then") else "hidden"
        elif a == "mixed":
            r["branchMark"] = "differs"  # slice 9 step 5 (#37 Q2): copies evaluate it both ways; the mark is per site
        else:
            r["branchMark"] = "unknown"


def rows(cx: Cx, leaves: list[dict]) -> list[dict]:
    """Every row, editable first (spec 6.8); a read-only row keeps its place among the read-only ones."""
    out = [row(cx, leaf) for leaf in leaves]
    for r in out:
        if r.get("arithmetic"):
            res = arithmetic_result(cx, r["arithmetic"]["expression"])
            if res is not None:
                r["result"] = int(res) if res == int(res) else res
    for r in out:  # said once, on the view's first editable font row
        if not r["readOnly"] and (r.get("family") in FONT_FAMILIES or r.get("modifier") in ("font", "fontWeight")):
            r["note"] = NOTE_RELOADS
            break
    return [r for r in out if not r["readOnly"]] + [r for r in out if r["readOnly"]]


def allowed(r: dict, value: str) -> str | None:
    """Why `value` can't be written to this row, or None. The page offers only these; the helper checks again."""
    if r.get("readOnly") and r.get("control") != "segments":
        return r.get("hint") or "this value can't be edited here"
    control = r.get("control")
    if control == "number":
        if number(value) is not None:
            return None
        if any(s["value"] == value for s in r.get("shortcuts") or []) or value in (r.get("familyTokens") or []):
            return None
        return f"`{value}` isn't a number"
    if control in ("tokens", "system"):
        if any(o["value"] == value for o in r.get("options") or []):
            return None
        return f"`{value}` isn't one of the {r['label'].lower()} values offered here"
    return None
