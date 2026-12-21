"""Plan 5 step 15 (spec 5.4 "N: places in code"; H6): how many places in code use the selected component.

N is SourceKit-LSP's references on the type's name, kept only where the line calls it (`Card(`, `Card<…>(`, `Card {`),
so a type annotation, an extension or a `Card.self` doesn't count. Previews and stories are counted apart: a reference
inside a `#Preview { … }` block or a `PreviewProvider` type, or in a file under a `catalog/`, `Previews/` or `Stories/`
folder. While the index warms the line says so; with no build server (G9) N is left out with its reason (H6).

Step 16 adds M and K (spec 5.4 "M: on screen"): the runtime's copies of the selected tag key, hidden ones dropped, clipped
ones left out, covered ones (K) counted apart. Both are left out when the view has no tag, the app doesn't answer, or a
change hasn't reloaded yet (the tags may be stale). One place in code drawn more times than there are places gets the
"single row" line.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

# Drafts (E6), for the hand-over's strings.
COUNTING = "Counting places in code…"
CANT_COUNT = "Can't count places in code: the build server isn't working"
NO_TYPE = "Can't tell which component this view belongs to"
SINGLE_ROW = "A single row can't be separated by hand."
PREVIEW_DIRS = ("catalog", "Previews", "Preview Content", "Stories")


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def scope_line(n: int | None, m: int | None = None, k: int | None = None, previews: int = 0,
               reason: str | None = None) -> str:
    """H6: "Used in N places in code, M on screen, K behind other views"; the parts not known are left out, and with no
    build server the line says why N is missing."""
    parts = []
    if n is not None:
        parts.append(f"Used in {plural(n, 'place')} in code")
        if previews:
            parts[-1] += f" (+ {plural(previews, 'preview')})"
    if m is not None:
        parts.append(f"{m} on screen")
    if k is not None:
        parts.append(f"{k} behind other views")
    line = ", ".join(parts)
    if n is None and reason:
        line = f"{line} · {reason}" if line else reason
    return line


def full_line(out: dict, screen: dict | None) -> str:
    """The scope line for a `places` answer and the runtime's copies (or None): N when ready, the counting line while
    warming, the reason when N can't be had; M and K beside each when known."""
    m = k = None
    if screen:
        m, k = screen["m"], screen["k"]
    if out.get("state") == "ready":
        return scope_line(out["n"], m, k, previews=out.get("previews", 0))
    if out.get("state") == "warming":
        rest = scope_line(None, m, k)
        return f"{COUNTING} · {rest}" if rest else COUNTING
    return scope_line(None, m, k, reason=out.get("reason"))


def single_row(n: int | None, m: int | None) -> bool:
    """One place in code drawn several times (a `ForEach`, a list): more copies on screen than places that call it."""
    return n is not None and m is not None and m > max(n, 1)


def type_of(enclosing: str | None) -> str | None:
    """`InboxView.body` → `InboxView`; `Outer.Card.body` → `Card` (the innermost type)."""
    if not enclosing or "." not in enclosing:
        return None
    t = enclosing.rsplit(".", 1)[0].split(".")[-1].split("<")[0]
    return t or None


def declaration(lines: list[str], name: str) -> tuple[int, int] | None:
    """1-based line and UTF-8 column of `name` in its `struct`/`class`/`enum` declaration."""
    pat = re.compile(r"\b(?:struct|class|enum|actor)\s+(" + re.escape(name) + r")\b")
    for i, text in enumerate(lines):
        m = pat.search(text)
        if m and not text.lstrip().startswith("//"):
            return i + 1, len(text[: m.start(1)].encode("utf-8")) + 1
    return None


def is_call(text: str, name: str) -> bool:
    """The line calls `name`: `Card(`, `Card<T>(`, `Card {`, `.init` aside. A declaration, annotation or extension doesn't,
    nor a return or property type before its body (`-> Card {`, `var tile: Card {`)."""
    if re.search(r"\b(?:struct|class|enum|extension|actor|typealias)\s+" + re.escape(name) + r"\b", text):
        return False
    n = re.escape(name)
    for m in re.finditer(r"(?<![\w.])" + n + r"\s*(?:<[^<>()]*>)?\s*([({])", text):
        if m.group(1) == "{" and re.search(r"(?:->|\b(?:var|let)\s+\w+\s*:)\s*$", text[: m.start()]):
            continue
        return True
    return False


SKIP_DIRS = {".build", ".git", "DerivedData", "node_modules", ".swiftpm"}
_texts: dict[str, tuple[int, list[str]]] = {}


def swift_sources(root: Path) -> list[Path]:
    """Every Swift file under the tree, without build folders and tests."""
    out = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d != "Tests" and not d.endswith("Tests")]
        out += [Path(dirpath) / f for f in files if f.endswith(".swift")]
    return sorted(out)


def read_lines(path: Path) -> list[str]:
    """A file's lines, kept while its mtime holds (each selection reads the whole tree)."""
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return []
    hit = _texts.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").split("\n")
    except OSError:
        lines = []
    _texts[str(path)] = (mtime, lines)
    return lines


def in_preview(path: str, lines: list[str], index: int) -> bool:
    """A reference in a preview or a story: a preview folder, a `#Preview` block, or a `PreviewProvider` type."""
    if any(part in PREVIEW_DIRS for part in Path(path).parts):
        return True
    if re.search(r"#Preview\b", lines[index]):  # `#Preview { Card(…) }` on one line
        return True
    depth = 0
    for i in range(index - 1, -1, -1):
        text = lines[i]
        depth += text.count("}") - text.count("{")
        if depth < 0:
            if re.search(r"#Preview\b|:\s*[^{]*\bPreviewProvider\b", text):
                return True
            depth = 0  # an enclosing block that isn't a preview: keep looking outward
    return False


def path_of_uri(u: str) -> str:
    from urllib.parse import unquote, urlparse  # noqa: PLC0415
    return unquote(urlparse(u).path) if u.startswith("file:") else u


def places(names, root: Path, rel: str, name: str) -> dict:
    """N for the type `name` declared in `rel`: {state: ready, n, previews, places, previewPlaces}, or {state: warming}, or
    {state: failed, reason}. Never cached (the index is stale after an edit, as for "used N times")."""
    state = getattr(names, "state", "ready")
    if state.startswith("failed"):
        return {"state": "failed", "reason": CANT_COUNT}
    if state != "ready":
        return {"state": "warming", "text": COUNTING}
    real = root / rel
    try:
        lines = real.read_text(encoding="utf-8").split("\n")
    except OSError:
        return {"state": "failed", "reason": NO_TYPE}
    at = declaration(lines, name)
    if at is None:
        return {"state": "failed", "reason": NO_TYPE}
    refs = names.references(str(real), *at)
    if refs is None:
        return {"state": "failed", "reason": CANT_COUNT}
    calls, previews, seen = [], [], set()
    cache: dict[str, list[str]] = {}
    for r in refs:
        path, line = r["path"], int(r["line"])
        if (os.path.realpath(path), line) in seen:
            continue
        seen.add((os.path.realpath(path), line))
        if path not in cache:
            try:
                cache[path] = Path(path).read_text(encoding="utf-8").split("\n")
            except OSError:
                cache[path] = []
        src = cache[path]
        if not (0 < line <= len(src)) or not is_call(src[line - 1], name):
            continue
        shown = path.replace(str(root) + "/", "")
        place = {"path": shown, "line": line, "text": src[line - 1].strip()[:120], "via": "references"}
        (previews if in_preview(shown, src, line - 1) else calls).append(place)
    # Calls the references missed: other packages' indexes (see the top of this file).
    decl = re.compile(r"\b(?:struct|class|enum|actor|typealias)\s+" + re.escape(name) + r"\b")
    files = swift_sources(root)
    found, declared = [], 0
    for f in files:
        lines = read_lines(f)
        for i, text in enumerate(lines):
            if name not in text:
                continue
            code = text.split("//", 1)[0]
            if decl.search(code):
                declared += 1
            elif is_call(code, name) and (os.path.realpath(f), i + 1) not in seen:
                found.append((f, i))
    definition = getattr(names, "definition", None)
    for f, i in found:
        lines = read_lines(f)
        via = "source"
        if declared > 1:
            m = re.search(r"(?<![\w.])" + re.escape(name) + r"\b", lines[i])
            try:
                d = definition(str(f), i + 1, len(lines[i][: m.start()].encode("utf-8")) + 1) if definition and m else None
            except Exception:  # noqa: BLE001
                d = None
            if not d or not any(os.path.realpath(path_of_uri(x.get("uri", ""))) == os.path.realpath(real) for x in d):
                continue
            via = "definition"
        shown = str(f).replace(str(root) + "/", "")
        place = {"path": shown, "line": i + 1, "text": lines[i].strip()[:120], "via": via}
        (previews if in_preview(shown, lines, i) else calls).append(place)
    key = lambda p: (p["path"], p["line"])  # noqa: E731
    return {"state": "ready", "type": name, "n": len(calls), "previews": len(previews),
            "places": sorted(calls, key=key), "previewPlaces": sorted(previews, key=key)}
