"""Landing (slice 11, plan §3; `CONTEXT.md`: Land, Route, Held, Needs a rebuild).

One way in for every change that lands: a panel edit (a value, an insert or a reset), a metric edit, a batch already on
disk (Claude's, a hand save), and an Undo. A `Change` goes in, and the row that says how it landed comes out: the row
`edits.jsonl` keeps, with today's keys (rule 64).

No other helper code writes an app source file, reloads one, or makes one wait for a Rebuild (rule 62). The Rebuild itself,
the prime at start and Done's commit aren't landings.

What a caller must know:
- `land` runs on the apply queue's worker, which holds `Edits.lock`. A panel edit and an Undo reach it through
  `queue.run_panel`, an outside batch from the worker directly.
- The caller has already decided to write: the panel's checks (`rows_for`, `props`, the name check, the generator's
  `plan`) stay with it (Q10), and their answers come in the `Change` (`string`, `uses`, the row's `label` and
  `originName`). So `land` needs no SourceKit-LSP.
- It never raises for a refusal: a refusal is a row with `ok: false` and its line, as today.
- `land` writes the `edits.jsonl` row for an outside batch and an Undo; `Edits.edit` writes the panel's, after its Changes
  record and pictures. An Undo's pictures and Changes hooks run here, as the queue runs them around an outside batch.

Where the kinds land differently today (the plan's §2 table), the difference is a named value in `RULES`, one row per kind.
Where they no longer differ, there is no value: a reload InjectionNext answers with `dlopen failed` (a module in the app
is older than the change) waits for a Rebuild with STALE for every kind (spec 4.10, step 5), and a change whose route is
`reset` starts the screen again after every reload was injected (step 6).
The sequence reads those values; nothing else here tells the kinds apart. A fix in steps 3–6 changes or removes a value.

Landing still reaches into `Edits` for the tree lock, `mtimes`, `known`, the queue, the Rebuild's `routes` and `live`
(plan §7.1 risk 7: moving those waits for candidate 6).
"""
from __future__ import annotations

import difflib
import json
import os
import shlex
import subprocess
import time
from dataclasses import dataclass, field as dc_field, replace
from pathlib import Path
from typing import Callable

from . import appctl, datamode, injection
from .fields import APPLIED_HIDDEN

FAILSAFE_S = 600.0  # not a short timeout: only there so a thread never waits forever (14.3 row 2)
# A reload's result when a Rebuild asked for the copy while it waited for InjectionNext: the Rebuild builds what it wrote.
REBUILD_TOOK_OVER = "a rebuild took over before it reloaded"
HELD_ROW = "held"  # `result` of a row whose file waits for a Rebuild. Step 7 left the word: rows are written out (rule 64) and
                   # `tools/queue-check`, `tools/turn-harness` and `images.py` read it, as do rows written before the rename.
NEEDS_REBUILD_RESULT = "needs rebuild"  # a reload's result for a stale module (`dlopen failed`)
# A reload InjectionNext answers with `dlopen failed` ("symbol not found"): the Rebuild line, never Claude (spec 4.10).
STALE = "another module in the running app is older than this change (a symbol it needs isn't there yet)"
CLAUDE_CHANGED = "Claude changed this file while the panel was writing it. Nothing was written."
WRITTEN_HELD_TURN = "Written. It reloads when Claude finishes."
# The chat lines of a change that didn't come from the panel, by `Rules.says`. The Undo's own are final (the user, round 13,
# S11-7 to 9); a change outside the panel keeps the words it had (slice 2). An Undo's Rebuild line is the Rebuild line alone:
# "Undid the last step: …" came first and names the files.
CHAT_LINES = {
    "outside": {"reloaded": "Reloaded {file} after a change outside the panel ({s:.1f} s)",
                "failed": "{file} changed outside the panel and didn't reload: {reason}",
                "rebuild": "{files} changed outside the panel. {text}"},
    "undo": {"reloaded": "Reloaded {file} after the undo ({s:.1f} s)",  # final (round 13)
             "failed": "{file} didn't reload after the undo: {reason}",  # final (round 13)
             "rebuild": "{text}"},  # final (round 13)
}
DROP = ("-emit-dependencies-path", "-emit-const-values-path", "-emit-reference-dependencies-path",
        "-serialize-diagnostics-path", "-o", "-index-store-path", "-index-unit-output-path", "-emit-module-path",
        "-emit-module-doc-path", "-emit-module-source-info-path", "-supplementary-output-file-map")

# Keys of the caller's row that are part of the request, not of the `edits.jsonl` row.
REQUEST_KEYS = ("liveKey", "originName", "label", "selection", "chain")


def refuse(row: dict, reason: str) -> dict:
    row.update(ok=False, line=f"Didn't write: {reason}")
    return row


@dataclass(frozen=True)
class Change:
    """One change to land. Build it with the constructors, never directly.

    `expect` and `to` are as the panel shows them (a string field unquoted: `string` says so); `at` is `"line:column"`
    of the write. `row` is the row the caller began: `returnAt`, `receivedAt` (ms), `queueWaitMs`, `branchMark`, and the
    request's `liveKey`, `originName` and `label`; for an insert or a reset its `field` (`+prop` or `-prop`), `from` and
    `to`. `on_written` is called once the write is in the file, before its reload is waited for."""
    kind: str
    rel: str | None = None
    at: str | None = None
    field: str | None = None
    expect: str | None = None
    to: str | None = None
    spec: dict | None = None
    name: str | None = None
    readers: tuple[str, ...] = ()
    row: dict = dc_field(default_factory=dict)
    files: tuple[dict, ...] = ()
    step: dict | None = None
    string: bool = False
    uses: int | None = None  # a metric's uses, as the panel's row counted them ("used N times")
    queued: dict | None = None
    on_written: Callable[[], None] | None = dc_field(default=None, compare=False)

    # The splice kinds.
    @staticmethod
    def value(rel: str, at: str, field: str, expect: str, value: str, row: dict, *, string: bool = False,
              on_written=None) -> "Change":  # splice apply
        return Change("value", rel=rel, at=at, field=field, expect=expect, to=value, row=dict(row), string=string,
                      on_written=on_written)

    @staticmethod
    def insert(rel: str, at: str, spec: dict, row: dict, *, on_written=None) -> "Change":  # splice insert
        return Change("insert", rel=rel, at=at, field=row.get("field"), expect=row.get("from"), to=row.get("to"),
                      spec=dict(spec), row=dict(row), on_written=on_written)

    @staticmethod
    def remove(rel: str, at: str, spec: dict, row: dict, *, on_written=None) -> "Change":  # splice remove (a reset)
        return Change("remove", rel=rel, at=at, field=row.get("field"), expect=row.get("from"), to=row.get("to"),
                      spec=dict(spec), row=dict(row), on_written=on_written)

    @staticmethod
    def metric(decl: str, name: str, expect: str, value: str, readers, row: dict, *, string: bool = False,
               uses: int | None = None, on_written=None) -> "Change":  # splice decl-apply
        """`decl` is the declaration's `"file:line"`; `readers`, the files that read it (H10), in the order they reload."""
        rel, line = decl.rsplit(":", 1)
        return Change("metric", rel=rel, at=f"{int(line)}:1", field=f"={rel}:{int(line)}:{name}", name=name,
                      expect=expect, to=value, readers=tuple(readers), row=dict(row), string=string, uses=uses,
                      on_written=on_written)

    # The other two.
    @staticmethod
    def on_disk(files, *, queued: dict | None = None) -> "Change":  # Claude's batch, a hand save: [{rel, old, new}]
        """`files` in module order; `queued`, how each waited in the apply queue (rel → {seenAt, waitS, coalesced})."""
        return Change("on_disk", files=tuple(dict(f) for f in files), queued=queued)

    @staticmethod
    def restore(step: dict | None, asked_at: float | None = None) -> "Change":  # Undo: the recorded text, its readers
        """`step` is Undo's state (`Undo.state()`): the last step's files, its snapshot and what it left; for a metric
        step, the files that read it (`readers`) and its name (`metric`). `asked_at`: when the page asked (default now),
        so the row's `waitS` is how long the Undo waited in the queue."""
        step = dict(step) if step else None
        return Change("restore", step=step, readers=tuple((step or {}).get("readers") or ()),
                      name=(step or {}).get("metric"),
                      row={"receivedAt": round((asked_at or time.time()) * 1000, 1)})

    @property
    def line(self) -> int:
        return int(str(self.at).split(":")[0])

    @property
    def column(self) -> int:
        return int(str(self.at).split(":")[1])


# MARK: how each kind lands (the plan's §2 table)

@dataclass(frozen=True)
class Rules:
    """One kind's row of §2's table. Each field names what that kind does today; the values in quotes are the only ones."""
    verb: str | None          # the splice's writing verb (None where `write` isn't "splice")
    write: str                # who writes the file: "splice" (here), "compare and swap" (Undo's, here), "its author"
                              # (on disk already when it comes)
    splice_args: str          # what the splice is given: "name, from, to", "spec" (an insert's or a reset's)
    row_keys: str             # the panel's row adds: "none", "op, prop, spec", "declaration, metric, readers"
    batch_hooks: str          # the queue's `before_batch`, `after_batch`, `after_files` (pictures, Changes record):
                              # "the queue runs them", "here", "none" (a panel edit's are `Edits.edit`'s own)
    turn: str                 # Claude's open turn: "join" (written, reloads when Claude finishes), "upstream" (the queue
                              # held the turn's files and released them), "refuse"
    own_waiting: str          # the change's own file already waits for a Rebuild: "waits" (the change waits with it, written
                              # but not reloaded) or "skipped" (the rest of the batch lands without it)
    readers_wait: str         # with readers, does a waiting file make the whole change wait (rule 65)? "with the change" (the
                              # change's own files and its readers wait together) or "alone" (each file by itself)
    reader_in_turn: str       # a reader held for Claude's open turn: "reloads" (nothing to do with it), "waits for Claude"
                              # (it joins the held files, the rest reload now, Q6). Read only where `readers` isn't "none".
    live: str                 # live values: "override route" (4.2), "any route" (4.10)
    clock: str                # what the row's time is of: "live value" (when the screen showed it, else the reload), "none"
    extra: str                # the classifier's extra files, reloaded with `force` (their own text didn't change): "reloaded"
                              # after the change's own files, or "after the readers" (a metric's, in the same list)
    readers: str              # "none", "one at a time" (H10: in order, stopping at the first that doesn't reload)
    voice: str                # "panel": one row line, `Edits.edit` writes the row; "outside": a line per file, written here
    says: str                 # the wording of those chat lines (S11-7 to 9): "outside" (a change outside the panel),
                              # "undo" (an Undo's own). Read only where `voice` is "outside".
    lines_changed: str        # "pairs" (removed and added lines over two), "longer side"
    place: str                # what the "Landed in your files" line names: "written line", "declaration"
    review: str               # the Changes step's text: "origin" (only when the row names an origin), "op" (added, removed)
    unchanged: str            # a write the splice found already there: "recorded" (the watcher's books take the file's time;
                              # a save that hasn't landed is left for its next look), "not recorded"


PANEL = Rules(verb="apply", write="splice", splice_args="name, from, to", row_keys="none", batch_hooks="none",
              turn="join", own_waiting="waits", readers_wait="alone", reader_in_turn="reloads", live="override route",
              clock="live value", extra="reloaded", readers="none", voice="panel", lines_changed="pairs",
              place="written line", review="origin", unchanged="recorded", says="outside")
INSERT = replace(PANEL, verb="insert", splice_args="spec", row_keys="op, prop, spec", lines_changed="longer side",
                 review="op")
ON_DISK = Rules(verb=None, write="its author", splice_args="name, from, to", row_keys="none",
                batch_hooks="the queue runs them", turn="upstream", own_waiting="skipped", readers_wait="alone",
                reader_in_turn="reloads", live="any route", clock="none", extra="reloaded", readers="none",
                voice="outside", lines_changed="pairs", place="written line", review="origin", unchanged="not recorded",
                says="outside")
RULES = {
    "value": PANEL,
    "insert": INSERT,
    "remove": replace(INSERT, verb="remove"),
    "metric": replace(PANEL, verb="decl-apply", row_keys="declaration, metric, readers", readers_wait="with the change",
                      reader_in_turn="waits for Claude", clock="live value", extra="after the readers",
                      readers="one at a time", place="declaration", unchanged="not recorded"),
    "on_disk": ON_DISK,
    # Q8: its own kind, queued like a panel edit. As a batch on disk but for live values (the panel's rule, item 10) and
    # its readers (Q7: a metric step's, one at a time, as the edit reloaded them).
    # And, for a metric step, step 4's two rules: a declaration or reader waiting for a Rebuild makes the whole
    # Undo wait, and a reader in Claude's turn waits for Claude.
    "restore": replace(ON_DISK, write="compare and swap", batch_hooks="here", turn="refuse", live="override route",
                       readers="one at a time", own_waiting="skipped", readers_wait="with the change",
                       reader_in_turn="waits for Claude", says="undo"),
}
KINDS = tuple(RULES)


@dataclass
class Written:
    """What a landing wrote, or found on disk: [{rel, old, new}], and when (None: on disk before the landing)."""
    files: list[dict]
    at: float | None = None


# MARK: the four seams, as production has them (plan §3)

class DataScan:
    """`data_guard`: the generator's data scan before a reload (decision E1). None, or a "rebuild" answer: the files
    wait for a Rebuild. `last_ms`: how long its last scan took."""

    def __init__(self, edits):
        self.e = edits

    def __call__(self, ctx, rels: list[str]) -> dict | None:
        return self.e.data_guard(ctx, rels)

    @property
    def last_ms(self):
        return self.e.last_guard_ms


class RouteClassifier:
    """`classify`: the generator's route classifier: `{route, reason, ms, files: [{rel, route, liveValues, findings}]}`,
    where `files` may name more files than were asked about (the stored statics that copied a value)."""

    def __init__(self, edits):
        self.e = edits

    def __call__(self, ctx, files: list[dict]) -> dict:
        if self.e.routes is None:
            return {"route": "reload", "reason": "", "files": []}
        return self.e.routes.router.classify(ctx, files)


class InjectionNext:
    """`inject`: the copy written again and InjectionNext waited for, through the app's log."""

    def __init__(self, helper, edits):
        self.h = helper
        self.e = edits

    def running(self) -> dict | None:
        """The app as `appctl` knows it: `{pid, log}`, or None."""
        return appctl.running(self.h.paths)

    def regenerate(self, ctx, rel: str) -> dict:
        """The one file regenerated into the copy, and the manifest kept up with it."""
        report = self.e.regenerate(ctx, rel)
        self.e.update_manifest(ctx, rel, report)
        return report

    def nudge(self, copy_file: Path, log: Path, off: int, give_way=None) -> dict:
        return injection.nudge(copy_file, log, off, give_way=give_way)


class App:
    """`app`: what the running app is asked: live values (`live`, `liveClear`) and `reset`."""

    def __init__(self, helper):
        self.h = helper

    def ask(self, cmd: str, args: dict | None = None, timeout: float = 2.0) -> dict:
        return self.h.ask_app(cmd, args, timeout=timeout)


# MARK: Landing

class Landing:
    def __init__(self, helper, edits, *, data_guard, classify, inject, app):
        self.h = helper
        self.e = edits
        self.data_guard = data_guard
        self.classify = classify
        self.inject = inject
        self.app = app
        self._waits_with: dict[str, list[str]] = {}  # a file waiting for a Rebuild only because these do (rule 65)
        self.longest_wait_s = 0.0
        self.carried: dict[str, str] = {}  # saves a reload took along before they landed themselves (`_unlanded_layout`)
        self.reloaded: dict[str, str | None] = {}  # each file reloaded since the running build, and its text then

    def new_build(self) -> None:
        """The app runs a new build, made from a new copy: no reload is ahead of it."""
        self.reloaded.clear()

    def app_has(self, rel: str, built: str | None) -> str | None:
        """The text of `rel` the app runs: the last one reloaded since the build, else the one that was built."""
        return self.reloaded.get(rel, built)

    def land(self, change: Change) -> dict:
        """The change, landed: the row that says how (today's keys, rule 64). Never raises for a refusal."""
        if change.kind not in KINDS:
            raise ValueError(f"no such kind of change: {change.kind}")
        rules = RULES[change.kind]
        ctx = self.e.ctx()
        t_start = time.time()
        swapped = None
        if rules.write == "compare and swap":  # Undo's write comes first: a refusal has no row; its files are known
            swapped = self._swap(change, rules)
            if not isinstance(swapped, Written):
                return swapped  # Undo's refusal, word for word
            wait_s = round(max(0.0, t_start - change.row["receivedAt"] / 1000), 2)
            change = replace(change, files=tuple(swapped.files), queued={
                f["rel"]: {"seenAt": None, "waitS": wait_s, "coalesced": 0} for f in swapped.files})
        if rules.voice == "outside":
            row = {"files": [f["rel"] for f in change.files], "by": "file change", "queued": change.queued,
                   "load": round(os.getloadavg()[0], 1)}
        else:
            row = self._panel_row(change, rules, t_start)
        written = swapped if rules.write == "compare and swap" else self._write(ctx, change, rules, row)
        if written is not None:
            if rules.batch_hooks == "here":
                self._hook("before_batch", [f["rel"] for f in written.files])
            self._land(ctx, change, rules, row, written)
        if row.get("ok") and row.get("branchMark") == "hidden":
            row["line"] += f" · {APPLIED_HIDDEN}"  # spec 6.6: the branch not on screen
        if rules.voice == "panel" and row.get("ok") and row.get("readersHeld"):
            row["line"] += ". " + _held_for_claude(row["readersHeld"])  # only a panel row has a line; last: after the branch's ending
        if rules.voice == "outside":
            with open(self.h.paths.state / "edits.jsonl", "a") as out:
                out.write(json.dumps(row, default=str) + "\n")
        if rules.batch_hooks == "here" and written is not None:
            self._hook("after_batch", [f["rel"] for f in written.files], row)
            self._hook("after_files", written.files, row)
        return row

    def _hook(self, name: str, *args) -> None:
        """One of the files queue's batch hooks (`before_batch`, `after_batch`, `after_files`): never stops the landing.
        Unlike the files queue, which runs them outside `Edits.lock`, an Undo runs them inside `run_panel`'s turn, under
        it, as a panel edit takes its before-image: a Rebuild asked for meanwhile waits for the after-image too."""
        q = self.e.queue
        if q is not None:
            q.around(getattr(q, name), *args)

    def _panel_row(self, change: Change, rules: Rules, t_start: float) -> dict:
        """The panel's row: what the change says, over the row its caller began (whose own keys win, but for the place
        and what the change itself writes)."""
        row = {"file": change.rel, "lc": change.at, "field": change.field, "from": change.expect, "to": change.to,
               "returnAt": None, "receivedAt": None, "load": round(os.getloadavg()[0], 1)}
        row.update({k: v for k, v in change.row.items() if k not in REQUEST_KEYS})
        row["file"] = change.rel
        if rules.row_keys == "op, prop, spec":
            row.update(op=rules.verb, prop=str(change.field)[1:].split(".")[0], spec=dict(change.spec))
        if rules.row_keys == "declaration, metric, readers":
            row.update(declaration=f"{change.rel}:{change.line}", metric=change.name, readers=list(change.readers))
        if row.get("queueWaitMs") is None and row.get("receivedAt"):
            row["queueWaitMs"] = round(t_start * 1000 - float(row["receivedAt"]))
        return row

    # MARK: the write

    def _write(self, ctx, change: Change, rules: Rules, row: dict) -> Written | None:
        """The one write: under the tree lock (the watcher's look never sees half of it), Undo's snapshot first, the
        splice, the "Claude changed" refusal, then the watcher's bookkeeping. None when nothing was written: `row` then
        says why. A change already on disk is written by its author."""
        if rules.write == "its author":
            return Written([{"rel": f["rel"], "old": f.get("old"), "new": f.get("new")} for f in change.files])
        rel = change.rel
        real = ctx.worktree / rel
        expect = json.dumps(change.expect, ensure_ascii=False) if change.string else change.expect
        args = [json.dumps(change.spec)] if rules.splice_args == "spec" else [change.name or change.field, expect,
                                                                            change.to]
        with self.e.tree_lock:
            before, had = real.read_text(encoding="utf-8"), self.e.known.get(rel)
            if getattr(self.h, "undo", None) is not None:
                self.h.undo.before_write([rel])  # plan 6 step 5: the step's files before its write
            t_w0 = time.time()
            out = self.e.splice(rules.verb, "clean", str(real), change.at, *args)
            t_written = time.time()
            if not out.get("ok"):
                if out.get("id") == "claude-changed":  # the compare and swap just before the rename (rule 9)
                    row["refusal"] = "claude-changed"
                    refuse(row, CLAUDE_CHANGED)
                    return None
                refuse(row, out.get("error", "the splice refused"))
                return None
            unlanded = had is not None and had != before  # a save the watcher hasn't landed: it stays to be seen
            if not out.get("unchanged") or (rules.unchanged == "recorded" and not unlanded):
                after = real.read_text(encoding="utf-8")
                self.e.mtimes[rel] = _mtime(real)
                self.e.known[rel] = after
        if out.get("unchanged"):
            row.update(ok=False, result="unchanged", line=f"Didn't write: the file already holds `{out['new']}`")
            return None
        diff = [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
                if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        if rules.lines_changed == "longer side":
            changed = max(len([l for l in diff if l[0] == "+"]), len([l for l in diff if l[0] == "-"]))
        else:
            changed = len(diff) // 2 or len(diff)
        new = change.to if rules.splice_args == "spec" else json.loads(out["new"]) if change.string else out["new"]
        row.update(new=new, changedLines=changed, writtenAt=round(t_written * 1000, 1),
                   spliceMs=round((t_written - t_w0) * 1000), lineAt=int(out.get("line") or change.line))
        if change.on_written is not None:
            change.on_written()
        # The old side is what the app has: a save the watcher hasn't landed yet is part of what this write brings, so the
        # route is asked about both.
        return Written([{"rel": rel, "old": had if had is not None else before, "new": after}], t_written)

    # MARK: the landing sequence

    def _land(self, ctx, change: Change, rules: Rules, row: dict, w: Written) -> None:
        """The turn, the data check, the route, waiting for a Rebuild, live values, the reloads, the clear, the reset,
        the lines. `row` is filled in."""
        own = [f["rel"] for f in w.files]
        readers = list(change.readers)
        where, name = self._where(ctx, change, rules, row) if rules.voice == "panel" else (None, change.name)
        landed = f"Landed in your files: {where}, {row.get('changedLines')} line changed"
        q, routes = self.e.queue, self.e.routes

        # Claude's turn: a file it holds is written now, and reloads with the rest when Claude finishes (rule 10).
        if rules.turn == "join" and q is not None and any(q.is_held(f["rel"]) for f in w.files):
            for f in w.files:
                if q.is_held(f["rel"]):
                    q.join_held(f["rel"], f["new"])
            row.update(ok=True, result="held-turn", route="held-turn", line=f"{landed}. {WRITTEN_HELD_TURN}")
            return

        # The data check, then the route, classified together.
        guard = self.data_guard(ctx, own + readers)
        guard_ms = getattr(self.data_guard, "last_ms", None)
        answer = guard or self.classify(ctx, w.files)
        extra = [f["rel"] for f in answer.get("files", []) if f["rel"] not in own and f["rel"] not in readers]
        if rules.extra == "after the readers":
            readers += extra
        if rules.write == "its author":
            for f in w.files:  # a panel write that went ahead of this batch already has the file as it is: kept
                if self.e.known.get(f["rel"]) != _disk(ctx.worktree / f["rel"]):
                    self.e.known[f["rel"]] = f["new"]
        needs_rebuild = routes.needs_rebuild if routes else {}
        if rules.readers_wait == "with the change" and readers:  # rule 65: a waiting file makes the whole change wait
            scope = own + readers
        else:
            scope = own if rules.own_waiting == "waits" else []
        # A reader saved a moment ago, and not landed yet, with a change that needs a Rebuild: the edit waits with it (rule 65).
        saved = {}
        if rules.readers_wait == "with the change" and answer["route"] != "rebuild":
            for f in readers:
                in_turn = rules.reader_in_turn == "waits for Claude" and q is not None and q.is_held(f)
                if f not in needs_rebuild and not in_turn and (why := self._unlanded_layout(ctx, f)) is not None:
                    saved[f] = why
        waits_already = {**needs_rebuild, **saved}
        waiting = [r for r in scope if r in waits_already]
        self._waits_with = {f: rs for f, rs in self._waits_with.items() if f in needs_rebuild}  # a Rebuild took the rest
        if answer["route"] == "rebuild":
            for f in own:
                self._waits_with.pop(f, None)  # it waits for a reason of its own now
        elif waiting:
            # The running app still has this file's old layout: a reload of it would fail. It waits with the rest, and
            # so do the change's own files, written but not reloaded: a Rebuild takes them all.
            reason = waits_already[waiting[0]]
            causes = list(dict.fromkeys(c for r in waiting for c in self._waits_with.get(r, [r])))
            answer = _rebuild_answer(own + [r for r in waiting if r not in own], reason, waits_already,
                                     line=_waiting_line(causes, own, waits_already))
            for f in own:
                if f not in needs_rebuild:
                    self._waits_with[f] = causes
        row.update(guard=(guard or {}).get("id"), guardMs=guard_ms,
                   route=answer["route"], routeReason=answer.get("reason"), routeMs=answer.get("ms"))
        if rules.readers == "one at a time":
            row["readers"] = readers
        if answer["route"] == "rebuild":
            text = routes.wait_for_rebuild(ctx, answer)
            row["result"] = HELD_ROW
            if rules.voice == "panel":
                row.update(ok=True, line=f"{landed}. {text}")
            else:
                self._say(CHAT_LINES[rules.says]["rebuild"].format(files=", ".join(own), text=text), True)
            return

        # A reader in Claude's open turn waits for Claude (Q6): it joins the held files, and the rest reload now (rule 10).
        if rules.reader_in_turn == "waits for Claude" and q is not None:
            deferred, readers = self._hold_readers_for_claude(ctx, q, readers)
            if deferred:
                row["readersHeld"] = deferred
                if rules.voice == "outside":
                    self._say(_held_for_claude(deferred), True)

        # Live values first: shown at once, then compiled in by the reload, and cleared after it (spec 4.2, 4.10).
        live_keys, t_live = [], None
        if self.e.live is not None and (rules.live == "any route" or answer["route"] == "override"):
            values = {}
            for fa in answer.get("files", []):
                for k, text in (fa.get("liveValues") or {}).items():
                    v = self.e.live.number(ctx, text)
                    if v is not None:
                        values[k] = v
            if values:
                reply = self.app.ask("live", {"values": values}, timeout=1.0)
                t_live = time.time()
                live_keys = list(values)
                row.update(live=values, liveOk=bool(reply.get("ok")), liveAt=round(t_live * 1000, 1))

        # The reloads: the change's own files, one at a time, then its readers.
        t0 = time.time()
        results, layouts = [], {}  # layouts: the files that can't reload as they are on disk by now, each with why
        for f in own + (extra if rules.extra == "reloaded" else []):
            # A file already waiting for a Rebuild is not tried, and keeps its reason: an extra file on every path, the
            # change's own file where the kind skips it (an own file of a panel edit that waits made the whole change wait).
            if f in needs_rebuild and (f not in own or rules.own_waiting == "skipped"):
                continue
            # The classifier's extra files didn't change themselves: `force` saves their copy again (as for a reader).
            force = f not in own or self._carried(ctx, f)
            if (why := self._unlanded_layout(ctx, f)) is not None:
                if f not in own:
                    continue  # an extra file: it lands as its own change, which compiles it against this one too
                layouts[f] = why
                r = {"result": NEEDS_REBUILD_RESULT, "ms": 0, "errors": [why]}
            else:
                r = self._reload(ctx, f, 0, {}, {}, w.at or time.time(), force=force)
            results.append({"file": f, **r})
            if rules.voice == "outside":
                if r["result"] == "injected":
                    self._say(CHAT_LINES[rules.says]["reloaded"].format(file=f, s=r["ms"] / 1000), True)
                else:
                    self._say(CHAT_LINES[rules.says]["failed"].format(file=f, reason=_reason(r)), False)
        ok = all(r["result"] == "injected" for r in results)
        failed = None
        if rules.readers == "one at a time":
            reloads = []
            mine = [r for r in results if r["file"] in own]
            if mine and all(r["result"] == "injected" for r in mine):
                for f in readers:
                    if (why := self._unlanded_layout(ctx, f)) is not None:
                        layouts[f] = why
                        rr = {"result": NEEDS_REBUILD_RESULT, "ms": 0, "errors": [why]}
                    else:
                        rr = self._reload(ctx, f, 0, {}, {}, time.time(), force=True)
                    reloads.append({"file": f, **{k: rr.get(k) for k in ("result", "ms", "errors")}})
                    if rr["result"] != "injected":
                        break
            row["readerReloads"] = reloads
            row["batchMs"] = round((time.time() - t0) * 1000)
            failed = next((x for x in reloads if x["result"] != "injected"), None)
        stale = [r["file"] for r in results if r["result"] == NEEDS_REBUILD_RESULT]
        rebuild_line = None
        if stale and routes:  # a stale module waits for a Rebuild, never for Claude, whatever the kind (spec 4.10)
            why = layouts.get(stale[0], STALE)
            rebuild_line = routes.wait_for_rebuild(ctx, _rebuild_answer(stale, why, {f: layouts.get(f, STALE) for f in stale}))
            if rules.voice == "panel":
                row.update(route="rebuild", routeReason=why)
        if live_keys:
            self.app.ask("liveClear", {"keys": live_keys}, timeout=1.0)
            row["liveClearedAt"] = round(time.time() * 1000, 1)
        # The metric's name; the declaration's own when the row has no origin name and the index can't say (S11-6).
        reads = f"`{failed['file']}` reads `{name or change.name}`" if failed else None  # final (round 13)
        reader_reason = f"{reads} and didn't reload" if failed else None
        if failed and routes and failed["result"] != REBUILD_TOOK_OVER:  # that Rebuild is already on its way
            waits, stored, said = [failed["file"]], reader_reason, None  # (stored: what the Rebuild's list keeps; said: the line)
            if failed["result"] == NEEDS_REBUILD_RESULT:
                # A stale module, as for the change's own file, and the metric edit waits whole (rule 65): the declaration
                # has reloaded and can't be taken back, but with the reader that failed and the readers after it, which
                # weren't tried, it waits for the Rebuild. (None of them waited before: the wait above would have made the
                # whole change wait.)
                stored = layouts.get(failed["file"], STALE)
                reader_reason = f"{reads}, and {stored}"  # final (round 13): the reader's name is back (S11-5)
                waits, said = own + readers[readers.index(failed["file"]):], reader_reason
                self._waits_with.update({f: [failed["file"]] for f in waits if f != failed["file"]})
            rebuild_line = routes.wait_for_rebuild(ctx, _rebuild_answer(waits, stored, line=said))
        reset = None
        # A reader held for Claude's turn doesn't stop the reset. The reset gives the root a new identity; the held reader keeps
        # its old compiled code until Claude's turn reloads it, with the reset or without it. And no live value waits to be
        # cleared: where a kind has readers (a metric, an Undo) live values go out on the override route only, the reset
        # runs on the reset route only (`rules.live`).
        if ok and not failed and any(r["file"] in own for r in results) and answer["route"] == "reset":  # an own file reloaded
            reset = routes.reset(answer["reason"], ask=self.app.ask)
            row.update(reset=reset.get("ok"), resetAt=round(time.time() * 1000, 1))

        # The lines.
        if rules.voice == "outside":
            row["reloads"] = results
            if reset is not None and not reset.get("ok"):
                self._say(f"Reloaded {', '.join(own)}, but the screen didn't start again: {reset.get('error')}", False)
            row["result"] = "injected" if ok else "error"
            return
        result = {k: v for k, v in results[0].items() if k != "file"}
        row.update(result)
        bad = next((r for r in results if r["result"] != "injected"), results[0])  # an extra file can fail too
        applied, secs, also = "", result["ms"] / 1000, ""
        if rules.clock == "live value" and t_live is not None:
            t_ret = float(row["returnAt"]) / 1000 if row.get("returnAt") else float(row["receivedAt"]) / 1000
            applied = f"applied in {t_live - t_ret:.2f} s, "
        if rules.readers == "one at a time":
            n = len(readers)
            secs = row["batchMs"] / 1000
            also = f", with {n} file{'s' if n != 1 else ''} that read{'s' if n == 1 else ''} it" if n else ""
        if stale and rebuild_line:
            row.update(ok=True, result=HELD_ROW, line=f"{landed}. {rebuild_line}")
        elif not ok:
            row.update({k: v for k, v in bad.items() if k != "file"})  # the file that failed, an extra one too
            row.update(ok=False, line=f"{landed}, but it didn't reload: {_reason(bad)}")
        elif failed:
            row.update(ok=True, result=HELD_ROW, line=f"{landed}. " + (
                rebuild_line if failed["result"] == NEEDS_REBUILD_RESULT and rebuild_line
                else f"Needs a rebuild: {reader_reason}."))
        elif reset is not None:
            row.update(ok=True, line=f"{landed}, reloaded{also} in {secs:.1f} s, then started this screen again"
                       if reset.get("ok") else f"{landed}, reloaded{also}, but the screen didn't start again: "
                                               f"{reset.get('error')}")
        else:
            row.update(ok=True, line=f"{landed}, {applied}reloaded{also} in {secs:.1f} s")

    def _unlanded_layout(self, ctx, rel: str) -> str | None:
        """Why `rel` can't reload as it is on disk, None when it can. Asked right before each reload, which takes the file's
        text of that moment: a save the watcher hasn't landed yet would reach the app with no route, and one with a new
        stored property crashes it. Such a save lands as its own change too, reloaded here or not."""
        with self.e.tree_lock:
            known, now = self.e.known.get(rel), _disk(ctx.worktree / rel)
            if known is None or now is None or now == known:
                return None  # as it last landed, or nothing to compare: not a watched file, a new one, a deleted one
            self.e.look_again(rel)
        answer = self.data_guard(ctx, [rel]) or self.classify(ctx, [{"rel": rel, "old": known, "new": now}])
        if answer["route"] == "rebuild":
            return answer["reason"]
        self.carried[rel] = now
        return None

    def _carried(self, ctx, rel: str) -> bool:
        """Whether an earlier reload took this save along (`_unlanded_layout`): the copy has it, so its own landing has to
        force the reload, or it would say that nothing changed."""
        return rel in self.carried and self.carried.pop(rel) == _disk(ctx.worktree / rel)

    @staticmethod
    def _hold_readers_for_claude(ctx, q, readers: list[str]) -> tuple[list[str], list[str]]:
        """The readers Claude's open turn holds join its held files, as a panel write to a held file does (`join_held`):
        (those, the rest). The rest reload now; the held ones reload when Claude finishes (rule 10, Q6)."""
        held = []
        for r in readers:
            if not q.is_held(r):
                continue
            try:
                q.join_held(r, (ctx.worktree / r).read_text(encoding="utf-8"))
            except KeyError:
                continue  # Claude's turn released it since `is_held` said so: its batch is queued, and it reloads here
            except OSError:
                pass  # gone from disk: the turn's release finds that out
            held.append(r)
        return held, [r for r in readers if r not in held]

    def _where(self, ctx, change: Change, rules: Rules, row: dict) -> tuple[str, str | None]:
        """The place the "Landed in your files" line names, with what it covers when the row names an origin (slice 7
        step 8, rule 42), and the origin's name (None when the index can't say: a metric's reader line then names the
        declaration's own name, S11-6). Sets the Changes step's text, `reviewText`."""
        from . import inserts, origin_edits  # noqa: PLC0415
        line = change.line if rules.place == "declaration" else row["lineAt"]
        place = f"{change.rel}:{line}"
        origin = change.row.get("originName")
        name, n = self.e.origin_count(ctx, origin, change.rel, change.line if rules.place == "declaration" else None)
        if origin and isinstance(change.uses, int) and change.uses > 0:
            # The count the row showed ("used N times", SourceKit-LSP's references), so the Landed line says what the row
            # said (step 14, #18: the index counted another `Metrics.bar` in the same file).
            name, n = str(origin), change.uses
        where = origin_edits.where_text(place, name, n)
        label = str(change.row.get("label") or change.field)
        if rules.review == "op":
            row["reviewText"] = inserts.review_text(rules.verb, label, row["from"], row["to"], where)
        elif name:
            row["reviewText"] = origin_edits.review_text(label, change.expect, str(row["new"]), place, name, n)
        return where, name

    def _say(self, text: str, ok: bool) -> None:
        self.e.lines.append({"text": text, "ok": ok, "at": time.time()})

    # MARK: Undo's write

    def _swap(self, change: Change, rules: Rules) -> Written | dict:
        """Undo of the last step (spec 9.2), on the worker under `Edits.lock`: each file compared with what the step
        left (refused with its name if it changed since), written back with a compare and swap under the tree lock, and the
        step closed. A file the step created is removed. What was written, each file marked `undo` (rule 64), or Undo's
        refusal, word for word."""
        from .undo import CHANGED_SINCE, CLOSED, NOTHING, TURN_OPEN, sha, undone_line  # noqa: PLC0415
        undo, e = self.h.undo, self.e
        with undo.lock:
            st = change.step
            if not st or not st.get("step") or st.get("closed"):
                why = CLOSED.get((st or {}).get("closed")) if st else None
                return {"ok": False, "error": why or NOTHING}
            q = e.queue
            turn_open = e.turn_open() if hasattr(e, "turn_open") else False
            for rel in st["files"] if rules.turn == "refuse" else ():
                if turn_open or (q is not None and q.is_held(rel)):
                    return {"ok": False, "error": TURN_OPEN.format(file=rel)}
            wt = undo.wt()
            with e.tree_lock:
                now = {}
                for rel in st["files"]:
                    p = wt / rel
                    now[rel] = p.read_text(encoding="utf-8") if p.is_file() else None
                    if sha(now[rel]) != st["after"].get(rel):
                        return {"ok": False, "error": CHANGED_SINCE.format(file=rel)}
                back = {rel: (undo.blob_text(st["commit"], rel) if st["present"][rel] else None) for rel in st["files"]}
                batch = []
                for rel in st["files"]:
                    p = wt / rel
                    if sha(p.read_text(encoding="utf-8") if p.is_file() else None) != sha(now[rel]):  # compare and swap
                        return {"ok": False, "error": CHANGED_SINCE.format(file=rel)}
                    if back[rel] is None:
                        p.unlink(missing_ok=True)
                    else:
                        tmp = p.with_name(f".{p.name}.live-edit-undo")
                        tmp.write_text(back[rel], encoding="utf-8")
                        os.replace(tmp, p)
                    e.known[rel] = back[rel]
                    if back[rel] is None:
                        e.mtimes.pop(rel, None)
                    else:
                        e.mtimes[rel] = os.stat(p).st_mtime_ns
                    batch.append({"rel": rel, "old": now[rel], "new": back[rel], "undo": True})
                t_written = time.time()
            st["closed"] = "undone"
            undo.save(st)
        review = getattr(self.h, "review", None)
        if review is not None:
            review.undone(st["step"])  # the Changes record hears that it was an Undo
        self._say(undone_line(st["files"]), True)
        self.h.log("undo", step=st["step"], files=st["files"])
        return Written(batch, t_written)

    # MARK: one file into the copy, then the wait for its reload

    def _reload(self, ctx, rel: str, line: int, plan: dict, out: dict, t_written: float, force: bool = False) -> dict:
        """One file regenerated into the copy and reloaded: `injected`, `needs rebuild` (a stale module, dlopen),
        `error`, REBUILD_TOOK_OVER, or why not. (`line`, `plan` and `out` are the signature step 1's tests pinned, as
        `Edits.reload` had it; it reads none of them. Step 3 or later can drop them with those tests.)

        `force`: a file whose own text didn't change still reloads (a reader of a changed metric, H10): the copy file is
        saved again with a comment line at its end, as a nudge does."""
        why = datamode.not_applied(self.h.app_rec)
        if why:  # before the copy is written: InjectionNext reloads whatever is saved there
            return {"result": why, "ms": 0}
        app = self.inject.running()
        if not app:
            return {"result": "app not running", "ms": 0}
        log = Path(app["log"])
        n_before = _text(log).count("[live-edit] injected")
        off = _size(log)
        report = self.inject.regenerate(ctx, rel)
        self.reloaded[rel] = _disk(ctx.worktree / rel)
        t_gen = time.time()
        res = {"genMs": round(report.get("ms", 0), 1), "genAt": round(t_gen * 1000, 1)}
        if not report.get("wrote"):
            if not force:
                return {**res, "result": "no change in the copy", "ms": 0}
            with open(ctx.copy / rel, "a") as f:
                f.write(f"\n// live-edit reload {int(time.time() * 1000)}\n")
            res["forced"] = True
        pid0 = app["pid"]
        nudged = self.inject.nudge(ctx.copy / rel, log, off, give_way=self.e.rebuild_waiting)
        res["nudges"] = nudged["nudges"]
        while time.time() - t_written < FAILSAFE_S:
            now_app = self.inject.running()
            if not now_app or now_app["pid"] != pid0:
                return {**res, "result": "app crashed" if not now_app else "app relaunched",
                        "ms": round((time.time() - t_written) * 1000)}
            text = _text(log)
            if text.count("[live-edit] injected") > n_before:
                t = time.time()
                self.longest_wait_s = max(self.longest_wait_s, t - t_written)
                watch = (self.h.app_rec or {}).get("watch")
                if watch is not None and hasattr(watch, "burst"):
                    watch.burst(10.0)  # decision E1: look every 250 ms for 10 s after each reload
                return {**res, "result": "injected", "ms": round((t - t_written) * 1000), "injectedAt": round(t * 1000, 1)}
            if self.e.rebuild_waiting():  # after the look for "injected": a reload that landed says so
                return {**res, "result": REBUILD_TOOK_OVER, "ms": round((time.time() - t_written) * 1000)}
            since = injection.own_log(log, off, ctx.copy)  # a file saved outside the copy fails there, not here
            if any(s in since for s in ("Injection failed", "Could not locate", "Injection could not load", "dlopen failed")):
                time.sleep(0.1)
                since = injection.own_log(log, off, ctx.copy)
                errors = [l.strip()[:300] for l in since.split("\n")
                          if (": error:" in l and l.startswith("/")) or "Could not locate" in l or "dlopen failed" in l]
                r = {**res, "result": NEEDS_REBUILD_RESULT if "dlopen failed" in since else "error",
                     "ms": round((time.time() - t_written) * 1000), "errors": errors[:6]}
                r.update(self._clean_check(ctx, rel))
                return r
            time.sleep(0.02)
        return {**res, "result": "no reload result after 10 minutes", "ms": round(FAILSAFE_S * 1000)}

    def _clean_check(self, ctx, rel: str) -> dict:
        """The compiler's answer about the real file: its logged command, typecheck only, the real file as the primary,
        every other file from the copy (a tagged file's own error can sit at the wrong line)."""
        t = time.time()
        copy_path, real_path = str(ctx.copy / rel), str(ctx.worktree / rel)
        line = ctx.commands.command_for(copy_path)
        if not line:
            return {"cleanErrors": ["no compile command for this file: it needs a rebuild"], "cleanMs": 0}
        argv = shlex.split(line)
        args, i, tail = [], 0, argv[1:]
        while i < len(tail):
            a = tail[i]
            i += 1
            if a == "-c":
                args.append("-typecheck")
            elif a in DROP:
                i += 1
            elif a == "-index-system-modules":
                continue
            elif a == "-primary-file":
                args += ["-primary-file", real_path if tail[i] == copy_path else tail[i]]
                i += 1
            else:
                args.append(real_path if a == copy_path else a)
        r = subprocess.run([argv[0], *args], capture_output=True, text=True)
        prefix = str(ctx.worktree) + "/"
        lines = [l.replace(prefix, "") for l in (r.stdout + r.stderr).split("\n") if ": error:" in l and l.startswith("/")]
        return {"cleanErrors": lines[:6], "cleanMs": round((time.time() - t) * 1000), "cleanRc": r.returncode}


def _rebuild_answer(files, reason: str, reasons: dict | None = None, line: str | None = None) -> dict:
    """A route answer that sends `files` to a Rebuild: each with `reasons[rel]` when it has its own, else `reason`. `line`:
    the words the Rebuild line shows in place of `reason`, when it says more (which file, which reader); what the rows and
    the Rebuild's list keep is `reason`."""
    reasons = reasons or {}
    return {"route": "rebuild", "reason": reason, **({"line": line} if line else {}), "files": [
        {"rel": r, "route": "rebuild", "findings": [{"route": "rebuild", "reason": reasons.get(r, reason)}]}
        for r in files]}


def _and(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _held_for_claude(files: list[str]) -> str:
    """The line's ending for readers waiting for Claude's turn."""
    if len(files) == 1:
        return f"`{files[0]}` is in Claude's turn. It reloads when Claude finishes."  # final (round 13)
    return f"{_and([f'`{f}`' for f in files])} are in Claude's turn. They reload when Claude finishes."  # final (round 13)


def _waiting_line(waiting: list[str], own: list[str], needs_rebuild: dict) -> str | None:
    """What the Rebuild line says when a change waits for a Rebuild with the files that already wait: None when they are the
    change's own (that file's reason is enough), else the file or files, each with its reason (a metric's reader). A reason
    that already names its file ("`R` reads `gap` and didn't reload") isn't repeated after it."""
    if all(w in own for w in waiting):
        return None
    named = _and([f"`{w}`" if f"`{w}`" in needs_rebuild[w] else f"`{w}` ({needs_rebuild[w]})" for w in waiting])
    return f"{named} {'is' if len(waiting) == 1 else 'are'} waiting for one"  # final (round 13)


def _reason(result: dict) -> str:
    """Why a reload didn't land, in the compiler's words when it gave any."""
    return (result.get("cleanErrors") or result.get("errors") or [result["result"]])[0]


def _text(path: Path) -> str:
    try:
        with open(path, errors="ignore") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _disk(path: Path) -> str | None:
    """A source file's text, None when there is none to read (as `Edits.known` keeps it)."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        return None


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def production(helper, edits) -> Landing:
    """The module as the helper uses it, on the real generator, InjectionNext and app."""
    return Landing(helper, edits, data_guard=DataScan(edits), classify=RouteClassifier(edits),
                   inject=InjectionNext(helper, edits), app=App(helper))
