"""The syntax index (slice 7 step 2; map #5, #7, #10).

`live-edit-gen index <root>` reads every non-test Swift file in the tree: its components, button styles (with `makeBody`),
custom and font modifiers, `*Metrics` statics, environment keys, and every use of those names, app target included, where
SourceKit-LSP has no build server (#5). It is run at start and after a reread (a Rebuild), off the request path, and cached
under `state/` by each file's mtime: when nothing in the tree changed since, the cache is the index and nothing runs.

`uses(name)` and `origin_candidates(rel, line)` answer from it. When the LSP is warm, `confirm(name)` asks it for the same
references; a count that differs is logged, and the syntax count is the one shown (#5: package references never list the
app's uses, so the LSP's count is short wherever the app uses the name).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

CACHE = "index.json"
MODIFIERS = "modifiers.json"  # in the worktree's gen-state: what the runtime reads (`LIVE_EDIT_MODIFIERS`)


def is_test_path(rel: str) -> bool:
    """As the generator's `isTestPath`: one of the file's folders is named like a test target, or is `.build`."""
    return any(p.lower().endswith("tests") or p.lower() == ".build" for p in rel.split("/")[:-1])


def tree_files(root: Path) -> list[str]:
    r = subprocess.run(["/usr/bin/git", "-C", str(root), "ls-files", "-z", "-co", "--exclude-standard"],
                       capture_output=True, text=True)
    out = []
    for rel in r.stdout.split("\0"):
        if rel.endswith(".swift") and not is_test_path(rel):
            p = root / rel
            if p.is_file() and not p.is_symlink():
                out.append(rel)
    return sorted(out)


def mtimes(root: Path, rels: list[str]) -> dict[str, int]:
    out = {}
    for rel in rels:
        try:
            out[rel] = os.stat(root / rel).st_mtime_ns
        except OSError:
            out[rel] = -1
    return out


def modifier_map(report: dict, app_module: str) -> dict[str, list[list[int]]]:
    """Slice 7 step 4: each custom modifier's body lines, by the tag's file key (`Module/File.swift`), for the runtime."""
    from .components import key_of  # noqa: PLC0415
    out: dict[str, list[list[int]]] = {}
    for rel, f in sorted((report.get("files") or {}).items()):
        for m in f.get("modifiers", []):
            out.setdefault(key_of(rel, app_module), []).append(list(m["body"]))
    return out


def write_modifier_map(path: Path, report: dict, app_module: str) -> bool:
    """Written only when it changed, by rename: the runtime reads it again when its date changes. Returns whether it wrote."""
    if not report.get("ok"):
        return False
    text = json.dumps(modifier_map(report, app_module), sort_keys=True)
    try:
        if path.read_text() == text:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text)
    os.replace(tmp, path)
    return True


class Index:
    def __init__(self, gen: Callable[[], Path], root: Path, state: Path, log: Callable[..., None] | None = None):
        self.gen = gen
        self.root = Path(root)
        self.cache = Path(state) / CACHE
        self.log = log or (lambda event, **kw: None)
        self.lock = threading.Lock()
        self.report: dict | None = None
        self.by_file: dict[str, list[tuple[int, int, str]]] = {}
        self.last: dict = {}  # how the last refresh went: {"cached": bool, "ms": int, "files": int}
        self._thread: threading.Thread | None = None
        self._again = False
        self.after: Callable[[dict], None] | None = None  # given each good report a refresh made, on its thread

    # MARK: building

    def refresh(self) -> dict:
        """The index of the tree as it is now: the cache when every file's mtime (and the file list) is unchanged, else a
        fresh run. Returns the report."""
        t = time.time()
        files = tree_files(self.root)
        now = mtimes(self.root, files)
        try:
            cached = json.loads(self.cache.read_text())
            if cached.get("root") == str(self.root) and cached.get("mtimes") == now:
                self._set(cached["report"])
                self.last = {"cached": True, "ms": round((time.time() - t) * 1000), "files": len(files)}
                return self.report
        except (OSError, ValueError, KeyError, TypeError):
            pass
        r = subprocess.run([str(self.gen()), "index", str(self.root)], capture_output=True, text=True)
        try:
            report = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            report = {"ok": False, "error": (r.stdout + r.stderr).strip()[:300] or "the index gave no answer"}
        if not report.get("ok"):
            self.log("index-failed", error=report.get("error"))
            self.last = {"cached": False, "ms": round((time.time() - t) * 1000), "error": report.get("error")}
            return report
        # The mtimes taken before the index ran: a file written meanwhile is read again next time.
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")  # setup and the reread may overlap
        tmp.write_text(json.dumps({"root": str(self.root), "mtimes": now, "report": report}))
        os.replace(tmp, self.cache)
        self._set(report)
        self.last = {"cached": False, "ms": round((time.time() - t) * 1000), "genMs": report.get("ms"),
                     "files": report.get("fileCount")}
        self.log("index", **self.last)
        return report

    def start(self) -> None:
        """A refresh off the request path (at start, after a reread, after a batch of changes). One at a time: asked again
        while one runs, it runs once more after it."""
        with self.lock:
            if self._thread is not None and self._thread.is_alive():
                self._again = True
                return

            def run():
                while True:
                    try:
                        report = self.refresh()
                        if report.get("ok") and self.after is not None:
                            self.after(report)
                    except Exception as e:  # noqa: BLE001 - the index is advisory: a failure leaves the last one
                        self.log("index-failed", error=repr(e))
                    with self.lock:
                        if not self._again:
                            self._thread = None
                            return
                        self._again = False
            self._thread = threading.Thread(target=run, daemon=True, name="index")
            self._thread.start()

    def wait(self, timeout: float | None = None) -> dict | None:
        t = self._thread
        if t is not None:
            t.join(timeout)
        return self.report

    def _set(self, report: dict) -> None:
        by_file: dict[str, list[tuple[int, int, str]]] = {}
        for name, entry in report.get("names", {}).items():
            for at in entry.get("uses", []):
                rel, line, col = at.rsplit(":", 2)
                by_file.setdefault(rel, []).append((int(line), int(col), name))
        for v in by_file.values():
            v.sort()
        with self.lock:
            self.report = report
            self.by_file = by_file

    # MARK: answers

    def entry(self, name: str) -> dict | None:
        return (self.report or {}).get("names", {}).get(name)

    def uses(self, name: str) -> dict | None:
        """The name's declaration and its uses across the tree, app target included."""
        e = self.entry(name)
        if e is None:
            return None
        return {"name": name, "kind": e["kind"], "decl": e["decl"], "count": e["count"], "uses": e["uses"],
                **{k: e[k] for k in ("font", "defaultValue", "setters", "readers") if e.get(k) is not None}}

    def origin_candidates(self, rel: str, line: int, end_line: int | None = None) -> dict:
        """Where a value on `rel`'s lines `line`…`end_line` may come from, by syntax: what the lines sit inside (a style's
        `makeBody`, a component's `body`, a custom modifier's body), and the indexed names used on them (a style applied
        there, a font modifier, a metric, an environment key). The runtime's layers pick among these (step 5)."""
        end_line = end_line or line
        report = self.report or {}
        f = report.get("files", {}).get(rel, {})
        inside = []
        for c in f.get("components", []):
            if c.get("body") and c["body"][0] <= line <= c["body"][1]:
                inside.append({"what": "component", "name": c["name"], "range": c["body"], "decl": f"{rel}:{c['line']}"})
        for s in f.get("buttonStyles", []):
            if s.get("makeBody") and s["makeBody"][0] <= line <= s["makeBody"][1]:
                inside.append({"what": "buttonStyle", "name": s["name"], "range": s["makeBody"],
                               "decl": f"{rel}:{s['line']}"})
        for m in f.get("modifiers", []):
            if m["body"][0] <= line <= m["body"][1]:
                inside.append({"what": "modifier", "name": m["name"], "range": m["body"], "decl": f"{rel}:{m['line']}",
                               "font": m["font"]})
        inside.sort(key=lambda x: x["range"][1] - x["range"][0])  # innermost first
        used = []
        for ln, col, name in self.by_file.get(rel, []):
            if line <= ln <= end_line:
                e = report["names"][name]
                used.append({"name": name, "kind": e["kind"], "at": f"{rel}:{ln}:{col}", "decl": e["decl"],
                             "count": e["count"], **({"font": True} if e.get("font") else {}),
                             **({"defaultValue": e["defaultValue"]} if e.get("defaultValue") is not None else {})})
        return {"inside": inside, "used": used}

    def confirm(self, name: str, names) -> dict:
        """The syntax count, checked against SourceKit-LSP's `references` when it is warm. A disagreement is logged; the
        count shown is always the syntax one."""
        e = self.entry(name)
        if e is None:
            return {"name": name, "count": None}
        out = {"name": name, "count": e["count"]}
        if names is None or getattr(names, "state", None) != "ready":
            return out
        rel, line = e["decl"].rsplit(":", 1)
        path = self.root / rel
        try:
            text = path.read_text(errors="ignore").split("\n")[int(line) - 1]
        except (OSError, IndexError):
            return out
        bare = name.split("@")[0].split(".")[-1]
        m = re.search(r"\b" + re.escape(bare) + r"\b", text)
        if not m:
            return out
        refs = names.references(str(path), int(line), len(text[: m.start()].encode("utf-8")) + 1)
        if refs is None:
            out["lsp"] = None
            return out
        out["lsp"] = len(refs)
        if len(refs) != e["count"]:
            self.log("index-disagrees", name=name, syntax=e["count"], lsp=len(refs))
        return out
