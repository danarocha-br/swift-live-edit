"""Writing a row the selection's line doesn't set, and taking one off it (slice 7 step 7, 7b; map #9).

`offer(src, answer, chain, cx)` goes over `origins.props`' rows for one selection and adds:

- `edit` to a row nothing sets (`unset`, or inherited from above: an override; set inside is step 8's): the row the page
  draws, like today's (`fields.row`), whose field is `+<prop>`. Typing into it inserts on the selection's own chain, a
  modifier in #9's order, an init argument (`spacing:`), an argument into the font modifier call already there
  (`weight:`), or a whole font modifier call filled from how the app calls it. The value starts as the effective one; a
  value equal to it writes nothing; the nearest token is a hint (`shortcuts`), never a silent snap.
- `reset` to a row the selection's line sets with a whole modifier or one labelled argument: "Reset to default", the
  field `-<prop>`, removes it.
- a reason (`hint`) on a row the panel can't write here, which keeps "Ask Claude…" (#9 §8).

`spec(edit, value)` turns a checked value into the generator's insert spec (`live-edit-gen splice insert`). Both ends run
in the helper again at write time (`Edits._check_insert`), so nothing the page sends is trusted.

Its strings are final (step 11's round, 7 Dec 2026).
"""
from __future__ import annotations

import re
from collections import Counter

from . import fields as fields_mod
from . import kinds
from .review import BY_HAND

UI_RESET = "Reset to default"  # slice 7 step 7: a set row's ⋯ item that removes it
NONE = "—"  # slice 7 step 7: nothing written, in a step's line ("Line spacing — → `2`")
ON = "On"  # slice 7 step 7: Italic's one value to write
R_STRUCTURE = "it changes the view's structure"  # slice 7 step 7
R_CHOICE = "the panel leaves this choice to Claude"  # slice 7 step 12: the Font row; the user's wording (7 Dec 2026)
R_FRAME = "this view's frame sets a minimum or maximum"  # slice 7 step 7
R_NO_ARGUMENT = "`{name}` has no `{label}:`"  # slice 7 step 7
R_UNFILLABLE = "`{call}` needs `{param}:`, and nothing fills it"  # slice 7 step 7 (#9 §3)
R_GONE = "this row can no longer be written; select the view again"  # slice 7 step 7
R_SAME = "{label} is already {value}"  # slice 7 step 7
REVIEW_ADDED = "{label} {none} → `{after}`, `{where}`, {by}"  # slice 7 step 7
REVIEW_REMOVED = "{label} `{before}` → {none}, `{where}`, {by}"  # slice 7 step 7

# A row → the modifier that writes it alone, with its argument text (`{v}` the value).
MODIFIERS = {
    "lineSpacing": ("lineSpacing", "{v}"), "tracking": ("tracking", "{v}"), "opacity": ("opacity", "{v}"),
    "lineLimit": ("lineLimit", "{v}"), "shrink": ("minimumScaleFactor", "{v}"), "padding": ("padding", "{v}"),
    "clipRadius": ("clipShape", ".rect(cornerRadius: {v})"), "colour": ("foregroundStyle", "{v}"),
    "background": ("background", "{v}"), "tint": ("tint", "{v}"), "fill": ("fill", "{v}"), "stroke": ("stroke", "{v}"),
    "alignment": ("multilineTextAlignment", "{v}"), "case": ("textCase", "{v}"), "truncation": ("truncationMode", "{v}"),
    "design": ("fontDesign", "{v}"), "controlSize": ("controlSize", "{v}"), "italic": ("italic", ""),
}
NUMBERS = {"lineSpacing", "tracking", "opacity", "lineLimit", "shrink", "padding", "clipRadius", "width", "height", "gap",
           "size"}
COLOURS = {"colour", "background", "tint", "fill", "stroke"}
SYSTEM = {
    "alignment": [".leading", ".center", ".trailing"],
    "case": [".uppercase", ".lowercase"],
    "truncation": [".head", ".middle", ".tail"],
    "design": fields_mod.SYSTEM["design"],
    "controlSize": [".mini", ".small", ".regular", ".large", ".extraLarge"],
    "italic": [ON],
}
STACK_ALIGN = {
    "VStack": [".leading", ".center", ".trailing"], "LazyVStack": [".leading", ".center", ".trailing"],
    "HStack": [".top", ".center", ".bottom", ".firstTextBaseline", ".lastTextBaseline"],
    "LazyHStack": [".top", ".center", ".bottom", ".firstTextBaseline", ".lastTextBaseline"],
    "ZStack": [".topLeading", ".top", ".topTrailing", ".leading", ".center", ".trailing", ".bottomLeading", ".bottom",
               ".bottomTrailing"],
}
STACK_SPACING = {"VStack", "HStack", "LazyVStack", "LazyHStack"}
# Rows the panel doesn't add: several values in one (offset's x and y, a shadow's, a border's), or a choice the design
# system makes (a font's role, an image's rendering).
CLAUDE = {"offset", "shadow", "border", "font", "renderingMode", "variant", "fit", "radius", "lineHeight"}
SWIFTUI_MODIFIERS = (set(kinds._MODIFIER_PROPS) | {m for m, _ in MODIFIERS.values()} | {"frame", "font", "clipShape"}) - {
    "scaledToFit", "scaledToFill"}


def base_name(name: str | None) -> str:
    return (name or "").split("<")[0].split("(")[0].strip()


def number_of(text: str | None) -> float | None:
    """The number a row shows ("12", "120.5 pt, measured"), or None ("Default", "None")."""
    if not text:
        return None
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(text))
    return float(m.group(1)) if m else None


# MARK: - The offer


def offer(src, answer: dict, chain: list[dict], cx) -> dict:
    """`answer`: `origins.props(src)`; `chain`: the generator's `fields` chain for the selection; `cx`: `fields.Cx`."""
    from . import origins  # noqa: PLC0415  (origins imports nothing from here)
    if not answer.get("ok"):
        return answer
    names = [c["name"] for c in chain]
    applied = origins.applied_modifiers(src)
    font_mod = next((m for m in applied if m["entry"].get("font")), None)
    fonts = font_modifiers(src)
    kind = answer.get("kind")
    for r in answer.get("props") or []:
        pid = r["prop"]
        o = r.get("origin") or {}
        if r.get("set") == "line":
            reset = reset_of(src, r, chain, font_mod)
            if reset:
                r["reset"] = reset
            continue
        if r.get("set") == "modifier" and font_mod is not None and pid == "weight":
            edit, why = font_argument(src, cx, r, font_mod, names)
        elif r.get("set") == "unset" and o.get("kind") in ("default", "measured", "above"):
            # step 8: an inherited row is overridden here, as a default one is; one whose origin the panel can't tell
            # (no taps) stays read-only, since it may be set inside (7 Dec)
            edit, why = insert_row(src, cx, r, kind, chain, font_mod, fonts)
        else:
            continue  # set inside, from an environment key, or worked out by a custom modifier: `origin_edits`'s
        if edit is not None:
            edit.update(chain=names, fontModifiers=fonts)
            r["edit"] = edit
            r["readOnly"] = False
            if r.get("hint") == origins.R_READ_SIDE or (r.get("set") == "modifier" and pid == "weight"):
                r.pop("hint", None)
        elif why:
            r["hint"] = why
    answer["ui"] = {**(answer.get("ui") or {}), "reset": UI_RESET}
    return answer


def font_modifiers(src) -> list[str]:
    names = src.report().get("names") or {}
    return sorted(n for n, e in names.items() if e.get("font") and e.get("kind") == "modifier")


def edit_row(r: dict, control: str, spec: dict, **more) -> dict:
    """The row the page draws for an unset property: today's row shape (`fields.row`), its field `+<prop>`."""
    out = {"field": "+" + r["prop"], "label": r["label"], "old": str(r.get("value") or ""), "control": control,
           "readOnly": False, "insert": True, "spec": spec, "effective": number_of(r.get("value"))}
    out.update(more)
    return out


def number_row(cx, r: dict, family: str | None, spec: dict) -> dict:
    """A number, with the family's tokens near the effective value as hints (`fields.shortcuts`), never a snap."""
    edit = edit_row(r, "number", spec, family=family)
    eff = edit["effective"]
    if family in fields_mod.TOKEN_FAMILIES and cx is not None:
        edit["familyTokens"] = [n for _, n in cx.token_values(family)]
        if eff is not None:
            sc, _ = fields_mod.shortcuts(cx, family, eff)
            if sc:
                edit["shortcuts"] = sc
    return edit


def options_row(r: dict, values: list[str], spec: dict) -> dict:
    return edit_row(r, "system", spec, options=[{"value": v} for v in values])


def insert_row(src, cx, r: dict, kind: str, chain: list[dict], font_mod: dict | None, fonts: list[str]):
    """(edit, None) or (None, reason) for an unset row."""
    pid = r["prop"]
    p = kinds.PROPS[pid]
    if pid in CLAUDE:
        return None, R_CHOICE if pid == "font" else R_STRUCTURE  # step 12: a font is the design system's choice
    root = base_name(src.name)
    if pid in ("gap", "stackAlignment"):
        label = "spacing" if pid == "gap" else "alignment"
        if pid == "gap" and root not in STACK_SPACING or pid == "stackAlignment" and root not in STACK_ALIGN:
            return None, R_NO_ARGUMENT.format(name=root, label=label)
        spec = {"argument": label, "value": "{v}", "in": "init"}
        if pid == "gap":
            return number_row(cx, r, p.family, spec), None
        return options_row(r, STACK_ALIGN[root], spec), None
    if pid in ("width", "height"):
        frames = [c for c in chain if c["name"] == "frame"]
        if not frames:
            return number_row(cx, r, p.family, {"modifier": "frame", "args": pid + ": {v}"}), None
        labels = {lf.get("label") for lf in src.leaves if lf.get("modifier") == "frame"}
        if labels - {"width", "height", "alignment"} or len(frames) > 1:
            return None, R_FRAME
        return number_row(cx, r, p.family, {"argument": pid, "value": "{v}", "in": "frame",
                                            "order": ["width", "height", "alignment"]}), None
    if pid == "size":
        if any(c["name"] == "font" for c in chain) or font_mod is not None:
            return None, R_STRUCTURE  # a font the line sets some other way; its own rows say how
        if fonts:
            fill = font_fill(src, cx, fonts)
            if fill.get("error"):
                return None, fill["error"]
            return number_row(cx, r, p.family, {"call": fill["call"], "params": fill["params"], "fill": fill}), None
        return number_row(cx, r, p.family, {"modifier": "font", "args": ".system(size: {v})"}), None
    if pid == "weight":
        if any(c["name"] == "fontWeight" for c in chain):
            return None, R_STRUCTURE
        return options_row(r, weight_values(cx), {"modifier": "fontWeight", "args": "{v}"}), None
    if pid in MODIFIERS:
        name, args = MODIFIERS[pid]
        spec = {"modifier": name, "args": args}
        if pid in COLOURS:
            if cx is None or not cx.colours:
                return None, fields_mod.R_COLOUR_NO_TOKENS
            return edit_row(r, "tokens", spec, family="colour", options=fields_mod.colour_options(cx, None)), None
        if pid in NUMBERS:
            return number_row(cx, r, p.family, spec), None
        return options_row(r, SYSTEM[pid], spec), None
    return None, R_STRUCTURE


def weight_values(cx) -> list[str]:
    """The weight tokens (`TypeWeight.semibold`), then SwiftUI's weights. A `Font.Weight` token has no number, so the
    survey has no values for it: its members are read from the type's own declaration."""
    tokens: list[str] = []
    for t in cx.types_of("weight") if cx is not None else []:
        names = list(t.get("values") or {}) or members(cx, t)
        tokens += [f"{t['name']}.{m}" for m in names]
    return tokens + [w for w in fields_mod.SYSTEM["weight"] if w not in tokens]


def members(cx, t: dict) -> list[str]:
    """The static members of token type `t` in its file (`enum TypeWeight { static let medium: Font.Weight = .medium }`)."""
    try:
        text = (cx.root / t["file"]).read_text(encoding="utf-8", errors="ignore")
    except (OSError, KeyError, TypeError):
        return []
    m = re.search(r"\b(?:enum|struct|extension)\s+" + re.escape(t["name"]) + r"\b[^{]*\{", text)
    if not m:
        return []
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return re.findall(r"static\s+(?:let|var)\s+(\w+)", text[m.end(): i])


def font_argument(src, cx, r: dict, font_mod: dict, names: list[str]):
    """Weight on a line whose font modifier call leaves it out (`typeStyle(.interface, FontSize.body, lineHeight: 16)`):
    the argument goes into that call, in its declared order."""
    p = next((p for p in font_mod["params"] if kinds.font_param_prop(p) == "weight"), None)
    if p is None or not p.get("label"):
        return None, None
    if any(lf.get("modifier") == font_mod["name"] and lf.get("label") == p["label"] for lf in src.leaves):
        return None, None
    spec = {"argument": p["label"], "value": "{v}", "in": font_mod["name"], "params": font_mod["params"]}
    return options_row(r, weight_values(cx), spec), None


# MARK: - A whole font modifier call (#9 §3)


def font_fill(src, cx, fonts: list[str]) -> dict:
    """How the app's most used font modifier is called: its parameters, and for each required one the value its calls
    give most (the role), or give at the same size (the line height). A required parameter nothing fills refuses."""
    names = src.report().get("names") or {}
    call = max(fonts, key=lambda n: (names[n].get("count") or 0, n))
    e = names[call]
    drel = e["decl"].rsplit(":", 1)[0]
    decl = next((m for m in src.file(drel).get("modifiers") or [] if m.get("name") == call), {})
    params = decl.get("params") or []
    size = next((q for q in params if kinds.font_param_prop(q) == "size"), None)
    if size is None:
        return {"error": R_UNFILLABLE.format(call=call, param="size")}
    calls = [c for c in (call_args(src, use, call, params) for use in e.get("uses") or []) if c]
    tokens = {n: v for v, n in cx.token_values("fontSize")} if cx is not None else {}
    fixed: dict[str, str] = {}
    by_size: dict[str, dict[str, str]] = {}
    for q in params:
        if q is size or q.get("defaultValue") is not None:
            continue
        if kinds.font_param_prop(q) == "lineHeight":
            pairs: dict[float, Counter] = {}
            for c in calls:
                v = size_value(c.get(size["name"]), tokens)
                if v is not None and c.get(q["name"]):
                    pairs.setdefault(v, Counter())[c[q["name"]]] += 1
            for v, counts in pairs.items():
                by_size.setdefault(f"{v:g}", {})[q["name"]] = counts.most_common(1)[0][0]
            if not by_size:
                return {"error": R_UNFILLABLE.format(call=call, param=q.get("label") or q["name"])}
            continue
        counts = Counter(c[q["name"]] for c in calls if c.get(q["name"]))
        if not counts:
            return {"error": R_UNFILLABLE.format(call=call, param=q.get("label") or q["name"])}
        fixed[q["name"]] = counts.most_common(1)[0][0]
    return {"call": call, "params": params, "size": size["name"], "fixed": fixed, "bySize": by_size, "tokens": tokens}


def size_value(text: str | None, tokens: dict[str, float]) -> float | None:
    if text is None:
        return None
    t = text.strip()
    if t in tokens:
        return float(tokens[t])
    return fields_mod.number(t)


def call_args(src, use: str, call: str, params: list[dict]) -> dict[str, str] | None:
    """One use of `call` (`path:line:column`), its arguments by parameter name, read from the file's text."""
    try:
        rel, line, _ = use.rsplit(":", 2)
        lines = src.text(rel)
        text = "\n".join(lines[int(line) - 1: int(line) + 8])
    except (ValueError, IndexError):
        return None
    m = re.search(r"\.\s*" + re.escape(call) + r"\s*\(", text)
    if not m:
        return None
    i, depth, start = m.end(), 1, m.end()
    while i < len(text) and depth:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
    if depth:
        return None
    parts, depth, cur = [], 0, ""
    for ch in text[start: i - 1]:
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
            continue
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(ch, 0)
        cur += ch
    if cur.strip():
        parts.append(cur)
    out, unlabelled = {}, [q for q in params if not q.get("label")]
    u = 0
    for part in parts:
        lm = re.match(r"^\s*(\w+)\s*:\s*(.+)$", part, re.S)
        if lm and any(q.get("label") == lm.group(1) for q in params):
            q = next(q for q in params if q.get("label") == lm.group(1))
            out[q["name"]] = " ".join(lm.group(2).split())
        elif u < len(unlabelled):
            out[unlabelled[u]["name"]] = " ".join(part.split())
            u += 1
    return out


# MARK: - Writing


def same(edit: dict, value: str) -> bool:
    """A value equal to the effective one writes nothing."""
    if value.strip() == edit.get("old", "").strip():
        return True
    eff, v = edit.get("effective"), fields_mod.number(value)
    return edit.get("control") == "number" and eff is not None and v is not None and v == eff


def spec(edit: dict, value: str) -> tuple[dict | None, str | None]:
    """The generator's insert spec for a checked value, or (None, reason)."""
    s = dict(edit["spec"])
    v = value.strip()
    if "fill" in s:
        fill = s.pop("fill")
        values = {**fill["fixed"], fill["size"]: v}
        size = size_value(v, fill["tokens"])
        for q in fill["params"]:
            if q["name"] in values or q.get("defaultValue") is not None:
                continue
            got = (fill["bySize"].get(f"{size:g}") or {}).get(q["name"]) if size is not None else None
            if got is None:
                return None, R_UNFILLABLE.format(call=fill["call"], param=q.get("label") or q["name"])
            values[q["name"]] = got
        s["values"] = values
        return s, None
    if s.get("modifier") == "italic":
        return s, None
    for k in ("args", "value"):
        if k in s:
            s[k] = s[k].replace("{v}", v)
    return s, None


def review_text(op: str, label: str, before: str, after: str, where: str) -> str:
    if op == "insert":
        return REVIEW_ADDED.format(label=label, none=NONE, after=after, where=where, by=BY_HAND)
    return REVIEW_REMOVED.format(label=label, none=NONE, before=before, where=where, by=BY_HAND)


# MARK: - Reset to default


def reset_of(src, r: dict, chain: list[dict], font_mod: dict | None) -> dict | None:
    """The remove a set row's "Reset to default" names: its modifier when the modifier holds only this row's values, or
    its one labelled argument (a stack's `spacing:`, a frame's `width:` beside a `height:`, a font modifier's `weight:`).
    None for anything else (a font modifier's required argument, a ternary, a value inside a call)."""
    ids = set(r.get("fields") or [])
    lfs = [lf for lf in src.leaves if lf["id"] in ids]
    if not lfs or r.get("branches") or len({lf.get("modifierIndex") for lf in lfs}) != 1:
        return None
    mi = lfs[0].get("modifierIndex")
    if not isinstance(mi, int):
        return None
    one = len(lfs) == 1 and not lfs[0].get("parents") and lfs[0].get("label")
    if mi == 0:
        root = base_name(src.name)
        if one and root in STACK_ALIGN and lfs[0]["label"] in ("spacing", "alignment"):
            return {"field": "-" + r["prop"], "expect": lfs[0]["text"],
                    "spec": {"argument": lfs[0]["label"], "in": "init", "expect": lfs[0]["text"]}}
        return None
    if mi - 1 >= len(chain):
        return None
    c = chain[mi - 1]
    others = [lf for lf in src.leaves if lf.get("modifierIndex") == mi and lf["id"] not in ids]
    if font_mod is not None and c["name"] == font_mod["name"]:
        p = next((q for q in font_mod["params"] if one and q.get("label") == lfs[0]["label"]), None)
        if p is None or p.get("defaultValue") is None:
            return None
        return {"field": "-" + r["prop"], "expect": lfs[0]["text"],
                "spec": {"argument": p["label"], "in": c["name"], "expect": lfs[0]["text"], "params": font_mod["params"]}}
    if c["name"] not in SWIFTUI_MODIFIERS:
        return None
    if not others:
        return {"field": "-" + r["prop"], "expect": c["text"],
                "spec": {"modifier": c["name"], "expect": c["text"], "index": mi - 1}}
    if one and c["name"] == "frame":
        return {"field": "-" + r["prop"], "expect": lfs[0]["text"],
                "spec": {"argument": lfs[0]["label"], "in": "frame", "expect": lfs[0]["text"]}}
    return None
