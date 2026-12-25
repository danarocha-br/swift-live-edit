"""Slice 11 (plan §3): the stand-ins for Landing's four seams, and `Rig`, a helper put together around them.

Everything runs in a scratch folder: a scratch home (`Paths(home=…)`, never the user's), a scratch worktree that is a real git
repo (Undo's private ref), a scratch copy, and the real apply queue, review and undo. The splice is the real generator, as
in `test_insert.py`; the data scan, the route classifier, InjectionNext and the app are stand-ins:

| Seam | Stand-in |
|---|---|
| `data_guard` | `FixedScan`: no answer, or a hold with a fixed reason |
| `classify` | `FixedRoute`: a fixed route and reason, live values, extra files |
| `inject` | `FakeInjection`: a log file it appends "injected" or "dlopen failed" to, per file |
| `app` | `AppRecorder`: records `live`, `liveClear`, `reset` |

The panel's checks (`rows_for`, `props`, the name check) stay with `Edits.edit` and never run here: a test builds the
`Change` the checks would have built. `Rig` makes `Edits` land through its own `Landing`, so the files queue (an outside
batch, an Undo's reload) reaches the stand-ins too.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper import daemon, edits as edits_mod, landing as landing_mod, live as live_mod, review as review_mod
from helper import routes as routes_mod, undo as undo_mod
from helper.applyqueue import ApplyQueue
from helper.landing import Change, Landing
from helper.ledger import ensure_state_folders
from helper.paths import Paths

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"
# LIVE_EDIT_SKIP_SWIFT=1 runs the rest without the generator, as a machine without the Swift toolchain would.
HAVE_SWIFT = Path("/usr/bin/swift").exists() and os.environ.get("LIVE_EDIT_SKIP_SWIFT") != "1"

# The scratch app: a view with a padding, a metrics enum, two views that read it and one stored static that copied it.
VIEW, DECL, READER_A, READER_B, CAPTURER = ("Sources/V.swift", "Sources/Metrics.swift", "Sources/ReaderA.swift",
                                            "Sources/ReaderB.swift", "Sources/Capturer.swift")
SOURCES = {
    VIEW: 'import SwiftUI\n\nstruct V: View {\n    var body: some View {\n        Text("a")\n            .padding(8)\n'
          '    }\n}\n',
    DECL: "import SwiftUI\n\nenum M {\n    static let gap: CGFloat = 8\n}\n",
    READER_A: "import SwiftUI\n\nstruct A: View {\n    var body: some View { Text(\"a\").padding(M.gap) }\n}\n",
    READER_B: "import SwiftUI\n\nstruct B: View {\n    var body: some View { Text(\"b\").padding(M.gap) }\n}\n",
    CAPTURER: "import SwiftUI\n\nenum Saved {\n    static let gap = M.gap\n}\n",
}
VIEW_AT = "5:9"  # `Text("a")`, its padding on the next line
DECL_LINE = 4
# Lines the stand-in log gets. `Landing._reload` counts "[live-edit] injected" (the runtime prints "[live-edit] injected
# generation N") and reads "dlopen failed" as a module older than the change ("needs rebuild").
INJECTED = "Recompiling {name}\n[live-edit] injected generation {n}\n"
DLOPEN = ("Recompiling {name}\n💉 *** dlopen failed: dlopen(eval{n}.dylib, 0x0002): Symbol not found: "
          "_$s1M3gap12CoreGraphics7CGFloatVvau\n")
ERROR = "Recompiling {name}\n/stand-in/{rel}:1:1: error: cannot find 'x' in scope\nInjection failed\n"


def ensure_gen() -> None:
    if not GEN.is_file():
        subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                        str(GEN.parents[2])], check=True, capture_output=True)


# MARK: the stand-ins

class FixedScan:
    """`data_guard`: no answer (the files may reload), or, with `rebuild_reason` set, a rebuild for every file asked
    about."""

    def __init__(self):
        self.rebuild_reason: str | None = None
        self.calls: list[list[str]] = []

    def __call__(self, ctx, rels):
        self.calls.append(list(rels))
        if not self.rebuild_reason:
            return None
        return {"route": "rebuild", "reason": self.rebuild_reason, "id": "stand-in-scan", "ms": 1,
                "files": [{"rel": r, "route": "rebuild", "findings": [{"route": "rebuild", "reason": self.rebuild_reason}]}
                          for r in rels]}


class FixedRoute:
    """`classify`: every file on `route`, the first with `live` as its live values, then `extra` files (stored statics
    that copied a value, which the classifier names beside the files asked about)."""

    def __init__(self):
        self.route = "reload"
        self.reason = "the stand-in's reason"
        self.live: dict[str, str] = {}
        self.extra: list[str] = []
        self.calls: list[list[str]] = []

    def __call__(self, ctx, files):
        self.calls.append([f["rel"] for f in files])
        out = [{"rel": f["rel"], "route": self.route, "liveValues": dict(self.live) if i == 0 else {},
                "findings": [{"route": self.route, "reason": self.reason}]} for i, f in enumerate(files)]
        out += [{"rel": r, "route": self.route, "liveValues": {}, "findings": []} for r in self.extra]
        return {"route": self.route, "reason": self.reason, "ms": 1, "files": out}


class FakeInjection:
    """`inject`: the copy is written as the generator would, and the app's log gets the answer chosen for that file:
    `injected` (the default), `dlopen` (a stale module: "needs rebuild"), `error`, or `silent` (InjectionNext never
    answers). `delay` holds the answer back, as a real reload takes a moment. Its methods are `landing.InjectionNext`'s."""

    def __init__(self, root: Path, copy: Path, worktree: Path):
        self.copy, self.worktree = copy, worktree
        self.log = root / "app.log"
        self.log.write_text("[live-edit] injected generation 0\n")  # an earlier reload
        self.up = True
        self.pid = 4242
        self.answers: dict[str, str] = {}
        self.delay = 0.0
        self.reloads: list[str] = []  # each file as InjectionNext was asked to reload it, in order
        self.n = 0

    def running(self) -> dict | None:
        return {"pid": self.pid, "log": str(self.log)} if self.up else None

    def regenerate(self, ctx, rel: str) -> dict:
        src, dst = self.worktree / rel, self.copy / rel
        new = src.read_text() if src.is_file() else None
        old = dst.read_text() if dst.is_file() else None
        if new is None:
            return {"wrote": False, "ms": 1, "entries": []}
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(new)
        return {"wrote": new != old, "ms": 1, "entries": []}

    def nudge(self, copy_file, log, off, give_way=None) -> dict:
        rel = str(Path(copy_file).relative_to(self.copy))
        self.reloads.append(rel)
        self.n += 1
        answer = self.answers.get(rel, "injected")
        text = {"injected": INJECTED, "dlopen": DLOPEN, "error": ERROR, "silent": ""}[answer].format(
            name=Path(rel).name, rel=rel, n=self.n)

        def write():
            if self.delay:
                time.sleep(self.delay)
            with open(self.log, "a") as f:
                f.write(text)
        if self.delay:
            threading.Thread(target=write, daemon=True).start()
        else:
            write()
        return {"nudges": 0, "recompiling": bool(text)}

    def append(self, text: str) -> None:
        with open(self.log, "a") as f:
            f.write(text)


class AppRecorder:
    """`app`: every question the running app is asked, in order; `reset` fails when `reset_ok` is false."""

    def __init__(self):
        self.asked: list[tuple[str, dict | None, float]] = []
        self.reset_ok = True

    def ask(self, cmd: str, args: dict | None = None, timeout: float = 2.0) -> dict:
        self.asked.append((cmd, args, time.time()))
        if cmd == "reset" and not self.reset_ok:
            return {"ok": False, "error": "the stand-in has no screen to start again"}
        return {"ok": True}

    def cmds(self) -> list[str]:
        return [c for c, _, _ in self.asked]


# MARK: a landing that only writes

def writing_landing(root: Path, gen: Path = GEN) -> Landing:
    """A `Landing` for tests about what the generator writes (`test_insert`, `test_origin_edits`): the real splice on
    `root`, and nothing past the write: no queue, no Rebuild, no Undo, and no app (each reload answers "app not running")."""
    def splice(*args: str) -> dict:
        r = subprocess.run([str(gen), "splice", *args], capture_output=True, text=True)
        return json.loads(r.stdout.strip().splitlines()[-1])
    e = SimpleNamespace(ctx=lambda: SimpleNamespace(worktree=root), tree_lock=threading.Lock(), splice=splice, mtimes={},
                        known={}, queue=None, routes=None, live=None, lines=[],
                        origin_count=lambda ctx, name, rel, line=None: (None, None), rebuild_waiting=lambda: False)
    return Landing(SimpleNamespace(undo=None, app_rec=None), e, data_guard=lambda ctx, rels: None,
                   classify=lambda ctx, files: {"route": "reload", "reason": "", "files": []},
                   inject=SimpleNamespace(running=lambda: None), app=AppRecorder())


def write_through(landing: Landing, change: Change) -> str:
    """`change` landed by `landing`; the written file's new text. Fails when nothing was written."""
    row = landing.land(change)
    if not row.get("writtenAt"):
        raise AssertionError(f"nothing was written: {row}")
    return (landing.e.ctx().worktree / change.rel).read_text()


# MARK: the rig

def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


class Rig:
    def __init__(self, root: Path):
        self.root = root
        self.paths = Paths(home=root / "home", plugin_data=root / "pdata")  # a scratch home, never the real one
        ensure_state_folders(self.paths)
        (root / "App").mkdir()
        self.wt = (root / "App").resolve()
        for rel, text in SOURCES.items():
            (self.wt / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.wt / rel).write_text(text)
        git(self.wt, "init", "-q", "-b", "main")
        git(self.wt, "config", "user.email", "t@example.invalid")
        git(self.wt, "config", "user.name", "t")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "scratch app")
        self.copy = root / "copy"
        self.copy.mkdir()
        for rel, text in SOURCES.items():  # the copy starts as the build made it
            (self.copy / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.copy / rel).write_text(text)
        self.ctx = SimpleNamespace(worktree=self.wt, copy=self.copy, gen_state=root / "gen-state", wt=root / "wt",
                                   config=SimpleNamespace(entry_points=[]), manifest=root / "manifest.json",
                                   commands=SimpleNamespace(command_for=lambda path: None))

        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.wt
        self.h.turns = SimpleNamespace(machine=SimpleNamespace(state="closed", turns=0))
        self.e = edits_mod.Edits(self.h)
        self.h.edits = self.e
        self.e.ctx = lambda: self.ctx
        self.e.gen = lambda: GEN  # the repo's build of the generator, not one built in the scratch home
        self.e.written = lambda data: None  # the rows' warm-up after a write asks SourceKit-LSP: not part of a landing
        self.e.live = live_mod.Live(self.e)
        self.e.routes = routes_mod.Routes(self.e)
        self.e.queue = ApplyQueue(self.e)
        web = SimpleNamespace(routes={})
        self.review = review_mod.install(self.h, web)
        self.undo = undo_mod.install(self.h, web)

        self.scan = FixedScan()
        self.route = FixedRoute()
        self.inject = FakeInjection(root, self.copy, self.wt)
        self.app = AppRecorder()
        self.landing = Landing(self.h, self.e, data_guard=self.scan, classify=self.route, inject=self.inject, app=self.app)
        self.e.landing = self.landing  # the files queue and Undo land through it too
        # The generator's own refusals, which no test can race it into: a writing verb here answers this instead.
        self.splice_answers: dict[str, dict] = {}
        real_splice = self.e.splice

        def splice(*args: str) -> dict:
            if args and args[0] in self.splice_answers:
                return dict(self.splice_answers[args[0]])
            return real_splice(*args)
        self.e.splice = splice
        self.answer: dict | None = None  # Undo's answer to the page, beside its row

    def close(self) -> None:
        pass

    # MARK: driving it

    def rows_since(self, off: int) -> list[dict]:
        f = self.paths.state / "edits.jsonl"
        if not f.exists():
            return []
        with open(f) as fh:
            fh.seek(off)
            return [json.loads(l) for l in fh.read().splitlines() if l.strip()]

    def rows_size(self) -> int:
        f = self.paths.state / "edits.jsonl"
        return f.stat().st_size if f.exists() else 0

    def land(self, change: Change) -> dict:
        """As the queue's worker lands a change: holding `Edits.lock`. An Undo that wrote keeps its answer, as
        `Undo.undo` gives the page, in `answer`."""
        if change.kind == "metric" and change.uses is None:
            # What the panel's row showed, as its check passes it on: the label, and the count ("used 2 times").
            change = replace(change, uses=2, row={"label": "Gap", **change.row})
        with self.e.lock:
            out = self.landing.land(change)
        if change.kind == "restore" and out.get("by"):
            self.answer = self.undo.answer(change.step)
        return out

    def held_by_turn(self, rel: str) -> None:
        """Claude's open turn holds `rel` (it changed it): a panel write to it joins the turn's held files."""
        old = (self.wt / rel).read_text()
        with self.e.queue.cv:
            self.e.queue.held[rel] = {"rel": rel, "old": old, "new": old, "at": time.time(), "lastAt": time.time()}

    def needs_rebuild(self, rel: str, reason: str = "a stored property was added") -> None:
        """`rel` already waits for a Rebuild (the running app has its old layout)."""
        self.e.routes.needs_rebuild[rel] = reason

    def write(self, rel: str, text: str) -> tuple[str | None, str]:
        p = self.wt / rel
        old = p.read_text() if p.is_file() else None
        p.write_text(text)
        return old, text

    def panel_step(self, rel: str, old: str, new: str, **row) -> dict:
        """A panel write as `Edits.edit` records one, without the splice: the snapshot, the write, the Changes step."""
        p = self.wt / rel
        self.undo.before_write([rel])
        p.write_text(p.read_text().replace(old, new, 1))
        self.e.known[rel] = p.read_text()
        (self.copy / rel).write_text(p.read_text())  # the step's own landing reloaded it
        step = self.review.panel_write({"label": row.pop("label", "Gap")},
                                       {"writtenAt": 1, "file": rel, "lc": "1:1", "lineAt": 1, "from": old, "new": new,
                                        **row})
        self.undo.panel_step(step, {"writtenAt": 1, "file": rel, **row})
        return step

    def set_failsafe(self, seconds: float) -> float:
        """How long a reload waits for InjectionNext at most (ten minutes in the helper); returns the old value."""
        old = landing_mod.FAILSAFE_S
        landing_mod.FAILSAFE_S = seconds
        return old

    def reloads(self) -> list[str]:
        return list(self.inject.reloads)
