"""Origin edits and overrides (slice 7 step 8, 7b; map #8, #10).

`offer(src, answer, cx, rows_at)` goes over `origins.props`' rows after `inserts.offer` and makes writable the rows whose
value lives somewhere other than the selection's own line, each at the place its origin line names (rule 42):

- **set inside** (the selection's style, component body, Button label, custom modifier body): an **origin edit**, today's
  row at that view (`rows_at`), written there. A `*Metrics` constant read there keeps slice 6's declaration edit and its
  H10 batch. Writable only once its use count is known (rule 41).
- **unset on a control or component** whose body sets its box: the row is inserted into the body's first view, in #9's
  order, "for every size · used 9 times" (#8 §6).
- **inherited from above, or a key's default**: an **override**, written as step 7 writes an unset row. A value read
  through an environment key (`@Environment(\\.contentMargin)`) is overridden with `.environment(\\.key, value)` in group
  3 (J3): on the selection when the key is read inside it, else on the use of the view that reads it (#14).
- an inherited row whose origin the panel can't tell (no taps) stays read-only (7 Dec).

Each row's ⋯ offers the other place (`alts`): "Only this use…" (a request, needs a rebuild), "Change where it's set…"
(the setter), "Change the default…" (the key's declaration), "Change on `<file>:<line>` only…" (a `*Metrics` constant
swapped on its reading line). Nothing the page sends is trusted: `Edits` works each write out again from these rows.

Its strings are final (step 11's round, 7 Dec 2026).
"""
from __future__ import annotations

import re
from pathlib import Path

from . import inits, inserts, kinds
from . import fields as fields_mod

SCOPE_HERE = "this view and inside it"  # slice 7 step 8: an override's reach, after its origin line (#8 §3)
SCOPE_USE = "on `{name}` at {where}, and inside it"  # slice 7 step 8: an override on the view that reads the key
SCOPE_EVERY = "for every {what}"  # slice 7 step 8: a style's variants an origin edit covers (#8 §6)
ALT_ONLY = "Only this use… (needs a rebuild)"  # slice 7 step 8: ⋯ on a value set inside (#8 §1)
ALT_SETTER = "Change where it's set…"  # slice 7 step 8: ⋯ on an inherited value
ALT_DEFAULT = "Change the default…"  # slice 7 step 8: ⋯ on a key's default
ALT_SWAP = "Change on {where} only…"  # slice 7 step 8: ⋯ on a `*Metrics` constant
ALT_CLOSE = "Close"  # slice 7 step 8: leaves the other place's field
LINE_SETTER = "Writes at {where}, for everything inside `{name}`"  # slice 7 step 8
LINE_DEFAULT = "Writes the default of `{key}` at {where} · used {n}"  # slice 7 step 8
LINE_SWAP = "Writes on {where} only; `{name}` stays as it is"  # slice 7 step 8
R_PLACE = "the panel can't tell where `{name}` is used on this screen"  # slice 7 step 8
R_LINE_GONE = "the panel can no longer find this value's line"  # slice 7 step 8
ASK_ONLY = "Change it for this use only, not the others. That needs a new parameter, so the app rebuilds. "  # slice 7 step 8
SEND_REBUILD = "Needs a rebuild once Claude has changed it"  # slice 7 step 9: by Send, for a request rule 40 left to Claude
WHERE_ORIGIN = "{where} (`{name}`, used {n})"  # slice 7 step 8: the place a write landed, with what it covers (rule 42)
REVIEW_ORIGIN = "{label} `{before}` → `{after}`, `{where}` (`{name}`, used {n}), {by}"  # slice 7 step 8

UI = {"close": ALT_CLOSE}

# A row → its leaves' prop, for rows that read a setter's leaves (`kinds.prop_of`).
INSIDE_INSERT = {"padding", "width", "height", "background", "opacity", "offset", "clipRadius"}  # the body's box (#8 §6)
OWNERS = ("buttonStyle", "component")  # bodies that set the selection's box for every use


def offer(src, answer: dict, cx, rows_at) -> dict:
    """`rows_at(path, line, column)`: today's rows (`Edits.rows_for`'s `fields`) for the view there, or None."""
    from . import origins  # noqa: PLC0415
    if not answer.get("ok"):
        return answer
    here = {"path": src.rel, "line": src.line, "column": src.column}
    cache: dict[tuple, list[dict]] = {}

    def rows(at: dict) -> list[dict]:
        k = (at["path"], int(at["line"]), int(at.get("column") or 1))
        if k not in cache:
            try:
                cache[k] = rows_at(*k) or []
            except Exception:  # noqa: BLE001 - that place stays read-only
                cache[k] = []
        return cache[k]

    root = root_candidate(src)
    for r in answer.get("props") or []:
        o = r.get("origin") or {}
        if r.get("set") == "line" and not r.get("sides"):
            continue  # step 7's row: today's row on the selection's line, with its Reset
        if r.get("sides"):
            for sd in r["sides"]:
                place(src, cx, r, sd, r.get("at") or here, here, rows, sides=True)
            continue
        if r.get("set") == "unset" and o.get("kind") == "unknown":
            r["readOnly"] = True  # no taps: inside or above can't be told apart (7 Dec)
            r.pop("edit", None)
            r["hint"] = origins.R_READ_SIDE
            continue
        if r.get("set") == "unset" and root is not None and r["prop"] in INSIDE_INSERT \
                and answer.get("kind") in ("control", "component") and o.get("kind") != "above":
            inside_insert(src, cx, r, root)
            continue
        if r.get("edit"):
            if r.get("set") == "unset" and o.get("kind") == "above":
                o["text"] = f"{o.get('text') or ''} · {SCOPE_HERE}".lstrip(" ·")
                add_setter_alt(src, r, o, rows)
            continue
        place(src, cx, r, r, r.get("at") or here, here, rows)
    answer["ui"] = {**(answer.get("ui") or {}), **UI}
    return answer


def place(src, cx, r: dict, part: dict, at: dict, here: dict, rows, sides: bool = False) -> None:
    """One row (or one side of a Padding row) whose value is written somewhere: its edit there, or its override."""
    o = part.get("origin") or {}
    kind = o.get("kind")
    if part.get("envKey") and kind in ("above", "default"):
        override(src, cx, r, part, at, here, rows)
        return
    if kind == "line" and sides:
        edit = edit_at(src, r, part, here, here, rows)  # a side the line itself writes: today's row
        if edit:
            part["edit"] = edit
        return
    if kind not in ("inside", "metric"):
        return
    if kind == "inside" and o.get("what") != "label" and o.get("uses") is None:
        return  # "Counting uses…", or a body the index doesn't know: read-only until its count is known (rule 41)
    edit = edit_at(src, r, part, at, here, rows)
    if edit is None:
        return
    if kind == "inside" and o.get("text"):
        o["text"] = with_scope(src, o)
    part["edit"] = edit
    part["readOnly"] = bool(edit.get("readOnly"))
    if not part["readOnly"] and part.get("hint") == origins_read_side():
        part.pop("hint", None)
    if part is r:
        r["readOnly"] = part["readOnly"]
    alts = part.setdefault("alts", [])
    if kind == "inside" and o.get("what") != "label" and (o.get("uses") or 0) > 1:  # step 10b: one use has no "only"
        alts.append({"label": ALT_ONLY, "ask": "only"})
    if kind == "metric" and edit.get("leaf"):
        swap = swap_alt(src, r, part, at, here, edit)
        if swap:
            alts.append(swap)


def edit_at(src, r: dict, part: dict, at: dict, here: dict, rows) -> dict | None:
    """Today's row at `at` for this row's leaves, as the page draws it, with where it writes (`at`)."""
    ids = set(part.get("fields") or [])
    if not ids or not at.get("column"):
        return None
    found = [f for f in rows(at) if (f.get("leaf") or str(f.get("field") or "").split("#")[0]) in ids]
    if len(found) != 1 or found[0].get("pending"):
        return None
    f = found[0]
    edit = dict(f, origin=True, label=r["label"] if part is r else f"{r['label']} {part.get('edges') or ''}".strip())
    if (at["path"], int(at["line"]), int(at["column"])) != (here["path"], here["line"], here["column"]):
        edit["at"] = {"path": at["path"], "line": int(at["line"]), "column": int(at["column"]), "field": f["field"]}
    o = part.get("origin") or {}
    edit["originName"] = o.get("name") if o.get("kind") == "metric" else o.get("owner")
    return edit


def with_scope(src, o: dict) -> str:
    """"In `CompactButtonStyle` · CompactButtonStyle.swift:26 · for every size · used 5 times" (#8 §6)."""
    text = o["text"]
    what = variant_of(src, o)
    if not what or SCOPE_EVERY.format(what=what) in text:
        return text
    scope = SCOPE_EVERY.format(what=what)
    return text.replace(" · used ", f" · {scope} · used ", 1) if " · used " in text else f"{text} · {scope}"


def variant_of(src, o: dict) -> str | None:
    """The stored property of an enum type the owner keeps (`let size: Size`), whose cases a value set inside covers."""
    if o.get("what") not in OWNERS or not o.get("owner") or not o.get("path"):
        return None
    text = "\n".join(src.text(o["path"]))
    m = re.search(r"\b(?:struct|enum)\s+" + re.escape(o["owner"]) + r"\b[^{]*\{", text)
    if not m:
        return None
    end = inits._match(text, m.end() - 1, "{", "}")
    if end < 0:
        return None
    for vm in re.finditer(r"^\s*(?:public\s+|private\s+|internal\s+)?(?:let|var)\s+(\w+)\s*:\s*([A-Z]\w*)",
                          text[m.end():end], re.M):
        name, typ = vm.groups()
        if re.search(r"\benum\s+" + re.escape(typ) + r"\b[^{]*\{[^}]*\bcase\b", text):
            return name
    return None


# MARK: - Inserting into the body that sets the selection's box (#8 §6)


def root_candidate(src) -> dict | None:
    """The first view of the selection's style or component body, which every use of it draws."""
    from . import origins  # noqa: PLC0415
    try:
        cands = origins.candidates(src)
    except Exception:  # noqa: BLE001
        return None
    for c in cands:
        if c.get("root") and (c.get("owner") or {}).get("what") in OWNERS and c.get("column"):
            return c
    return None


def only_alt(n) -> list[dict]:
    """⋯ "Only this use…" where the style or component it's set in is used more than once (step 10b's run: it showed on
    a component used once)."""
    return [{"label": ALT_ONLY, "ask": "only"}] if (n or 0) > 1 else []


def inside_insert(src, cx, r: dict, cand: dict) -> None:
    from . import origins  # noqa: PLC0415
    owner = cand["owner"]
    n = (src.entry(owner.get("name") or "") or {}).get("count")
    rep = src.fields_at(cand["path"], cand["line"], cand["column"]) or {}
    if not rep.get("ok"):
        return
    o = {"kind": "inside", "what": owner.get("what"), "owner": owner.get("name"), "path": cand["path"],
         "line": cand["line"], "uses": n, "tag": cand.get("key")}
    if n is None:
        o["text"] = origins.O_COUNTING
        r.update(origin=o, readOnly=True)
        r.pop("edit", None)  # not on the selection either: the body is where it goes, once its uses are counted (rule 41)
        return
    o["text"] = with_scope(src, dict(o, text=origins.tidy(origins.O_IN.format(
        owner=owner.get("name"), where=origins.short(cand["path"], cand["line"]), n=origins.uses_text(n)))))
    there = origins.Sources(rel=cand["path"], line=cand["line"], column=cand["column"], key=cand.get("key") or "",
                            name=rep.get("name") or cand.get("name") or "", leaves=rep.get("leaves") or [],
                            root=src.root, index=src.index, manifest=src.manifest, chain=rep.get("chain"))
    chain = rep.get("chain") or []
    edits_ = offsets(r, cx, chain) if r["prop"] == "offset" else None
    if edits_ is not None:
        r["sides"] = edits_
        for sd in r["sides"]:
            sd["edit"]["at"] = at_of(cand, sd["edit"]["field"])
            sd["edit"].update(originName=owner.get("name"), origin=True)
            sd["origin"] = o
        r.update(origin=o, readOnly=False, alts=only_alt(n))
        r.pop("hint", None)
        r.pop("edit", None)
        return
    edit, why = inserts.insert_row(there, cx, r, kinds.kind_of(there.name), chain, None, [])
    if edit is None:
        r.pop("edit", None)
        r.update(origin=o, readOnly=True, hint=why or r.get("hint"))
        return
    edit.update(chain=[c["name"] for c in chain], fontModifiers=[], at=at_of(cand, edit["field"]),
                originName=owner.get("name"), origin=True)
    r.update(origin=o, edit=edit, readOnly=False, alts=only_alt(n))
    r.pop("hint", None)


def origins_read_side() -> str:
    from . import origins  # noqa: PLC0415
    return origins.R_READ_SIDE


def at_of(cand: dict, field: str) -> dict:
    return {"path": cand["path"], "line": int(cand["line"]), "column": int(cand["column"]), "field": field}


def offsets(r: dict, cx, chain: list[dict]) -> list[dict]:
    """Offset as two values, x and y: each inserts `.offset(x:)` or `.offset(y:)` (#9's Offset y)."""
    out = []
    for axis in ("x", "y"):
        side = {"prop": "offset", "label": r["label"], "value": "0"}
        edit = inserts.number_row(cx, side, "spacing", {"modifier": "offset", "args": axis + ": {v}"})
        edit.update(field=f"+offset.{axis}", label=f"{r['label']} {axis}", chain=[c["name"] for c in chain],
                    fontModifiers=[])
        out.append({"edges": axis, "value": "0", "edit": edit})
    return out


# MARK: - Overrides (#8 §1, J3)


def override(src, cx, r: dict, part: dict, at: dict, here: dict, rows) -> None:
    """A value read through an environment key: `.environment(\\.key, value)`, where it takes effect."""
    from . import origins  # noqa: PLC0415
    key = part["envKey"]
    o = part.get("origin") or {}
    target, scope = here, SCOPE_HERE
    reader = origins.owner_of(src, at["path"], at["line"])
    mine = origins.owner_of(src, src.rel, src.line)
    if at["path"] == src.rel and reader and mine and reader.get("name") == mine.get("name"):
        # Read by the view the selection is drawn in (#14): set on that view's use, the copy on screen.
        use = next((a for a in src.above or [] if inserts.base_name(a.get("name")) == reader.get("name")), None)
        e = src.manifest.get(use["key"]) if use else None
        if not e or not e.get("column"):
            part["hint"] = R_PLACE.format(name=reader.get("name"))
            return
        target = {"path": e["path"], "line": int(e["line"]), "column": int(e["column"]), "key": use["key"]}
        scope = SCOPE_USE.format(name=reader["name"], where=origins.short(e["path"], e["line"]))
    rep = src.fields_at(target["path"], target["line"], target["column"]) if target is not here else \
        {"ok": True, "chain": src.chain or [], "leaves": src.leaves}
    if not (rep or {}).get("ok"):
        return
    chain = rep.get("chain") or []
    p = kinds.PROPS[r["prop"]]
    old = part.get("effective") or part.get("value") or ""
    mine_ = next((i for i, c in enumerate(chain) if c["name"] == "environment" and f"\\.{key}" in c.get("text", "")), None)
    if mine_ is not None:
        edit = existing_override(r, part, target, here, rep, mine_, rows)
        if edit is None:
            return
    else:
        side = {"prop": r["prop"], "label": r["label"], "value": old}
        edit = inserts.number_row(cx, side, p.family, {"modifier": "environment", "args": f"\\.{key}, {{v}}"})
        edit.update(field=f"+environment.{key}", chain=[c["name"] for c in chain], fontModifiers=[],
                    label=r["label"] if part is r else f"{r['label']} {part.get('edges') or ''}".strip())
        edit["familyTokens"] = list(dict.fromkeys((edit.get("familyTokens") or [])
                                                  + metrics_of(src, edit.get("familyTokens") or [])))
        if target is not here:
            edit["at"] = {k: target[k] for k in ("path", "line", "column")} | {"field": edit["field"]}
    edit.update(originName=key, origin=True)  # named by its key (rule 42), never "through" a parameter
    part["edit"] = edit
    part["readOnly"] = False
    if part.get("hint") == origins.R_READ_SIDE:
        part.pop("hint", None)
    if o.get("text") and scope not in o["text"]:
        o["text"] = f"{o['text']} · {scope}"
    if part is r:
        r["readOnly"] = False
    add_setter_alt(src, part, o, rows, key=key)
    add_default_alt(src, part, o, key, cx, p.family)


def existing_override(r, part, target, here, rep, index, rows) -> dict | None:
    """The override is already written: its value is today's row there, and its Reset removes it."""
    c = rep["chain"][index]
    lfs = [lf for lf in rep.get("leaves") or [] if lf.get("modifierIndex") == index + 1
           and not str(lf.get("text") or "").startswith("\\.")]
    if len(lfs) != 1:
        return None
    probe = dict(part, fields=[lfs[0]["id"]])
    edit = edit_at(None, r, probe, target, here, rows)
    if edit is None:
        return None
    edit["reset"] = {"field": f"-environment.{part['envKey']}", "expect": c["text"], "originName": part["envKey"],
                     "spec": {"modifier": "environment", "expect": c["text"], "index": index}}
    if target is not here:
        edit["reset"]["at"] = {k: target[k] for k in ("path", "line", "column")}
    return edit


def metrics_of(src, tokens: list[str]) -> list[str]:
    """`*Metrics` constants an override may name (`SheetMetrics.gutter`, the line Claude wrote on 2 Dec): those that are
    another name for one of the row's own tokens (`gutter = Space.s3`). A metric that is a bare number (an opacity, a
    width) isn't offered: nothing says it belongs to this row's family."""
    if not tokens:
        return []
    own = set(tokens)
    out = []
    for rel, f in (src.report().get("files") or {}).items():
        for m in f.get("metrics") or []:
            if str(m.get("type") or "").endswith("Metrics") and m.get("kind") in ("member", "token") \
                    and str(m.get("value")) in own:
                out.append(f"{m['type']}.{m['name']}")
    return sorted(out)


# MARK: - ⋯: the other place (#8 §1)


def add_setter_alt(src, part: dict, o: dict, rows, key: str | None = None) -> None:
    """"Change where it's set…": the setter the taps named, edited there, for everything inside it."""
    from . import origins  # noqa: PLC0415
    if o.get("kind") != "above" or not o.get("tag"):
        return
    e = src.manifest.get(o["tag"]) or {}
    if not e.get("column"):
        return
    at = {"path": e["path"], "line": int(e["line"]), "column": int(e["column"])}
    rep = src.fields_at(at["path"], at["line"], at["column"]) or {}
    if not rep.get("ok"):
        return
    chain, leaves = rep.get("chain") or [], rep.get("leaves") or []
    if key:
        idx = next((i for i, c in enumerate(chain) if c["name"] == "environment" and f"\\.{key}" in c.get("text", "")), None)
        ids = [lf["id"] for lf in leaves if idx is not None and lf.get("modifierIndex") == idx + 1
               and not str(lf.get("text") or "").startswith("\\.")]
    else:
        k = kinds.kind_of(rep.get("name"))
        ids = [lf["id"] for lf in leaves if kinds.prop_of(lf, k) == part.get("prop")]
    found = [f for f in rows(at) if (f.get("leaf") or str(f.get("field") or "").split("#")[0]) in set(ids)]
    if len(found) != 1 or found[0].get("readOnly"):
        return
    mine = part.get("edit") or {}
    here = mine.get("at") or {"path": src.rel, "line": src.line, "field": mine.get("field")}
    if (here.get("path"), here.get("line"), here.get("field")) == (at["path"], at["line"], found[0]["field"]):
        return  # the row already writes there: nothing else to offer
    edit = dict(found[0], label=part.get("label") or found[0].get("label"), origin=True, originName=e.get("name"),
                at=dict(at, field=found[0]["field"]))
    part.setdefault("alts", []).append({"label": ALT_SETTER, "edit": edit, "line": LINE_SETTER.format(
        where=origins.short(at["path"], at["line"]), name=inserts.base_name(e.get("name")) or Path(at["path"]).stem)})


def add_default_alt(src, part: dict, o: dict, key: str, cx, family: str | None) -> None:
    """"Change the default…": the key's declaration (`@Entry var contentMargin: CGFloat = Space.gutter`), used N times."""
    from . import origins  # noqa: PLC0415
    e = src.entry(key) or {}
    if o.get("kind") != "default" or not e.get("decl") or e.get("defaultValue") is None or e.get("count") is None:
        return
    drel, dline = e["decl"].rsplit(":", 1)
    default = str(e["defaultValue"])
    side = {"prop": part.get("prop") or "padding", "label": part.get("label") or key, "value": default}
    edit = inserts.number_row(cx, side, family, {})
    edit.pop("spec", None)
    edit.pop("insert", None)
    edit.update(field=f"={drel}:{dline}:{key}", old=default, origin=True, originName=key, default=True,
                at={"path": src.rel, "line": src.line, "column": src.column, "field": f"={drel}:{dline}:{key}"})
    part.setdefault("alts", []).append({"label": ALT_DEFAULT, "edit": edit, "line": LINE_DEFAULT.format(
        key=key, where=origins.short(drel, int(dline)), n=origins.uses_text(e["count"]))})


def swap_alt(src, r: dict, part: dict, at: dict, here: dict, edit: dict) -> dict | None:
    """"Change on `PickerRow.swift:50` only…": the constant swapped for a token or a number on its reading line."""
    from . import origins  # noqa: PLC0415
    o = part.get("origin") or {}
    leaf = edit["leaf"]
    rep = src.fields_at(at["path"], int(at["line"]), int(at["column"])) if at.get("column") else None
    read = next((lf for lf in (rep or {}).get("leaves") or [] if lf.get("id") == leaf), None)
    if read is None and at["path"] == src.rel:
        read = next((lf for lf in src.leaves if lf.get("id") == leaf), None)
    line = int((read or {}).get("line") or at["line"])  # the line the constant is read on, not the view's first
    where = origins.short(at["path"], line)
    swap = {k: edit[k] for k in ("label", "family", "familyTokens", "shortcuts") if k in edit}
    # No `originName`: a swap covers its own line only, so its Landed line and review name that place and no count (rule 42).
    swap.update(field="~" + leaf, old=o.get("name") or "", control="number", readOnly=False, origin=True,
                at={"path": at["path"], "line": int(at["line"]), "column": int(at["column"]), "field": "~" + leaf})
    if not swap.get("familyTokens") and edit.get("family") in fields_mod.TOKEN_FAMILIES:
        swap["familyTokens"] = []
    return {"label": ALT_SWAP.format(where=where), "edit": swap,
            "line": LINE_SWAP.format(where=where, name=o.get("name") or "")}


# MARK: - What a write says (rule 42)


def where_text(where: str, name: str | None, n) -> str:
    from . import origins  # noqa: PLC0415
    if not name or n is None:
        return where
    return WHERE_ORIGIN.format(where=where, name=name, n=origins.uses_text(n))


def review_text(label: str, before: str, after: str, where: str, name: str | None, n) -> str | None:
    from . import origins  # noqa: PLC0415
    from .review import BY_HAND  # noqa: PLC0415
    if not name or n is None:
        return None
    return REVIEW_ORIGIN.format(label=label, before=before, after=after, where=where, name=name, n=origins.uses_text(n),
                                by=BY_HAND)


def find(answer: dict, field: str) -> dict | None:
    """The edit (or Reset) a write names, wherever the rows hold it: a row, a side, an alternative."""
    for r in answer.get("props") or []:
        for part in [r] + list(r.get("sides") or []):
            for e in [part.get("edit"), part.get("reset"), (part.get("edit") or {}).get("reset")] + \
                     [a.get("edit") for a in part.get("alts") or []]:
                if e and e.get("field") == field:
                    return e
    return None
