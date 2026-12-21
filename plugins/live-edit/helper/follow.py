"""Plan 5 step 14 (spec 5.4 "Following a parameter", 6.2 row "Component parameter", 6.7; H9): a value that is a parameter
of its view is followed to the argument its caller passes, and on while that argument is itself a unique parameter.

The trail comes from the tag chain: the page sends the selection's ancestor keys, nearest first, and the manifest gives
each one's call (`name`), place and enclosing member. A hop looks, among the ancestors not yet passed, for the nearest
call of the owner type, asks the generator for that call's leaves, and takes the argument with the parameter's label.

A reached argument gets spec 6.2's rules (`fields.row`) and its edit lands at that call site: the row carries `at`
(path, line, column and field of the call's leaf) for the page to send the edit there. Every stop is read-only with its
reason. 8 hops at most; 15 s per selection (H9), after which the row says so and offers "Try again".

A call is matched first by the parameter's own label (the memberwise init, or an init whose label is the property's
name). Failing that, the init cache (`inits`) reads the owner's own inits: the call's labels pick the init (its references
decide when several fit), and the init's assignment to the property names the parameter whose argument is followed. An
init that computes the property, or one that can't be told apart, stops with its reason.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from . import fields as fields_mod
from . import inits as inits_mod
from . import scope

MAX_HOPS = 8  # spec 5.4
BUDGET_S = 15.0  # H9

# Drafts (E6), for the hand-over's strings.
R_TIMEOUT = "Couldn't follow this in 15 s"
R_HOPS = "Followed 8 steps without reaching a value"
R_NOT_ON_SCREEN = "Can't see where `{owner}` is used on screen, so this can't be followed"
R_OUTSIDE = "Built in `{member}`, so this copy can't be followed"
R_DEFAULT = "`{owner}` uses its default value for `{name}` here"
R_CUSTOM_INIT = "`{owner}` is made through its own init here, so `{name}` can't be followed"
R_INIT_EXPR = "`{owner}`'s init works `{name}` out from its arguments, so it can't be followed"
R_CASE = "a case or static member; ask Claude to change it"
STILL = "Still following…"
USED_AT = "Used at {where}"
DEFINITION = "Definition: {where}"

Leaves = Callable[[str, int, int], list[dict] | None]  # (path, line, column) -> the generator's leaves, or None
CxFor = Callable[[str], object]  # path -> fields.Cx for that file


def base_name(call: str) -> str:
    """`OptionsRow<Text>` and `DesignSystem.OptionsRow` are calls of `OptionsRow`."""
    return call.split("<")[0].split("(")[0].split(".")[-1].strip()


def has_default(declaration: str) -> bool:
    """`var tint: Color = .accent` has a default; `let title: String` hasn't (a `let` with `=` isn't in the init at all)."""
    return bool(re.search(r"\bvar\s+\w+\s*:[^=]*=", declaration))


def argument(leaves: list[dict], owner: str, name: str) -> dict | None:
    """The root call's argument labelled `name`: one leaf, or the first of several (a ternary's branches, arithmetic)."""
    found = [lf for lf in leaves
             if lf.get("modifierIndex") == 0 and base_name(lf.get("modifier") or "") == owner and lf.get("label") == name]
    return found[0] if found else None


def through_init(leaves: list[dict], owner: str, name: str, declaration: str, cls: dict, cx, call: tuple[str, int],
                 member: str = ""):
    """The argument a custom init turns into `name`: (leaf, None), or (None, the stop's reason)."""
    unfollowed = R_DEFAULT.format(owner=owner, name=name) if has_default(declaration) \
        else R_CUSTOM_INIT.format(owner=owner, name=name)
    root, defined = getattr(cx, "root", None), cls.get("definedIn")
    if root is None or not defined:
        return None, unfollowed
    inits = inits_mod.inits_of(Path(root) / defined, owner)
    if not inits:
        if not has_default(declaration) and member and member not in ("body", "?"):
            # The memberwise init, given something that isn't a field (a closure), in a helper such as `view(isActive:)`:
            # the census's `InboxList.viewDetails`, which said "its own init" of a view that has none.
            return None, R_OUTSIDE.format(member=member)
        return None, unfollowed  # the memberwise init: the label was the whole story
    args = inits_mod.call_args(leaves, lambda m: base_name(m) == owner)
    names = getattr(cx, "names", None)
    refs = None
    if names is not None and hasattr(names, "references"):
        refs = lambda i: names.references(str(Path(root) / defined), i.line, i.column)  # noqa: E731
    chosen = inits_mod.choose(inits, args, refs, call)
    if chosen is None:
        return None, R_CUSTOM_INIT.format(owner=owner, name=name)
    init, alignment = chosen
    param, why = inits_mod.source(inits, init, name)
    if param is None:
        if why == "unset":
            return None, unfollowed  # the init leaves it to the property's own default
        if why == "expr":
            return None, R_INIT_EXPR.format(owner=owner, name=name)
        return None, R_CUSTOM_INIT.format(owner=owner, name=name)
    if param.name not in alignment:
        if param.has_default and not param.closure:
            return None, R_DEFAULT.format(owner=owner, name=name)
        return None, R_INIT_EXPR.format(owner=owner, name=name)
    k = alignment[param.name]
    leaf = next((lf for lf in leaves if lf.get("modifierIndex") == 0 and base_name(lf.get("modifier") or "") == owner
                 and inits_mod.arg_index(lf) == k), None)
    return (leaf, None) if leaf is not None else (None, R_CUSTOM_INIT.format(owner=owner, name=name))


def func_parameter(declaration: str) -> bool:
    """`func tile(for item: Item) -> some View {` (or one line of a parameter list, `item: Item,`): the name is a function's
    parameter, whose callers aren't views. A local (`let rows = …`, `if let`, `{ rows in`) isn't (step 14 re-run)."""
    d = declaration.strip()
    if re.search(r"\bfunc\s", d) or re.search(r"\bsubscript\s*\(", d):
        return True
    return bool(re.match(r"^(?:_\s+|\w+\s+)?\w+\s*:\s*[^=]+,?\s*$", d)) and not re.match(r"^(let|var|case|if|guard)\b", d)


def helper_parameter(cls: dict, name: str, cx) -> bool:
    """The argument is the parameter of the function the view is built in: by its declaration's line (`func tile(for
    item: Item)`), or, for a parameter list over several lines with defaults (`symbol: String, title: String, button:
    LocalizedStringKey? = nil,`), by reading the file around it (step 14's `EmptyState.title`)."""
    declaration = cls.get("declaration") or ""
    if cls.get("scope") == "param" or func_parameter(declaration):
        return True
    rel, line, root = cls.get("definedIn"), cls.get("line"), getattr(cx, "root", None)
    if not rel or not line or root is None:
        return False
    p = Path(rel) if Path(rel).is_absolute() else Path(root) / rel
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        return False
    return scope.function_parameter(lines, int(line), name)


def call_of(ancestors: list[dict], pos: int, owner: str, cx_for: CxFor) -> tuple[int | None, dict | None]:
    """The nearest ancestor from `pos` that calls `owner`: its tag, or a tag naming a local the view was built into
    (`let activity = ActivityRow(…)` and then `activity`), given as the place of that local's call."""
    for j in range(pos, len(ancestors)):
        e = ancestors[j]
        name = e.get("name") or ""
        if base_name(name) == owner:
            return j, e
        if re.fullmatch(r"[a-z_]\w*", name):
            root = getattr(cx_for(e["path"]), "root", None)
            if root is None:
                continue
            try:
                lines = (Path(root) / e["path"]).read_text(encoding="utf-8", errors="ignore").split("\n")
            except OSError:
                continue
            at = scope.local_view(lines, int(e["line"]), int(e["column"]), name, owner)
            if at is not None:
                return j, {**e, "line": at[0], "column": at[1], "name": owner, "local": name}
    return None, None


def stop(row: dict, hint: str, **more) -> dict:
    row.update(control="readonly", readOnly=True, hint=hint, followed=True, **more)
    return row


def follow(row: dict, ancestors: list[dict], leaves_at: Leaves, cx_for: CxFor, *, budget: float = BUDGET_S,
           clock: Callable[[], float] = time.monotonic, log: Callable[[dict], None] | None = None) -> dict:
    """`row` is a parameter row (`fields.name_row`: parameter, owner, paramName); `ancestors` are manifest entries, nearest
    first. Returns the reached row (editable at `at`, or read-only with its reason), with `trail`, `usedAt` and `hops`."""
    t0 = clock()
    owner, name = row["owner"], row["paramName"]
    cls = row.get("class") or {}
    declaration = cls.get("declaration") or ""
    trail: list[dict] = []
    pos = 0
    out = dict(row)
    for hop in range(MAX_HOPS):
        if clock() - t0 > budget:
            stop(out, R_TIMEOUT, retry=True)
            break
        i, e = call_of(ancestors, pos, owner, cx_for)
        if i is None:
            stop(out, R_NOT_ON_SCREEN.format(owner=owner))
            break
        where = f"{e['path']}:{e['line']}"
        trail.append({"owner": owner, "name": name, "path": e["path"], "line": e["line"], "column": e["column"]})
        out["usedAt"] = {"path": e["path"], "line": e["line"], "column": e["column"], "text": USED_AT.format(where=where)}
        leaves = leaves_at(e["path"], int(e["line"]), int(e["column"])) or []
        arg = argument(leaves, owner, name)
        cx = cx_for(e["path"])
        member = (e.get("enclosing") or "").split(".")[-1]
        if arg is None:
            arg, why = through_init(leaves, owner, name, declaration, cls, cx, (e["path"], int(e["line"])), member)
            if arg is None:
                stop(out, why)
                break
        reached = fields_mod.row(cx, arg)
        reached["at"] = {"path": e["path"], "line": int(e["line"]), "column": int(e["column"]), "field": arg["id"]}
        reached["usedAt"] = out["usedAt"]
        if reached.get("parameter"):
            # A unique parameter of the caller's own view: one hop further up, past this call.
            owner, name = reached["owner"], reached["paramName"]
            cls = reached.get("class") or {}
            declaration = cls.get("declaration") or ""
            pos = i + 1
            out = reached
            if hop == MAX_HOPS - 1:
                stop(out, R_HOPS)
            continue
        if reached.get("readOnly") and arg.get("kind") in ("name", "member"):
            if member and member not in ("body", "?") and arg.get("kind") == "name" \
                    and helper_parameter(reached.get("class") or {}, arg["text"], cx):
                # The argument is the helper's own parameter (`tile(for:)`'s `item`): its callers aren't views.
                stop(reached, R_OUTSIDE.format(member=member))
            elif arg.get("kind") == "member" and (reached.get("class") or {}).get("kind") in ("app", "other") \
                    and arg["text"].startswith("."):
                stop(reached, R_CASE, askClaude=True)
        out = reached
        break
    out["followed"] = True
    out["trail"] = trail
    out["hops"] = len(trail)
    out["followMs"] = round((clock() - t0) * 1000)
    if log is not None:
        log({"follow": f"{row['owner']}.{row['paramName']}", "hops": out["hops"], "ms": out["followMs"],
             "reached": not out.get("readOnly"), "hint": out.get("hint")})
    return out


def follow_rows(rows: list[dict], ancestors: list[dict], leaves_at: Leaves, cx_for: CxFor, *, budget: float = BUDGET_S,
                clock: Callable[[], float] = time.monotonic, log: Callable[[dict], None] | None = None) -> list[dict]:
    """Every parameter row of a selection followed, within one budget for the selection (H9): a row the time ran out on
    says so. The row keeps its place; editable rows go first again (spec 6.8)."""
    t0 = clock()
    out = []
    for r in rows:
        if not r.get("parameter"):
            out.append(r)
            continue
        left = budget - (clock() - t0)
        if left <= 0:
            out.append(stop(dict(r), R_TIMEOUT, retry=True, trail=[], hops=0))
            if log is not None:
                log({"follow": f"{r['owner']}.{r['paramName']}", "hops": 0, "ms": round((budget - left) * 1000),
                     "reached": False, "hint": R_TIMEOUT})
            continue
        f = follow(r, ancestors, leaves_at, cx_for, budget=left, clock=clock, log=log)
        f["label"] = r["label"]  # the field keeps its name on the selected view
        f["selectedField"] = r["field"]
        out.append(f)
    return [r for r in out if not r["readOnly"]] + [r for r in out if r["readOnly"]]
