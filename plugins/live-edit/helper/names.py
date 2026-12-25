"""Names on selection (spec 2.8, 3.3, 3.10 row 2, 4.8; plan step 10): SourceKit-LSP at the repo root, no build server.

Asked on selection only, never on the edit path. A "warming up" answer is never cached. Package names resolve; a name the
LSP can't place (app-target names, without a build server) is read-only with the fixed line.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .ledger import Ledger

APP_TARGET_LINE = "Names in the app can't be edited: the build server isn't working."  # final (round 2), 14.2 row 12
WARMING = "Still reading the project…"
INDEX_WAIT_S = 60.0  # how long a warm-up that needs the index waits for it once the name is placed
INDEX_NOTE = "SourceKit-LSP background index (made by the helper's LSP)"  # the ledger's note on each package's `.build/index-build`


def uri(path: str) -> str:
    return "file://" + urllib.parse.quote(os.path.abspath(path))


def path_of(u: str) -> str:
    return urllib.parse.unquote(u.removeprefix("file://"))


def utf16_col(text_line: str, utf8_col: int) -> int:
    """0-based UTF-16 column from a 1-based UTF-8 column: the trap of spec 4.8 (LSP counts UTF-16 units)."""
    prefix = text_line.encode("utf-8")[: utf8_col - 1].decode("utf-8", "ignore")
    return len(prefix.encode("utf-16-le")) // 2


# MARK: a project folder that moved


def index_of(package: Path) -> Path:
    """Where SourceKit-LSP's background index of a local package is made."""
    return package / ".build" / "index-build"


def depfile_roots(index: Path) -> set[str]:
    """The package folders that the depfiles of a SwiftPM build folder (`<index>/*/debug/*.build/*.d`) name before
    `/.build/index-build/`. Only the compiler writes these files, and only when it compiles: a retry in a new place rewrites
    `debug.yaml`, `description.json` and `workspace-state.json` at once, but leaves the depfiles of the old place as they are
    until a module has compiled again."""
    roots: set[str] = set()
    for d in index.glob("*/debug/*.build/*.d"):
        try:
            text = d.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for token in text.replace("\\ ", "\0").split():  # make escapes a space in a name as a backslash and a space
            head, found, _ = token.partition(f"/{index_of(Path()).relative_to('.')}/")
            if found and head.startswith("/"):
                roots.add(head.replace("\0", " "))
    return roots


def made_by_lsp(ledger: "Ledger") -> set[str]:
    """The real paths of the `.build/index-build` folders the ledger holds as made by the helper's LSP, and not removed."""
    state: dict[str, bool] = {}
    for e in ledger.entries():
        key = os.path.realpath(e["path"])
        if e["kind"] == "removed":
            state[key] = False
        elif e["kind"] == "dir" and e.get("note") == INDEX_NOTE:
            state[key] = True
    return {k for k, live in state.items() if live}


def clear_moved_index(ledger: "Ledger", worktree: Path, packages, log=None) -> list[Path]:
    """SourceKit-LSP's background index of a local package (`<package>/.build/index-build`) lives inside the project, so a
    project folder that is moved or copied takes it along. The module cache in it then fails the standard library for the LSP
    at the new place ("Loading the standard library failed"), every answer errors, and the fields stay on "Still reading the
    project…" for good (22 Dec 2026; measured on the sample app: only `<triple>/debug/ModuleCache` has to go, and the rest of
    the folder is built again from the new place). Returns the module caches removed.

    Only a cache that we can show is ours and stale: the depfiles name a package folder other than this one, and the ledger
    holds the index of each of those as made by the helper's LSP. An index with no such record (a user's own editor made it)
    is left alone, and so is everything else in the folder (`log`, when given, is told of one left alone, as `log(event, **kw)`)."""
    cleared: list[Path] = []
    made: set[str] | None = None
    for pkg in packages:
        folder = worktree / pkg
        index = index_of(folder)
        here = os.path.realpath(folder)
        # A cache is ours to clear only inside this package: a `.build` that is a link to elsewhere is not followed.
        caches = [c for c in index.glob("*/debug/ModuleCache")
                  if c.is_dir() and not c.is_symlink() and os.path.realpath(c).startswith(here + os.sep)]
        if not caches:
            continue
        elsewhere = {r for r in depfile_roots(index) if os.path.realpath(r) != here}
        if not elsewhere:
            continue
        if made is None:
            made = made_by_lsp(ledger)
        if any(os.path.realpath(index_of(Path(r))) not in made for r in elsewhere):
            if log:
                log("lsp_index_not_ours", package=str(folder), madeAt=sorted(elsewhere))
            continue
        ledger.remember("dir", index, INDEX_NOTE)  # recorded before anything in it goes: this place's index is ours now
        for cache in caches:
            shutil.rmtree(cache, ignore_errors=True)
            if not cache.exists():  # one that stayed is not reported as cleared
                cleared.append(cache)
    return cleared


class LSP:
    def __init__(self, root: Path, log: Path):
        log.parent.mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(["/usr/bin/xcrun", "sourcekit-lsp"], cwd=root, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=open(log, "w"), start_new_session=True)
        self.next_id = 0
        self.pending: dict[int, dict] = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        threading.Thread(target=self._reader, daemon=True).start()

    def _send(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        with self.write_lock:
            self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
            self.proc.stdin.flush()

    def _reader(self) -> None:
        out = self.proc.stdout
        while True:
            length = None
            while True:
                line = out.readline()
                if not line:
                    return
                line = line.strip()
                if not line:
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            message = json.loads(out.read(length))
            if "id" in message and "method" not in message:
                with self.lock:
                    slot = self.pending.pop(message["id"], None)
                if slot:
                    slot["message"] = message
                    slot["done"].set()
            elif "id" in message:
                # A server-to-client request: answer so the server never waits on us.
                result = None
                if message["method"] == "workspace/configuration":
                    result = [None for _ in (message.get("params") or {}).get("items", [])]
                self._send({"jsonrpc": "2.0", "id": message["id"], "result": result})

    def request(self, method: str, params, timeout: float = 30) -> dict:
        with self.lock:
            self.next_id += 1
            rid = self.next_id
            slot = {"done": threading.Event()}
            self.pending[rid] = slot
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        if not slot["done"].wait(timeout):
            with self.lock:
                self.pending.pop(rid, None)
            return {"error": {"message": "client-timeout"}}
        return slot["message"]

    def notify(self, method: str, params) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def stop(self) -> None:
        try:
            self.request("shutdown", None, timeout=5)
            self.notify("exit", None)
            self.proc.wait(5)
        except Exception:  # noqa: BLE001
            self.proc.kill()


class Names:
    """One SourceKit-LSP for one worktree, started right after setup step 1, in parallel with the build."""

    def __init__(self, root: Path, log: Path, warm: bool = True, failed: str | None = None):
        self.root = root
        self.log = log
        # `warm=False`: an app with no local package has no cross-module name to wait for (Maccy, plan 4 step 13), so the
        # LSP is ready once it has started; each name is then what the LSP can place (app-target names: the fixed line).
        self.warm = warm
        self.failed = failed  # set at start: the state the LSP thread ends in, so nothing races with it
        self.state = "starting"
        self.ready_s: float | None = None
        self.lsp: LSP | None = None
        self.lock = threading.Lock()
        self.cache: dict = {}
        self.flight_lock = threading.Lock()
        self.in_flight: dict = {}  # slice 9 step 7: a class lookup under way, by cache key, for a second ask to wait on
        self.docs: dict[str, tuple[int, str]] = {}
        self.warm_tries = 0
        self.last_warm_error: str | None = None
        self.last_answer: str | None = None
        self.started = time.time()
        threading.Thread(target=self._start, daemon=True).start()

    def _start(self) -> None:
        try:
            self.lsp = LSP(self.root, self.log)
            caps = {"window": {"workDoneProgress": True}, "workspace": {"workspaceFolders": True},
                    "textDocument": {"definition": {"linkSupport": False}}}
            self.lsp.request("initialize", {"processId": os.getpid(), "rootUri": uri(str(self.root)), "capabilities": caps,
                                            "workspaceFolders": [{"uri": uri(str(self.root)), "name": "repo"}]}, timeout=300)
            self.lsp.notify("initialized", {})
            if self.failed:
                self.state = f"failed: {self.failed}"
            elif self.warm:
                self.state = "warming"
            else:
                self.state = "ready"
                self.ready_s = round(time.time() - self.started, 1)
        except Exception as e:  # noqa: BLE001
            self.state = f"failed: {e}"

    def warm_with(self, path: str, line: int, col: int, await_index: bool = False) -> None:
        """Treat the LSP as ready once one name from another file answers (a real answer, not a log line). `await_index`: a
        name of the asking file's own module is placed before the index has the package, and "used N times" would read 0,
        so wait until that use is listed too (no longer than INDEX_WAIT_S)."""
        def loop():
            placed_at = None
            while self.state == "starting":
                time.sleep(0.2)
            while self.state == "warming":
                self.warm_tries += 1
                try:
                    found = self.definition(path, line, col, force=True)
                    if found and await_index:
                        placed_at = placed_at or time.time()
                        if time.time() - placed_at < INDEX_WAIT_S:
                            found = self.references(path, line, col, force=True)
                except Exception as e:  # noqa: BLE001
                    self.last_warm_error = f"{type(e).__name__}: {e}"
                    found = None
                if found:
                    self.state = "ready"
                    self.ready_s = round(time.time() - self.started, 1)
                    return
                time.sleep(1)
        threading.Thread(target=loop, daemon=True).start()

    def _sync(self, path: str) -> list[str]:
        """Keep each document open once opened (open/close on every ask kept the LSP from ever answering: plan step 10),
        and send the whole text again when the file changed."""
        text = Path(path).read_text(encoding="utf-8")
        doc = self.docs.get(path)
        if doc is None:
            self.lsp.notify("textDocument/didOpen", {"textDocument": {"uri": uri(path), "languageId": "swift", "version": 1,
                                                                      "text": text}})
            self.docs[path] = (1, text)
        elif doc[1] != text:
            version = doc[0] + 1
            self.lsp.notify("textDocument/didChange", {"textDocument": {"uri": uri(path), "version": version},
                                                       "contentChanges": [{"text": text}]})
            self.docs[path] = (version, text)
        return text.split("\n")

    def definition(self, path: str, line: int, col: int, force: bool = False) -> list | None:
        if self.lsp is None or (self.state != "ready" and not force):
            return None
        with self.lock:
            lines = self._sync(path)
            params = {"textDocument": {"uri": uri(path)},
                      "position": {"line": line - 1, "character": utf16_col(lines[line - 1], col)}}
            r = self.lsp.request("textDocument/definition", params)
            if "No language service" in str((r.get("error") or {}).get("message", "")):
                # Opened before the LSP had found this file's package: it stays without a service while open.
                self.lsp.notify("textDocument/didClose", {"textDocument": {"uri": uri(path)}})
                self.docs.pop(path, None)
        d = r.get("result")
        self.last_answer = json.dumps(r.get("error") or d)[:160]
        if isinstance(d, dict):
            d = [d]
        return d or None

    def references(self, path: str, line: int, col: int, force: bool = False) -> list | None:
        """Every use of the name at line:col (1-based, UTF-8 column), its declaration left out (plan 5 step 5, "used N
        times"); None when SourceKit-LSP can't answer (not ready, an error: no build server for app-target names, G9). Never
        cached: the index is stale for 50 s+ after an edit (slice 4)."""
        if self.lsp is None or (self.state != "ready" and not force):
            return None
        with self.lock:
            lines = self._sync(path)
            params = {"textDocument": {"uri": uri(path)},
                      "position": {"line": line - 1, "character": utf16_col(lines[line - 1], col)},
                      "context": {"includeDeclaration": False}}
            r = self.lsp.request("textDocument/references", params, timeout=20)
        if r.get("error") is not None:
            return None
        return [{"path": path_of(x["uri"]), "line": x["range"]["start"]["line"] + 1} for x in (r.get("result") or [])]

    def classify(self, path: str, line: int, col: int, name: str) -> dict:
        """What the name at line:col is, by its declaration: a token (a static member of a type in a package), or read-only."""
        if self.state.startswith("failed"):
            return {"kind": "unknown", "reason": APP_TARGET_LINE}  # read-only with the fixed line, not "warming" for good
        if self.state != "ready":
            return {"kind": "unknown", "reason": WARMING, "warming": True}  # never cached
        key = (path, line, col, name, os.stat(path).st_mtime_ns)
        # Slice 9 step 7 (#38 Q1): the warm-up after a write and the next write's own check can ask for the same key at
        # once. The second waits for the first's answer, so SourceKit-LSP is asked once. The key holds the file's mtime,
        # read before the text is sent: an answer is never filed under a newer version of the file than it was asked on.
        with self.flight_lock:
            if key in self.cache:
                return self.cache[key]
            running = self.in_flight.get(key)
            if running is None:
                self.in_flight[key] = threading.Event()
        if running is not None:
            running.wait(30)
            if key in self.cache:
                return self.cache[key]
            return self._classify(path, line, col, name, key)  # not cached (a stale answer): asked again, cold
        try:
            return self._classify(path, line, col, name, key)
        finally:
            with self.flight_lock:
                self.in_flight.pop(key).set()

    def _classify(self, path: str, line: int, col: int, name: str, key: tuple) -> dict:
        t = time.time()
        d = self.definition(path, line, col)
        ms = round((time.time() - t) * 1000)
        if not d:
            out = {"kind": "unknown", "reason": APP_TARGET_LINE, "ms": ms}
            self.cache[key] = out
            return out
        file = path_of(d[0]["uri"])
        start = d[0]["range"]["start"]["line"]
        lines = Path(file).read_text(encoding="utf-8", errors="ignore").split("\n") if os.path.exists(file) else []
        text = lines[start] if start < len(lines) else ""
        out = {"definedIn": file.replace(str(self.root) + "/", ""), "line": start + 1, "declaration": text.strip()[:120], "ms": ms}
        if name and name not in text:
            # Never cached: the LSP answers from a stale view for a moment after a change (plan 4 step 13, a revert), and
            # the cache key would keep that answer until the file changed again.
            out.update(kind="unknown", reason=f"the answer points at a line without `{name}` (stale index?)", stale=True)
            return out
        elif not file.startswith(str(self.root) + "/") or file.endswith(".swiftinterface") or "/SDKs/" in file:
            out.update(kind="system", reason="a system constant")
        elif "/Sources/" not in file:
            # Declared in the app target: read-only without a build server (degraded mode, spec 3.10 row 2).
            out.update(kind="app", reason=APP_TARGET_LINE)
        elif re.search(r"\bstatic\s+(let|var)\s+" + re.escape(name) + r"\b", text):
            # A static member in a package: a token, or (plan 5 step 2) a metric when its type isn't a token type. The
            # helper decides with the token types; here, its type and its initializer.
            kind_word, owner_name = owner(lines, start)
            m = re.search(r"\bstatic\s+(?:let|var)\s+" + re.escape(name) + r"\b\s*(?::\s*([\w.]+))?\s*(=|\{)\s*(.*)$", text)
            out.update(kind="token", options=siblings(lines, start), owner=owner_name, ownerKind=kind_word,
                       annotation=m.group(1) if m else None, init=(m.group(3).strip() if m and m.group(2) == "=" else None),
                       computed=bool(m and m.group(2) == "{"))
        else:
            out.update(kind="other", reason="a parameter, local or computed value")
        self.cache[key] = out
        return out


def owner(lines: list[str], at: int) -> tuple[str | None, str | None]:
    """The type or extension that declares the member on line `at` (0-based): ("enum", "Space"), ("extension", "ShapeStyle")."""
    bal = 0
    for i in range(at - 1, -1, -1):
        bal += lines[i].count("{") - lines[i].count("}")
        if bal > 0:
            m = re.search(r"\b(enum|struct|class|extension)\s+([\w.]+)", lines[i])
            return (m.group(1), m.group(2)) if m else (None, None)
    return (None, None)


def siblings(lines: list[str], at: int) -> list[str]:
    """The other static members of the type or extension that declares the token, as they would be written at a use site:
    `Space.s1` for `enum Space`, `.textFaint` for a member of an extension (a style or color token)."""
    bal, open_line = 0, None
    for i in range(at - 1, -1, -1):
        bal += lines[i].count("{") - lines[i].count("}")
        if bal > 0:
            open_line = i
            break
    if open_line is None:
        return []
    m = re.search(r"\b(enum|struct|extension)\s+([\w.]+)", lines[open_line])
    if not m:
        return []
    names, depth = [], 0
    for i in range(open_line, len(lines)):
        line = lines[i]
        before = depth
        depth += line.count("{") - line.count("}")
        mm = re.match(r"\s*(?:@\w+\s+)*(?:public\s+|package\s+|nonisolated\s+)*static\s+(?:let|var)\s+(\w+)", line)
        if mm and before == 1:
            names.append(mm.group(1))
        if i > open_line and depth <= 0:
            break
    prefix = "." if m.group(1) == "extension" else m.group(2) + "."
    return [prefix + n for n in names]
