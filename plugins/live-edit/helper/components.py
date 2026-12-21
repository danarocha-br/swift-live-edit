"""The component rule (plan 5 step 8; spec 9.10, 5.2 stage 1, H3): which view files are a component's own code, so a click
inside one picks the component as used on the screen. First rule that applies wins, per view file:

1. the config's `components` (module or folder names); when it is given, it alone decides (for example `DesignSystem`, so its
   feature modules stay screens and its first clicks don't change: stop line 15);
2. a module or local package in the repo other than the app's own (the screens' module);
3. a folder named Components, Common, UI, Style, DesignSystem or Shared, or ending in `UI`;
4. a `View` type used from at least 3 other files (a syntax count of the name in call position: no build server needed;
   two types with the same name are counted together, and noted).

The answer is a map `Module/File.swift` → the page's line ("Component: config `DesignSystem`"), written for the runtime
(`LIVE_EDIT_COMPONENTS`, replacing `LIVE_EDIT_COMPONENT_MODULES`) and read by the page.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FOLDERS = {"components", "common", "ui", "style", "designsystem", "shared"}
MIN_FILES = 3
VIEW_DECL = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:(?:public|private|fileprivate|internal|package|final)\s+)*"
                       r"struct\s+([A-Z]\w*)[^{]*:\s*[^{]*\bView\b")


def module_of(rel: str, app_module: str) -> str:
    parts = rel.split("/")
    if "Sources" in parts:
        i = parts.index("Sources")
        if i + 2 < len(parts):
            return parts[i + 1]
    return app_module


def key_of(rel: str, app_module: str) -> str:
    return f"{module_of(rel, app_module)}/{rel.split('/')[-1]}"


def folder_rule(rel: str) -> str | None:
    for part in rel.split("/")[:-1]:
        low = part.lower()
        if low in FOLDERS or (part.endswith("UI") and len(part) > 2):
            return part
    return None


def view_types(text: str) -> list[str]:
    return [m.group(1) for line in text.split("\n") if (m := VIEW_DECL.match(line))]


def decide(root: Path, files: list[str], app_module: str, components: list[str] | None) -> dict:
    """{"files": {key: line}, "rule4": [{type, file, files}], "sameName": [...] }"""
    out: dict[str, str] = {}
    rule4: list[dict] = []
    same: list[str] = []
    if components is not None:
        for rel in files:
            mod = module_of(rel, app_module)
            for c in components:
                if ("/" in c and (rel == c or rel.startswith(c.rstrip("/") + "/"))) or ("/" not in c and mod == c):
                    out[key_of(rel, app_module)] = f"Component: config `{c}`"
                    break
        return {"rule": 1, "files": out, "rule4": [], "sameName": []}
    texts = {rel: (root / rel).read_text(encoding="utf-8", errors="ignore") for rel in files}
    declared: dict[str, list[str]] = {}
    for rel, text in texts.items():
        for t in view_types(text):
            declared.setdefault(t, []).append(rel)
    users: dict[str, set[str]] = {}
    if declared:
        call = re.compile(r"(?<![\w.])(" + "|".join(map(re.escape, sorted(declared))) + r")\s*[({]")
        for rel, text in texts.items():
            for m in call.finditer(text):
                users.setdefault(m.group(1), set()).add(rel)
    for t, decl_files in sorted(declared.items()):
        if len(decl_files) > 1:
            same.append(t)
    for rel in files:
        key = key_of(rel, app_module)
        mod = module_of(rel, app_module)
        if mod != app_module:
            out[key] = f"Component: package `{mod}`"
            continue
        folder = folder_rule(rel)
        if folder:
            out[key] = f"Component: folder `{folder}`"
            continue
        best = None
        for t in view_types(texts[rel]):
            n = len((users.get(t) or set()) - set(declared[t]))
            if n >= MIN_FILES and (best is None or n > best[1]):
                best = (t, n)
        if best:
            out[key] = f"Component: used from {best[1]} files"
            rule4.append({"type": best[0], "file": rel, "files": best[1]})
    rule = 2 if any(v.startswith("Component: package") for v in out.values()) else 3 if any(
        v.startswith("Component: folder") for v in out.values()) else 4
    return {"rule": rule, "files": out, "rule4": sorted(rule4, key=lambda r: -r["files"]), "sameName": same}


def write_map(path: Path, decision: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(decision["files"], sort_keys=True))
    tmp.replace(path)
