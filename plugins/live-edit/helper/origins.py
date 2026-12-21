"""Each row's value origin (slice 7 step 5; map #7, #8, #10, #11).

For a selected view, `props(...)` gives its kind's property set (`kinds`), each row with its value and where that value
comes from:

- `line`: the selection's own line (the row is today's row for that leaf);
- `inside`: the selection's ButtonStyle `makeBody`, its component's `body`, its Button `label` (traced by syntax from the
  label, #11's gap), or a custom modifier's body (`modifier`);
- `metric`: a `*Metrics` constant, reached from any of those;
- `above`: an ancestor's modifier or an environment setter, named by the runtime's taps (step 3);
- `default`: an environment key's default, or the system's.

The candidates inside come from the layers under the selection (#11), the manifest's tags in a Button's label, and the
syntax index (#5); the runtime's taps pick among them for inherited values. Nothing here writes: in 7a every row that isn't
the selection's own line is read-only (rule 46), with its origin line.

Every string marked draft goes through step 11's string review (rule 44).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import kinds
from .envkeys import O_UNTRACED

# Origin lines under a row (#8 §2, the prototype's variant 1). The approved English (step 11).
O_IN = "In `{owner}` · {where} · used {n}"  # final (slice 7)
O_IN_LABEL = "In its label · {where}"  # final (slice 7): a Button's label, written where the Button is (#11)
O_METRIC = "`{name}` · {where} · used {n}"  # final (slice 7)
O_SET_BY = "Set by `{name}()` · used {n}"  # final (slice 7)
O_INHERITED = "Inherited: `{key}` is set at {where}"  # final (slice 7)
O_INHERITED_UNKNOWN = "Inherited; the panel can't tell from where"  # final (slice 7)
O_DEFAULT_OF = "Default of `{key}` (`{default}`)"  # final (slice 7)
O_DEFAULT_SYSTEM = "System default"  # final (slice 7)
O_COUNTING = "Counting uses…"  # final (slice 7) (rule 41)
V_DEFAULT = "Default"  # final (slice 7): an unset row whose value the runtime can't tell (#7 §6)
V_MEASURED = "{v:g} pt, measured"  # final (slice 7)
V_WORKED_OUT = "—"  # final (slice 7): a value a custom modifier works out, not written anywhere
# Read-only reasons (#8 §4).
R_EXPRESSION = "comes from an expression"  # final (round 2), as fields.R_EXPRESSION
R_METRIC_EXPRESSION = "a constant that is an expression"  # final (round 2), as fields.R_METRIC_EXPRESSION
R_NEGATED = "a negated token"  # final (slice 7)
R_WORKED_OUT = "worked out by `{name}` from {source}"  # final (slice 7) (#10 §3)
R_DIFFERS = "differs between copies"  # final (slice 7) (finding 3)
R_READ_SIDE = "To change it, use Ask Claude… in the ⋯ menu"  # final (slice 7) (7a, rule 46)
# The page's own words for the property rows (step 10). `page.js` holds no draft string (its round is done), so the helper
# sends these with each answer.
UI_MORE = "More ({n})"  # final (slice 7): the fold that holds the kind's "More" rows nothing sets (#7 §4)
UI_ASK = "Ask Claude…"  # final (slice 7): a row's ⋯ item, a request with the row's value and origin (step 9)
UI_GO = "select its layer"  # final (slice 7): said after the origin link's place ("PillPicker.swift:281, select its layer")
UI_WHEN = "when {condition}"  # final (slice 7): a branch of a ternary
UI_FOR = "for {cases}"  # final (slice 7): a style's value per variant ("for `.small`")
UI = {"more": UI_MORE, "ask": UI_ASK, "go": UI_GO, "when": UI_WHEN, "forCases": UI_FOR, "readSide": R_READ_SIDE}

LOCAL = {"padding", "width", "height", "background", "opacity", "offset", "shadow", "border", "clipRadius", "radius", "fill",
         "stroke", "gap", "stackAlignment", "fit"}  # set on the view's own box: only a body's root sets the selection's
NONE_VALUES = {"padding": "0", "offset": "0", "opacity": "1", "shadow": "None", "border": "None", "clipRadius": "None",
               "background": "None", "lineLimit": "None", "tracking": "0", "italic": "Off", "case": "None",
               "truncation": "Tail", "shrink": "1", "gap": "Default"}


def uses_text(n: int | None) -> str:
    return "" if n is None else (f"{n} time" if n == 1 else f"{n} times")


def tidy(text: str) -> str:
    """An origin line whose use count isn't known drops its " · used" part."""
    return text[: -len(" · used ")] if text.endswith(" · used ") else text


def short(rel: str, line: int | None) -> str:
    return f"{Path(rel).name}:{line}" if line else Path(rel).name


@dataclass
class Sources:
    """What resolving one selection's origins reads. Everything but the selection itself may be missing: no runtime (no
    taps, no layers), an index still being built."""
    rel: str
    line: int
    column: int
    key: str
    name: str
    leaves: list[dict]
    root: Path
    index: object = None  # index.Index (entry, report), or None while it is built
    leaves_at: Callable[[str, int, int], list[dict] | None] = lambda rel, line, col: None
    manifest: dict = field(default_factory=dict)  # tag key → manifest entry (path, line, column, name)
    under: list[dict] | None = None  # the layers under the selection, tree order: {key, name, depth}
    env: dict | None = None  # the taps' answer for every key (`insp env`'s `keys`), or None
    untraced: bool = False  # the app is built without the taps (step 13): inherited values can't be traced
    rect: list[float] | None = None  # the selection's rect
    line_rows: dict = field(default_factory=dict)  # leaf id → today's row (fields.row), when classified
    chain: list[dict] | None = None  # the selection's modifiers (the generator's `fields` chain), when read
    above: list[dict] | None = None  # the layers around the selection, nearest first: {key, name} (step 8's overrides)
    fields_at: Callable[[str, int, int], dict | None] = lambda rel, line, col: None  # the generator's `fields` answer there

    def report(self) -> dict:
        return (getattr(self.index, "report", None) or {}) if self.index is not None else {}

    def entry(self, name: str) -> dict | None:
        return (self.report().get("names") or {}).get(name)

    def file(self, rel: str) -> dict:
        return (self.report().get("files") or {}).get(rel) or {}

    def text(self, rel: str) -> list[str]:
        try:
            return (self.root / rel).read_text(encoding="utf-8", errors="ignore").split("\n")
        except OSError:
            return []


# MARK: - The set


def props(src: Sources) -> dict:
    """The selection's kind and its rows, each with value and origin."""
    kind = kinds.kind_of(src.name)
    report = src.report()
    applied = applied_modifiers(src)
    font_mod = next((m for m in applied if m["entry"].get("font")), None)
    line_prop = "lineHeight" if (font_mod and kinds.takes_line_height(font_mod["params"])) else "lineSpacing"
    on_line = line_props(src, kind, font_mod)
    inside = inside_props(src, kind) if kind in ("control", "component") else {}
    out = []
    for pid, more in kinds.props_for(kind, line_prop):
        p = kinds.PROPS[pid]
        row = {"prop": pid, "label": p.label, "group": p.group, "more": more}
        if pid in on_line:
            row.update(on_line[pid])
        elif any(pid in m["sets"] for m in applied):
            row.update(modifier_origin(src, next(m for m in applied if pid in m["sets"]), pid, font_mod))
        elif pid in inside:
            row.update(inside[pid])
        else:
            row.update(unset(src, pid, p))
        out.append(row)
    if kind == "component":  # a component whose body is a stack offers the stack's rows, set in its body (#10)
        for pid in ("gap", "stackAlignment"):
            if pid in inside:
                p = kinds.PROPS[pid]
                out.insert(0 if pid == "gap" else 1, {"prop": pid, "label": p.label, "group": p.group, "more": False,
                                                      **inside[pid]})
    return {"ok": True, "kind": kind, "lineRow": line_prop, "props": out, "counting": not report,
            "taps": src.env is not None, "styledBy": styled_list(applied), "ui": UI}


# MARK: - Set on the selection's line


def line_props(src: Sources, kind: str, font_mod: dict | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    groups: dict[str, list[dict]] = {}
    for lf in src.leaves:
        pid = kinds.prop_of(lf, kind)
        if pid:
            groups.setdefault(pid, []).append(lf)
    if font_mod:
        for pid, lfs in kinds.font_args(font_mod["params"], src.leaves, font_mod["name"]).items():
            groups.setdefault(pid, lfs)
    for pid, lfs in groups.items():
        row = {"set": "line", "value": value_of(lfs), "fields": [lf["id"] for lf in lfs], "readOnly": False}
        via = font_mod["name"] if font_mod and lfs[0].get("modifier") == font_mod["name"] else None
        if via:
            row["via"] = via
        here = {"kind": "line", "path": src.rel, "line": lfs[0].get("line")}
        if has_sides(lfs):
            with_sides(src, src.rel, row, lfs, here)
        else:
            resolved = resolve_value(src, src.rel, lfs, owner=None) if one_text(lfs) else None
            if resolved:
                row.update(resolved)
            else:
                row["origin"] = here
        lr = src.line_rows.get(lfs[0]["id"])
        if lr is not None:
            row["readOnly"] = bool(lr.get("readOnly")) or bool(row.get("hint") and row.get("readOnly"))
            if lr.get("hint") and not row.get("hint"):
                row["hint"] = lr["hint"]
        branches(row, lfs, src, src.rel)
        out[pid] = row
    return out


def value_of(lfs: list[dict]) -> str:
    if lfs and all(any(p.get("kind") == "arithmetic" for p in lf.get("parents") or []) for lf in lfs):
        rebuilt = arithmetic(lfs)
        if rebuilt:
            return rebuilt
    texts = []
    for lf in lfs:
        if lf["text"] not in texts:
            texts.append(lf["text"])
    return " / ".join(texts)


def arithmetic(lfs: list[dict]) -> str | None:
    """`a + 2 * b` again from its leaves: the id's `/l`/`/r` steps are the path in the expression, the parents its
    operators, outermost first."""
    nodes = {}
    for lf in lfs:
        steps = [x for x in str(lf["id"]).split("/")[1:] if x in ("l", "r")]
        ops = [p.get("fixed") for p in lf.get("parents") or [] if p.get("kind") == "arithmetic"]
        if len(ops) != len(steps):
            return None
        nodes[tuple(steps)] = (lf["text"], ops)

    def build(path: tuple) -> str | None:
        if path in nodes:
            return nodes[path][0]
        under = [v for k, v in nodes.items() if k[: len(path)] == path and len(k) > len(path)]
        if not under:
            return None
        left, right = build(path + ("l",)), build(path + ("r",))
        if left is None or right is None:
            return None
        op = under[0][1][len(path)]
        inner = lambda t, k: f"({t})" if (k in nodes) is False and op in ("*", "/") else t  # noqa: E731
        return f"{inner(left, path + ('l',))} {op} {inner(right, path + ('r',))}"

    return build(())


def branches(row: dict, lfs: list[dict], src: "Sources | None" = None, rel: str | None = None) -> None:
    """A value written as a ternary is its branch rows (finding 3: a branch mark is per site, so per copy only where the
    runtime knows; else "differs between copies"). Each branch names its own origin (a metric, a key)."""
    bs = []
    for lf in lfs:
        t = next((p for p in reversed(lf.get("parents") or []) if p["kind"] == "ternary"), None)
        if t:
            b = {"branch": t.get("branch") or ("then" if str(lf["id"]).endswith("/t") else "else"),
                 "condition": t.get("fixed"), "text": lf["text"], "field": lf["id"]}
            r = resolve_value(src, rel, [lf], None) if src is not None else None
            if r and r.get("origin"):
                b["origin"] = r["origin"]
            bs.append(b)
    if bs:
        row["branches"] = bs
        row.setdefault("note", R_DIFFERS)


def one_text(lfs: list[dict]) -> bool:
    return len({lf["text"] for lf in lfs}) == 1


def has_sides(lfs: list[dict]) -> bool:
    return any(lf.get("family") == "edges" for lf in lfs)


def with_sides(src: Sources, rel: str, row: dict, lfs: list[dict], here: dict, inside: bool = False) -> None:
    """Padding written per side (`.padding(.horizontal, gutter).padding(.top, Metrics.scrollTop)`): a side row each, with
    its own value and origin (#11: the sides inherit `contentMargin`, the top doesn't)."""
    groups: dict[str, list[dict]] = {}
    for lf in lfs:
        groups.setdefault(str(lf["id"]).split(".")[0], []).append(lf)
    sides = []
    for g in groups.values():
        edges = next((lf["text"] for lf in g if lf.get("family") == "edges"), None)
        amount = [lf for lf in g if lf.get("family") != "edges"]
        side = {"edges": (edges or ".all").lstrip("."), "value": value_of(amount) if amount else V_DEFAULT,
                "fields": [lf["id"] for lf in amount]}
        traced = trace_member(src, rel, amount[0]["text"]) if inside and len(amount) == 1 else None
        if traced:
            side.update(value=traced["value"], branches=traced["branches"])
            if traced["case"] is None:
                side["note"] = R_DIFFERS
            amount = [dict(amount[0], text=traced["value"])]
        resolved = resolve_value(src, rel, amount, owner=None) if amount and one_text(amount) else None
        side.update(resolved or {"origin": dict(here, line=traced["line"] if traced else g[0].get("line"))})
        if not traced:
            branches(side, amount, src, rel)
        sides.append(side)
    row["sides"] = sides
    row["value"] = " · ".join(f"{sd['edges']} {sd['value']}" for sd in sides)
    texts = {(sd.get("origin") or {}).get("text") for sd in sides}
    row["origin"] = sides[0]["origin"] if len(texts) == 1 else here
    if any(sd.get("readOnly") for sd in sides):
        row["readOnly"] = True


def trace_member(src: Sources, rel: str, text: str) -> dict | None:
    """A style's `size.height`: the stored property `size` of an enum type, whose computed `height` is a ternary or a
    switch over its cases. The case the selection uses (`CompactButtonStyle(size: .small)`, else the init's default) picks
    the branch showing (#9)."""
    m = re.fullmatch(r"([a-z_]\w*)\.([a-z_]\w*)", text.strip())
    if not m:
        return None
    base, member = m.groups()
    lines = src.text(rel)
    joined = "\n".join(lines)
    tm = re.search(r"\b(?:let|var)\s+" + re.escape(base) + r"\s*:\s*([A-Z][\w.]*)", joined)
    if not tm:
        return None
    typ = tm.group(1).split(".")[-1]
    em = re.search(r"\b(?:enum|struct)\s+" + re.escape(typ) + r"\b", joined)
    start = joined[: em.start()].count("\n") if em else 0
    decl = None
    for i in range(start, len(lines)):
        if re.search(r"\bvar\s+" + re.escape(member) + r"\s*:\s*[^{=]+\{", lines[i]):
            decl = i + 1
            break
    if decl is None:
        return None
    end = extent(lines, decl, 1)
    body = "\n".join(lines[decl - 1: end])
    body = body[body.index("{", re.search(r"\bvar\s+" + re.escape(member), body).end()) + 1: body.rindex("}")].strip()
    cases = re.findall(r"^\s*case\s+(\w+)\s*$", "\n".join(lines[start: extent(lines, start + 1, 1)]), re.M) if em else []
    arms: list[tuple[list[str], str]] = []
    tern = split_ternary(body)
    if tern:
        cond, a, b = tern
        cm = re.fullmatch(r"self\s*==\s*\.(\w+)", cond.strip())
        if not cm:
            return None
        arms = [([cm.group(1)], a), ([c for c in cases if c != cm.group(1)] or ["other"], b)]
    else:
        for cm in re.finditer(r"case\s+((?:\.\w+\s*,?\s*)+):\s*([^\n]+)", body):
            arms.append(([c.strip().lstrip(".") for c in cm.group(1).split(",") if c.strip()], cm.group(2).strip()))
        if not arms:
            return None
    sel = "\n".join(src.text(src.rel)[src.line - 1: extent(src.text(src.rel), src.line, src.column)])
    um = re.search(r"\b" + re.escape(base) + r"\s*:\s*\.(\w+)", sel)
    dm = re.search(r"\b" + re.escape(base) + r"\s*:\s*" + re.escape(typ) + r"\s*=\s*\.(\w+)", joined)
    named = [c for c in re.findall(r"\.(\w+)\b", sel) if c in cases] if cases else []
    case = um.group(1) if um else (named[0] if len(set(named)) == 1 else (dm.group(1) if dm else None))
    branches_ = [{"branch": " / ".join("." + c for c in cs), "text": " ".join(t.split()),
                  "showing": None if case is None else case in cs} for cs, t in arms]
    showing = next((b for b in branches_ if b["showing"]), None)
    return {"value": showing["text"] if showing else " / ".join(b["text"] for b in branches_), "branches": branches_,
            "line": decl, "case": case}


def split_ternary(expr: str) -> tuple[str, str, str] | None:
    """`a ? b : c` at the top level (not inside brackets or strings), else None."""
    depth, q, colon = 0, None, None
    clean = re.sub(r'"(?:\\.|[^"\\])*"', lambda m: "_" * len(m.group(0)), expr)
    for i, ch in enumerate(clean):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and ch == "?" and q is None and i + 1 < len(clean) and clean[i + 1] in " \n":
            q = i
        elif depth == 0 and ch == ":" and q is not None:
            colon = i
            break
    if q is None or colon is None:
        return None
    return expr[:q].strip(), expr[q + 1: colon].strip(), expr[colon + 1:].strip()


# MARK: - A value's own origin: a metric, an environment key, an expression


def metric_name(src: Sources, rel: str, text: str) -> str | None:
    """`InsetRowMetrics.verticalPadding` (or `Self.x` / `x` inside a `*Metrics` type of `rel`) when the index has it."""
    t = text.lstrip("-").strip()
    names = src.report().get("names") or {}
    if not re.fullmatch(r"[A-Z]\w*(?:\.\w+)+", t):
        return None
    parts = t.split(".")
    while len(parts) >= 2:  # `SnapshotHeaderMetrics.arrow.width` is a member of the constant `SnapshotHeaderMetrics.arrow`
        c = ".".join(parts)
        if f"{c}@{rel}" in names:
            return f"{c}@{rel}"
        if c in names and names[c].get("kind") == "metric":
            return c
        parts.pop()
    return None


def env_reader(src: Sources, rel: str, text: str) -> str | None:
    """The environment key a bare name reads in `rel` (`gutter` ← `@Environment(\\.contentMargin) var gutter`)."""
    if not re.fullmatch(r"(?:self\.)?\w+", text):
        return None
    name = text.split(".")[-1]
    for r in src.file(rel).get("envReaders") or []:
        if r.get("variable") == name:
            return r.get("key")
    return None


def resolve_value(src: Sources, rel: str, lfs: list[dict], owner: dict | None) -> dict | None:
    """The origin a value's own text leads to, past where it is written: a metric's declaration, or an environment key's
    setter or default. None when the value is the literal or token written there."""
    text = lfs[0]["text"]
    m = metric_name(src, rel, text)
    if m:
        e = src.entry(m) or {}
        drel, dline = e.get("decl", ":").rsplit(":", 1)
        decl = next((x for x in src.file(drel).get("metrics") or []
                     if f"{x.get('type')}.{x.get('name')}" == m.split("@")[0]), {})
        row = {"set": "metric", "metric": m.split("@")[0], "decl": decl.get("value"),
               "origin": {"kind": "metric", "name": m.split("@")[0], "path": drel, "line": int(dline),
                          "uses": e.get("count"),
                          "text": tidy(O_METRIC.format(name=m.split("@")[0], where=short(drel, int(dline)),
                                                       n=uses_text(e.get("count"))))}}
        if text.startswith("-"):
            row.update(readOnly=True, hint=R_NEGATED)
        elif decl.get("kind") == "expression":
            row.update(readOnly=True, hint=R_METRIC_EXPRESSION)
        return row
    key = env_reader(src, rel, text)
    if key:
        return env_key_origin(src, key)
    if text.startswith("-") and re.fullmatch(r"-\s*[A-Z.]\w*(?:\.\w+)*", text):
        return {"readOnly": True, "hint": R_NEGATED}
    return None


def env_key_origin(src: Sources, key: str) -> dict:
    """An app's environment key read where the value is used: its setter above, or its default (#8 §2)."""
    e = src.entry(key) or {}
    default = e.get("defaultValue")
    a = (src.env or {}).get(key)
    row: dict = {"envKey": key}
    if a and a.get("text") not in (None, "unread"):
        row["effective"] = a.get("text")
    if a is None or "setAt" not in a:
        row["origin"] = {"kind": "above", "key": key, "text": O_INHERITED_UNKNOWN}
    elif a["setAt"] == "default":
        row["origin"] = {"kind": "default", "key": key, "default": default,
                         "text": O_DEFAULT_OF.format(key=key, default=default) if default else O_DEFAULT_SYSTEM}
    else:
        at = tag_place(src, a["setAt"])
        row["origin"] = {"kind": "above", "key": key, "tag": a["setAt"], **at,
                         "text": O_INHERITED.format(key=key, where=short(at.get("path", ""), at.get("line")))}
    row["set"] = row["origin"]["kind"]
    row["readOnly"] = True
    return row


def tag_place(src: Sources, tag: str) -> dict:
    """A tag key's file and line, from the manifest (or from the key itself)."""
    e = src.manifest.get(tag)
    if e:
        return {"path": e.get("path"), "line": e.get("line")}
    try:
        f, line, _ = tag.rsplit(":", 2)
        return {"path": f, "line": int(line)}
    except ValueError:
        return {}


# MARK: - Custom modifiers applied on the line (#10)

_CALL_PROPS = {"font": ["font", "size", "weight"], "fontWeight": ["weight"], "lineSpacing": ["lineSpacing"],
               "padding": ["padding"], "foregroundStyle": ["colour"], "foregroundColor": ["colour"],
               "background": ["background"], "frame": ["width", "height"], "offset": ["offset"],
               "opacity": ["opacity"], "shadow": ["shadow"], "cornerRadius": ["clipRadius"], "clipShape": ["clipRadius"],
               "tracking": ["tracking"], "kerning": ["tracking"], "lineLimit": ["lineLimit"],
               "multilineTextAlignment": ["alignment"], "overlay": [], "alignmentGuide": []}


def applied_modifiers(src: Sources) -> list[dict]:
    """The custom modifiers called on the selection's line (`typeStyle(…)`, `capMiddle(…)`), with what each sets."""
    out, seen = [], set()
    names = src.report().get("names") or {}
    for lf in src.leaves:
        name = lf.get("modifier") or ""
        e = names.get(name)
        if not e or e.get("kind") != "modifier" or name in seen:
            continue
        seen.add(name)
        drel, dline = e["decl"].rsplit(":", 1)
        decl = next((m for m in src.file(drel).get("modifiers") or [] if m.get("name") == name), {})
        out.append({"name": name, "entry": e, "decl": decl, "path": drel, "line": int(dline),
                    "params": decl.get("params") or [], "sets": sets_of(src, decl)})
    if src.chain is not None:  # the selection's own modifiers: one with no arguments (`.capMiddle()`) has no leaf
        for c in src.chain:
            name = c.get("name") or ""
            e = names.get(name)
            if not e or e.get("kind") != "modifier" or name in seen:
                continue
            seen.add(name)
            drel, dline = e["decl"].rsplit(":", 1)
            decl = next((m for m in src.file(drel).get("modifiers") or [] if m.get("name") == name), {})
            out.append({"name": name, "entry": e, "decl": decl, "path": drel, "line": int(dline),
                        "params": decl.get("params") or [], "sets": sets_of(src, decl)})
        return out
    # Without the chain, modifiers with no leaf on the line (no arguments: `.capMiddle()`) are found by the line's text.
    text = "\n".join(src.text(src.rel)[src.line - 1: src.line + 12])
    for name, e in names.items():
        if e.get("kind") == "modifier" and name not in seen and re.search(r"\.\s*" + re.escape(name) + r"\s*\(", text):
            if not uses_on_lines(e, src.rel, src.line, src.line + 12):
                continue
            seen.add(name)
            drel, dline = e["decl"].rsplit(":", 1)
            decl = next((m for m in src.file(drel).get("modifiers") or [] if m.get("name") == name), {})
            out.append({"name": name, "entry": e, "decl": decl, "path": drel, "line": int(dline),
                        "params": decl.get("params") or [], "sets": sets_of(src, decl)})
    return out


def sets_of(src: Sources, decl: dict, depth: int = 0) -> set[str]:
    """The rows a custom modifier's body sets: its SwiftUI calls, and through another custom modifier it calls
    (`stepTitle` calls `typeStyle`, which sets the font and the line spacing)."""
    out: set[str] = set()
    names = src.report().get("names") or {}
    for c in decl.get("calls") or []:
        if c in _CALL_PROPS:
            out |= set(_CALL_PROPS[c])
            continue
        e = names.get(c)
        if depth < 3 and e and e.get("kind") == "modifier":
            drel = e["decl"].rsplit(":", 1)[0]
            inner = next((m for m in src.file(drel).get("modifiers") or [] if m.get("name") == c), {})
            out |= sets_of(src, inner, depth + 1)
            if e.get("font"):
                out |= {"font", "size", "weight"}
    return out


def uses_on_lines(e: dict, rel: str, first: int, last: int) -> bool:
    for at in e.get("uses") or []:
        r, ln, _ = at.rsplit(":", 2)
        if r == rel and first <= int(ln) <= last:
            return True
    return False


def modifier_origin(src: Sources, m: dict, pid: str, font_mod: dict | None) -> dict:
    """A row a custom modifier sets on the selection, not through one of its arguments: "Set by `typeStyle()`". A value it
    works out from its arguments is read-only (#10 §3)."""
    n = m["entry"].get("count")
    row = {"set": "modifier", "readOnly": True,
           "origin": {"kind": "modifier", "name": m["name"], "path": m["path"], "line": m["line"], "uses": n,
                      "text": tidy(O_SET_BY.format(name=m["name"], n=uses_text(n)))}}
    if m["params"]:
        source = "its arguments"
        if font_mod is m and kinds.takes_line_height(m["params"]) and pid in ("lineSpacing", "padding"):
            source = kinds.PROPS["lineHeight"].label
        row["hint"] = R_WORKED_OUT.format(name=m["name"], source=source)
    else:
        row["hint"] = R_READ_SIDE
    row["value"] = effective(src, pid) or V_WORKED_OUT
    return row


# MARK: - Inside the selection: its style, component body, label (#8, #11)


def inside_props(src: Sources, kind: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for cand in candidates(src):
        lfs = src.leaves_at(cand["path"], cand["line"], cand["column"]) or []
        groups: dict[str, list[dict]] = {}
        for lf in lfs:
            pid = kinds.prop_of(lf, kinds.kind_of(cand.get("name")))
            if pid:
                groups.setdefault(pid, []).append(lf)
        for pid, plfs in groups.items():
            if pid in out:
                continue
            if pid in kinds.EVERY + kinds.EVERY_MORE and not cand["root"]:
                continue  # a view deeper inside sets its own box, not the selection's
            out[pid] = inside_row(src, cand, plfs)
    return out


def inside_row(src: Sources, cand: dict, lfs: list[dict]) -> dict:
    owner = cand["owner"]
    n = (src.entry(owner["name"]) or {}).get("count") if owner.get("name") else None
    line = lfs[0].get("line") or cand["line"]
    text = (O_IN_LABEL.format(where=short(cand["path"], line)) if owner.get("what") == "label"
            else tidy(O_IN.format(owner=owner.get("name") or Path(cand["path"]).stem, where=short(cand["path"], line),
                                  n=uses_text(n))))
    row = {"set": "inside", "value": value_of(lfs), "readOnly": True, "hint": R_READ_SIDE,
           "origin": {"kind": "inside", "what": owner.get("what"), "owner": owner.get("name"), "path": cand["path"],
                      "line": line, "uses": n, "tag": cand.get("key"), "text": text},
           # step 8: the tagged view the value is written on, and its leaves there (an origin edit writes them)
           "at": {"path": cand["path"], "line": cand["line"], "column": cand.get("column"), "key": cand.get("key")},
           "fields": [lf["id"] for lf in lfs]}
    if not src.report() and owner.get("what") != "label":
        row["origin"]["text"] = O_COUNTING
    if has_sides(lfs):
        here = row["origin"]
        with_sides(src, cand["path"], row, lfs, here, inside=True)
        for sd in row["sides"]:
            o = sd.get("origin") or {}
            if o.get("kind") == "line":
                sd["origin"] = dict(here, line=o.get("line") or here.get("line"),
                                    text=tidy(O_IN.format(owner=owner.get("name") or Path(cand["path"]).stem,
                                                          where=short(cand["path"], o.get("line") or here.get("line")),
                                                          n=uses_text(n))) if owner.get("what") != "label"
                                    else O_IN_LABEL.format(where=short(cand["path"], o.get("line") or here.get("line"))))
        row["origin"] = row["sides"][0]["origin"] if len({(sd["origin"] or {}).get("text") for sd in row["sides"]}) == 1 \
            else here
        row["readOnly"] = True
        return row
    traced = trace_member(src, cand["path"], lfs[0]["text"]) if len(lfs) == 1 else None
    if traced:
        row["value"] = traced["value"]
        row["branches"] = traced["branches"]
        if traced["case"] is None:
            row["note"] = R_DIFFERS
        row["origin"]["line"] = traced["line"]
        row["origin"]["text"] = tidy(O_IN.format(owner=owner.get("name") or Path(cand["path"]).stem,
                                                 where=short(cand["path"], traced["line"]), n=uses_text(n)))
        lfs = [dict(lfs[0], text=traced["value"])]
    resolved = resolve_value(src, cand["path"], lfs, owner) if one_text(lfs) else None
    if resolved:
        resolved.setdefault("readOnly", True)
        if "hint" not in resolved:
            resolved["hint"] = R_READ_SIDE
        row.update(resolved)
    elif lfs[0].get("kind") in ("call", "arithmetic", "expression") or \
            any(p.get("kind") == "arithmetic" for p in lfs[0].get("parents") or []):
        row["hint"] = R_EXPRESSION
    if not traced:
        branches(row, lfs, src, cand["path"])
    return row


def candidates(src: Sources) -> list[dict]:
    """The tagged views inside the selection that can set its values, outermost first: the layers under it that sit in a
    style's `makeBody`, a component's `body` or a custom modifier's body, and the tags in its Button `label`, traced by
    syntax (#11: the label's container has no layer). `root` marks the first view of each body or label: only it sets the
    selection's own box."""
    out, seen = [], set()
    owners_seen: set[tuple] = set()
    own = owner_of(src, src.rel, src.line)

    def add(key: str, depth: float, name: str | None = None, label: bool = False) -> None:
        e = src.manifest.get(key)
        if not e or key == src.key or key in seen:
            return
        rel, line = e.get("path"), e.get("line")
        owner = LABEL if label else owner_of(src, rel, line)
        if owner is None:
            return
        seen.add(key)
        if own is not None and rel == src.rel and owner.get("name") == own.get("name") \
                and owner.get("what") == own.get("what"):
            owner = LABEL  # written where the selection is
        if not direct(src, owner):
            return  # a component drawn inside the selection sets its own box and text, not the selection's
        okey = (owner.get("what"), owner.get("name"), rel, owner.get("range") and tuple(owner["range"]))
        root = okey not in owners_seen
        owners_seen.add(okey)
        out.append({"key": key, "path": rel, "line": line, "column": e.get("column"), "name": name or e.get("name"),
                    "depth": depth, "owner": owner, "root": root})

    tags = body_tags(src)
    if tags:  # the body's outermost view: the runtime folds it into the component's own layer
        add(tags[0]["key"], 0.5, tags[0].get("name"))
    under = src.under if src.under is not None else tags[1:]
    for layer in under:
        add(layer["key"], float(layer.get("depth") or 1), layer.get("name"))
    for key, depth in label_tags(src):
        add(key, depth, label=True)
    out += style_labels(src, out)
    out.sort(key=lambda c: c["depth"])
    # `root` again in depth order: the shallowest view of each owner.
    owners_seen.clear()
    for c in out:
        o = c["owner"]
        okey = (o.get("what"), o.get("name"), c["path"], o.get("range") and tuple(o["range"]))
        c["root"] = okey not in owners_seen
        owners_seen.add(okey)
    return out


LABEL = {"what": "label", "name": None, "range": None}  # a Button's label, read where the Button is written


def direct(src: Sources, owner: dict) -> bool:
    """Whether what a view inside the selection sets is the selection's: in its Button's label or style, or in the body of
    the component the selection is."""
    what = owner.get("what")
    if what in ("label", "buttonStyle"):
        return kinds.kind_of(src.name) == "control"
    if what == "component":
        return owner.get("name") == (src.name or "").split("<")[0]
    return False


def style_labels(src: Sources, cands: list[dict]) -> list[dict]:
    """`configuration.label` in a ButtonStyle's `makeBody`: where a style writes the Button's font, padding and height, on
    a view with no tag of its own. The style is the one a layer under the selection sits in, or the one applied on the
    selection's lines (`.buttonStyle(CompactButtonStyle(…))`), found by the index."""
    if kinds.kind_of(src.name) != "control":
        return []
    styles: dict[tuple, dict] = {}
    for c in cands:
        o = c["owner"]
        if o.get("what") == "buttonStyle" and o.get("range"):
            styles[(c["path"], tuple(o["range"]))] = o
    if src.index is not None and hasattr(src.index, "origin_candidates"):
        lines = src.text(src.rel)
        end = extent(lines, src.line, src.column) if lines else src.line
        for u in src.index.origin_candidates(src.rel, src.line, end).get("used") or []:
            if u.get("kind") != "buttonStyle":
                continue
            drel = u["decl"].rsplit(":", 1)[0]
            for st in src.file(drel).get("buttonStyles") or []:
                if st.get("name") == u["name"].split("@")[0] and st.get("makeBody"):
                    styles[(drel, tuple(st["makeBody"]))] = {"what": "buttonStyle", "name": st["name"],
                                                             "range": st["makeBody"]}
    out = []
    for (rel, (a, b)), owner in styles.items():
        lines = src.text(rel)
        for i in range(a - 1, min(b, len(lines))):
            col = lines[i].find("configuration.label")
            if col >= 0:
                out.append({"key": None, "path": rel, "line": i + 1, "column": col + 1, "name": "label", "depth": 0.5,
                            "owner": owner, "root": True})
    return out


def body_tags(src: Sources) -> list[dict]:
    """Without the runtime's layers: a component's body, by syntax. Its tags in reading order, the outermost first, the
    depth from the indentation."""
    if kinds.kind_of(src.name) != "component":
        return []
    e = src.entry(src.name.split("<")[0]) or {}
    if e.get("kind") != "component":
        return []
    drel = e["decl"].rsplit(":", 1)[0]
    comp = next((c for c in src.file(drel).get("components") or [] if c.get("name") == src.name.split("<")[0]), None)
    if not comp or not comp.get("body"):
        return []
    a, b = comp["body"]
    tags = sorted((v["line"], v["column"], k, v.get("name")) for k, v in src.manifest.items()
                  if v.get("path") == drel and a <= (v.get("line") or 0) <= b)
    if not tags:
        return []
    first = tags[0][1]
    return [{"key": k, "name": n, "depth": 1 + max(0, col - first) / 4} for _, col, k, n in tags]


def owner_of(src: Sources, rel: str | None, line: int | None) -> dict | None:
    """What a tag inside the selection sits in: a style's `makeBody`, a component's body, a custom modifier's body, or a
    type's member (a label property). None when it is none of these (the selection's own file's plain code)."""
    if not rel or not line:
        return None
    if src.index is not None and hasattr(src.index, "origin_candidates"):
        inside = src.index.origin_candidates(rel, line).get("inside") or []
        if inside:
            return inside[0]
    for c in src.file(rel).get("components") or []:
        if c.get("line") and c.get("end") and c["line"] <= line <= c["end"]:
            return {"what": "component", "name": c["name"], "range": [c["line"], c["end"]], "decl": f"{rel}:{c['line']}"}
    return None


# MARK: - A Button's label, by syntax (#11's gap)


def extent(lines: list[str], line: int, column: int) -> int:
    """The last line of the expression starting at line:column: its brackets balanced and its chain ended."""
    depth, i = 0, line - 1
    started = False
    while i < len(lines):
        s = lines[i] if i != line - 1 else lines[i][max(0, column - 1):]
        s = re.sub(r'"(?:\\.|[^"\\])*"', '""', s.split("//")[0])
        for ch in s:
            if ch in "([{":
                depth += 1
                started = True
            elif ch in ")]}":
                depth -= 1
        if started and depth <= 0:
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j >= len(lines) or not lines[j].strip().startswith("."):
                return i + 1
        i += 1
    return len(lines)


def label_tags(src: Sources) -> list[tuple[str, float]]:
    """For a Button selection: the tags in its `label:` closure, and in the same file's members the closure names
    (`label: { label }` → `private var label: some View { HStack { … }.padding(…) }`). Depth 1.5: inside the style's
    `makeBody` (depth 1), outside the views drawn inside the label."""
    if kinds.kind_of(src.name) != "control":
        return []
    lines = src.text(src.rel)
    if not lines:
        return []
    end = extent(lines, src.line, src.column)
    body = "\n".join(lines[src.line - 1: end])
    ranges: list[tuple[int, int]] = []
    # `Button(action:label:)`'s `label: { … }`, or `Button(action) { … }`: the trailing closure is the label.
    m = re.search(r"\blabel\s*:\s*\{", body) or re.search(r"\)\s*\{", body)
    if m:
        first = src.line + body[: m.start()].count("\n")
        ranges.append((first, end))
        closure = body[m.end():]
        for ident in set(re.findall(r"\b([a-z_]\w*)\b", closure)):
            decl = member_range(lines, ident)
            if decl:
                ranges.append(decl)
    keys = []
    prefix = src.key.rsplit(":", 2)[0]
    members = {ident for ident in re.findall(r"\b([a-z_]\w*)\b", body) if member_range(lines, ident)}
    for key, e in src.manifest.items():
        if e.get("path") != src.rel or key == src.key or not key.startswith(prefix):
            continue
        if e.get("name") in members:
            continue  # `{ label }`: a use of the member, whose own views are its tags
        ln = e.get("line") or 0
        if any(a <= ln <= b for a, b in ranges) and not (ln == src.line and e.get("column") == src.column):
            keys.append((ln, e.get("column") or 0, key))
    return [(k, 1.5 + i * 0.001) for i, (_, _, k) in enumerate(sorted(keys))]


def member_range(lines: list[str], ident: str) -> tuple[int, int] | None:
    """The lines of a `var <ident>: some View { … }` or `func <ident>(…) -> some View { … }` in the file."""
    pat = re.compile(r"^\s*(?:@\w+\s+)*(?:(?:private|fileprivate|internal|public)\s+)?(?:var\s+" + re.escape(ident)
                     + r"\s*:\s*some\s+View|func\s+" + re.escape(ident) + r"\s*\()")
    for i, s in enumerate(lines):
        if pat.match(s):
            return i + 1, extent(lines, i + 1, 1)
    return None


# MARK: - Not set: the effective value and where it comes from


def unset(src: Sources, pid: str, p: kinds.Prop) -> dict:
    """A row nothing on or inside the selection sets: its effective value, from the taps or the layer's rect, labelled by
    origin (#7 §6). Read-only in 7a (rule 46)."""
    row: dict = {"set": "unset", "readOnly": True}
    if pid in ("width", "height") and src.rect and len(src.rect) == 4:
        v = src.rect[2] if pid == "width" else src.rect[3]
        row.update(value=V_MEASURED.format(v=round(v, 1)), origin={"kind": "measured"})
        return row
    if p.env:
        a = (src.env or {}).get(p.env)
        if a is None:
            row.update(value=V_DEFAULT, origin={"kind": "unknown", **({"text": O_UNTRACED} if src.untraced else {})})
            return row
        row["value"] = effective(src, pid) or V_DEFAULT
        if a.get("setAt") == "default" or "setAt" not in a:
            row["origin"] = {"kind": "default", "text": O_DEFAULT_SYSTEM}
        elif a.get("where") == "inside":
            at = tag_place(src, a["setAt"])
            owner = owner_of(src, at.get("path"), at.get("line")) or {}
            n = (src.entry(owner.get("name") or "") or {}).get("count")
            text = tidy(O_SET_BY.format(name=owner["name"], n=uses_text(n)) if owner.get("what") == "modifier"
                        else O_IN.format(owner=owner.get("name") or Path(at.get("path") or "").stem,
                                         where=short(at.get("path") or "", at.get("line")), n=uses_text(n)))
            row.update(set="inside", origin={"kind": "inside", "owner": owner.get("name"), "what": owner.get("what"),
                                             "tag": a["setAt"], **at, "uses": n, "text": text})
            e = src.manifest.get(a["setAt"]) or {}
            if at.get("path") and e.get("column"):
                row["at"] = {"path": at["path"], "line": at.get("line"), "column": e["column"], "key": a["setAt"]}
        elif a.get("where") == "selection":
            row["origin"] = {"kind": "line", "path": src.rel, "line": src.line}
        else:
            at = tag_place(src, a["setAt"])
            row["set"] = "above"
            row["origin"] = {"kind": "above", "key": p.env, "tag": a["setAt"], **at,
                             "text": O_INHERITED.format(key=p.env, where=short(at.get("path") or "", at.get("line")))}
        row["hint"] = R_READ_SIDE
        return row
    row.update(value=NONE_VALUES.get(pid, V_DEFAULT), origin={"kind": "default", "text": O_DEFAULT_SYSTEM},
               hint=R_READ_SIDE)
    return row


def effective(src: Sources, pid: str) -> str | None:
    """The drawn value of an inherited row, from the taps (step 3)."""
    p = kinds.PROPS[pid]
    a = (src.env or {}).get(p.env or "")
    if not a:
        return None
    v = a.get("value") or {}
    if pid == "size":
        pts = v.get("points") if isinstance(v, dict) else None
        asked = (v.get("requested") or {}).get("size") if isinstance(v, dict) else None
        if asked is not None:
            return f"{asked:g}"
        return f"{pts:g}" if isinstance(pts, (int, float)) else None
    if pid == "weight":
        if isinstance(v, dict):
            return (v.get("requested") or {}).get("weight") or v.get("weight")
        return None
    if pid == "font":
        if isinstance(v, dict):
            name = (v.get("requested") or {}).get("name") or v.get("family") or a.get("text")
            # Step 12 (Maccy): the system font's family is a private name (".AppleSystemUIFont"); say "system", as the row
            # does once `.font(.system(size:))` is written.
            return "system" if isinstance(name, str) and name.startswith(".") else name
        return a.get("text")
    if pid == "colour" and isinstance(v, dict) and v.get("hex"):
        return v["hex"]
    return a.get("text")


# MARK: - What Claude is told (step 9, 7a): the selection line's custom modifiers, and "Ask Claude…" from a row

STYLED_BY = ", styled by {mods}"  # final (slice 7): added to the selection line (step 9)
STYLED_ONE = "`{name}({args})` (`{where}`)"  # final (slice 7)
ASK_ROW = "Change the {label} of this {name} (`{where}`). {now}{origin}{rest}Change it to: {new}"  # final (slice 7)
A_NOW = "It's {value} now. "  # final (slice 7)
A_NONE = "It has none now. "  # final (slice 7): an unset row shown as "None"
A_USED = ", used {n}"  # final (slice 7)
A_PLACES = " ({places})"  # final (slice 7): where the shared value is used
A_MORE = "and {n} more"  # final (slice 7)
A_LINE = "It's set on this view's own line, `{where}`. "  # final (slice 7)
A_METRIC = "It comes from `{name}` (`{where}`){used}{places}. "  # final (slice 7)
A_INSIDE = "It's set inside `{owner}` (`{where}`){used}. "  # final (slice 7)
A_LABEL = "It's set in this Button's label (`{where}`). "  # final (slice 7)
A_CANT_FIND = "It's set inside `{owner}`, but the panel can't find the line. It may be at {places}. "  # final (slice 7)
A_MODIFIER = "It's set by `{name}()` (`{where}`){used}. "  # final (slice 7)
A_INHERITED = "It's inherited: `{key}` is set at `{where}`. "  # final (slice 7)
A_INHERITED_UNKNOWN = "It's inherited, and the panel can't tell from where. "  # final (slice 7)
A_DEFAULT_OF = "It's the default of `{key}` (`{default}`){decl}. "  # final (slice 7)
A_DECLARED = ", declared at `{where}`"  # final (slice 7)
A_DEFAULT = "Nothing sets it; it's the system's default. "  # final (slice 7)
A_MEASURED = "Nothing sets it; the panel measured it on screen. "  # final (slice 7)
A_UNKNOWN = "The panel can't tell where it comes from. "  # final (slice 7)
A_BRANCHES = "It differs by branch: {branches}. "  # final (slice 7)
A_SIDES = "Per side: {sides}. "  # final (slice 7)
A_READ_ONLY = "The panel can't change it here: {hint}. "  # final (slice 7)
PLACES_SHOWN = 5


def styled_list(applied: list[dict]) -> list[dict]:
    return [{"name": m["name"], "path": m["path"], "line": m["line"], "uses": m["entry"].get("count"),
             "params": bool(m["params"])} for m in applied]


def styled_by(src: Sources) -> list[dict]:
    """The custom modifiers applied on the selection's line, for the selection line (#10)."""
    return styled_list(applied_modifiers(src))


def styled_text(mods: list[dict]) -> str:
    """", styled by `typeStyle(…)` (`…/LineHeight.swift:38`)", or "" when no custom modifier is applied."""
    if not mods:
        return ""
    return STYLED_BY.format(mods=", ".join(
        STYLED_ONE.format(name=m["name"], args="…" if m.get("params") else "", where=f"{m['path']}:{m['line']}")
        for m in mods))


def _places(places: list[str] | None) -> str:
    places = list(dict.fromkeys(places or []))  # two uses on one line are one place
    if not places:
        return ""
    shown = places[:PLACES_SHOWN]
    rest = len(places) - len(shown)
    return ", ".join([f"`{p}`" for p in shown] + ([A_MORE.format(n=rest)] if rest > 0 else []))


def _used(n) -> str:
    return A_USED.format(n=uses_text(n)) if n is not None else ""


def origin_sentence(o: dict | None, here: str, places: list[str] | None = None, decl: str | None = None) -> str:
    """One sentence on where a row's value comes from, for the request text."""
    o = o or {}
    kind = o.get("kind")
    where = f"{o['path']}:{o.get('line')}" if o.get("path") else here
    if kind == "line":
        return A_LINE.format(where=where)
    if kind == "metric":
        listed = _places(places)
        return A_METRIC.format(name=o.get("name"), where=where, used=_used(o.get("uses")),
                               places=A_PLACES.format(places=listed) if listed else "")
    if kind == "inside":
        if o.get("candidates"):
            return A_CANT_FIND.format(owner=o.get("owner") or "?", places=_places(
                [f"{c['path']}:{c['line']}" for c in o["candidates"]]))
        if o.get("what") == "label":
            return A_LABEL.format(where=where)
        if o.get("what") == "modifier":
            return A_MODIFIER.format(name=o.get("owner"), where=where, used=_used(o.get("uses")))
        return A_INSIDE.format(owner=o.get("owner") or Path(o.get("path") or "").stem, where=where,
                               used=_used(o.get("uses")))
    if kind == "modifier":
        return A_MODIFIER.format(name=o.get("name"), where=where, used=_used(o.get("uses")))
    if kind == "above":
        return A_INHERITED.format(key=o.get("key"), where=where) if o.get("path") else A_INHERITED_UNKNOWN
    if kind == "default":
        if o.get("key") and o.get("default"):
            return A_DEFAULT_OF.format(key=o["key"], default=o["default"],
                                       decl=A_DECLARED.format(where=decl) if decl else "")
        return A_DEFAULT
    if kind == "measured":
        return A_MEASURED
    return A_UNKNOWN


def ask_row(row: dict, sel: dict, new: str, places: list[str] | None = None, decl: str | None = None) -> str:
    """The text "Ask Claude…" from a row starts from: the row, its value, its origin (or that the line can't be found and
    the candidate places), and why the panel can't change it here (#8, step 9)."""
    here = f"{sel.get('path')}:{sel.get('line')}" if sel.get("path") else str(sel.get("key") or "this view")
    label = row.get("label") or row.get("prop") or "value"
    value = row.get("value") or row.get("effective") or V_DEFAULT
    plain = row.get("set") == "unset" or value == V_DEFAULT
    rest = ""
    if row.get("sides"):
        rest += A_SIDES.format(sides="; ".join(
            f"{sd['edges']} `{sd['value']}`" + (f" ({sd['origin']['text']})" if (sd.get("origin") or {}).get("text") else "")
            for sd in row["sides"]))
    if row.get("branches"):
        rest += A_BRANCHES.format(branches=", ".join(f"`{b['text']}` ({b['branch']})" for b in row["branches"]))
    hint = row.get("hint")
    if hint and hint != R_READ_SIDE:
        rest += A_READ_ONLY.format(hint=hint)
    if value in (V_WORKED_OUT, V_DEFAULT):
        now = ""  # nothing written to quote; the origin sentence says where it comes from
    elif plain and value == NONE_VALUES.get(row.get("prop") or ""):
        now = A_NONE if value == "None" else A_NOW.format(value=value)
    else:
        now = A_NOW.format(value=value if plain else f"`{value}`")
    return ASK_ROW.format(label=label[:1].lower() + label[1:], name=sel.get("name") or "view", where=here, now=now,
                          origin=origin_sentence(row.get("origin"), here, places, decl), rest=rest, new=new)
