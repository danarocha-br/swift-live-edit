"""The one apply queue (spec 4.10, 9.3 items 1 and 6; plan 2 step 3).

Everything that reaches the copy goes through here, one item at a time: files the real-tree watcher saw change, and panel
edits. (Named `applyqueue`, not `queue`, so it can never shadow the standard library's `queue`.)

- **Coalescing.** A file already waiting keeps its place and its "old" side; the newest content wins.
- **Settling [mine].** The first change waits until the tree has been quiet for SETTLE_S (at most SETTLE_CAP_S), so the files of
  one save-all or one turn are applied as one batch, in module order, rather than in the order the watcher happened to see them.
- **Order.** Items carry an epoch. A panel edit goes behind everything already waiting (it opens a new epoch); within an epoch,
  files go lower modules first (a module before the modules that import it, the app target last), then by arrival.
- **What a new build has.** A Rebuild takes what waits. What a turn holds or released stays, for its Changes step: `old` is
  still the text from before the turn, and `built` is the text the new build has, where the route starts (`new_build`).
- **One at a time.** The worker holds `Edits.lock` while it applies an item, as Rebuild does, so nothing else writes the copy.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

SETTLE_S = 0.25  # [mine]
SETTLE_CAP_S = 1.5  # [mine]
IMPORT = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*import\s+(?:(?:struct|class|enum|protocol|func|var|let|typealias)\s+)?(\w+)", re.M)


class ModuleOrder:
    """Rank of each local module: 0 for a module that imports no other local module, else one more than the highest-ranked
    local module it imports. Files outside a package's `Sources/<Module>/` (the app target) rank after every module. Read from
    the `import` lines of the modules' own files, so no app's layout is written into the plugin."""

    def __init__(self):
        self.root: Path | None = None
        self.read_at = 0.0
        self.ranks: dict[str, int] = {}
        self.module_of_prefix: dict[str, str] = {}
        self.lock = threading.Lock()

    def refresh(self, ctx, force: bool = False) -> None:
        with self.lock:
            if not force and self.root == ctx.worktree and time.time() - self.read_at < 300:
                return
            modules: dict[str, set[str]] = {}
            prefixes: dict[str, str] = {}
            for pkg in ctx.facts.packages:
                src = ctx.worktree / pkg / "Sources"
                if not src.is_dir():
                    continue
                for mod in src.iterdir():
                    if not mod.is_dir():
                        continue
                    imports: set[str] = set()
                    for f in mod.rglob("*.swift"):
                        try:
                            imports.update(IMPORT.findall(f.read_text(errors="ignore")))
                        except OSError:
                            continue
                    modules[mod.name] = imports
                    prefixes[str(mod.relative_to(ctx.worktree)) + "/"] = mod.name
            ranks: dict[str, int] = {}

            def rank(m: str, seen: frozenset = frozenset()) -> int:
                if m in ranks:
                    return ranks[m]
                if m in seen:  # an import cycle can't compile; don't loop on it
                    return 0
                deps = [d for d in modules.get(m, ()) if d in modules and d != m]
                r = 1 + max((rank(d, seen | {m}) for d in deps), default=-1)
                ranks[m] = r
                return r

            for m in modules:
                rank(m)
            self.ranks, self.module_of_prefix = ranks, prefixes
            self.root, self.read_at = ctx.worktree, time.time()

    def rank(self, rel: str) -> int:
        for prefix, mod in self.module_of_prefix.items():
            if rel.startswith(prefix):
                return self.ranks.get(mod, 0)
        return max(self.ranks.values(), default=0) + 1  # the app target, and anything else, last


class ApplyQueue:
    def __init__(self, edits):
        self.e = edits
        self.cv = threading.Condition()
        self.files: dict[str, dict] = {}  # rel -> {rel, old, new, epoch, seq, at, built?, releasedBy?}
        self.panels: list[dict] = []
        self.epoch = 0
        self.seq = 0
        self.last_add = 0.0
        self.first_add = 0.0
        self.order = ModuleOrder()
        self.busy: dict | None = None  # what the worker is applying now
        self.taken: list[dict] = []  # the worker's batch while it waits for `Edits.lock`: a new build can still come first
        # rel -> {rel, old, new, at, built?, ...}: changes kept out of the copy while a turn is open
        self.held: dict[str, dict] = {}
        self.after: dict[str, dict] = {}  # the separate list: changes seen while a turn's batch is closing (spec 6.9)
        self.hold_mode = lambda: None  # set by turns: "held" while the turn is open, "after" while closing (rule 10)
        self.tracked: dict[int, dict] = {}  # epoch -> a frozen batch someone waits on (the Stop hook)
        self.on_batch_done = None  # callable(record), set by turns
        self.before_batch = None  # callable(files), set by images: the before-image (plan 2 step 9)
        self.after_batch = None  # callable(files, row), set by images: the after-image
        self.after_files = None  # callable(entries, row), set by review: a turn's batch becomes a Claude step (plan 6 step 2)
        self.turn_of = lambda: None  # set by review: the turn number a release from the held list belongs to
        self.drops = 0  # how many new builds took what was waiting (`drop_files`)
        self.apply_delay_s = 0.0  # dev only (LIVE_EDIT_DEV=1): the next tracked batch waits this long first
        self.longest_wait_s = 0.0
        threading.Thread(target=self._worker, name="apply-queue", daemon=True).start()

    # MARK: in

    def add_files(self, batch: list[dict]) -> None:
        """Changes the watcher saw: [{rel, old, new}]. A file already waiting keeps its place and its old side."""
        now = time.time()
        with self.cv:
            mode = self.hold_mode()
            if mode:
                target = self.held if mode == "held" else self.after
                for b in batch:
                    kept = target.get(b["rel"])
                    if kept:
                        kept.update(new=b["new"], lastAt=now, coalesced=kept.get("coalesced", 0) + 1)
                    else:
                        target[b["rel"]] = {**b, "at": now, "lastAt": now}
                self.cv.notify_all()
                return
            for b in batch:
                waiting = self.files.get(b["rel"])
                if waiting:
                    waiting["new"] = b["new"]
                    waiting["coalesced"] = waiting.get("coalesced", 0) + 1
                    waiting["lastAt"] = now
                else:
                    self.seq += 1
                    self.files[b["rel"]] = {**b, "epoch": self.epoch, "seq": self.seq, "at": now, "lastAt": now}
            if not self.first_add:
                self.first_add = now
            self.last_add = now
            self.cv.notify_all()

    def run_panel(self, fn, timeout: float = 1800.0, rel: str | None = None):
        """A panel edit: queued behind everything already waiting; returns fn()'s result once the worker has run it. `rel`
        names its file, for `stop`'s question (plan 4 step 1)."""
        item = {"fn": fn, "done": threading.Event(), "result": None, "error": None, "at": time.time(), "rel": rel}
        with self.cv:
            self.epoch += 1
            self.seq += 1
            item.update(epoch=self.epoch, seq=self.seq, waitingAhead=len(self.files) + len(self.panels))
            self.epoch += 1  # files that arrive later go behind it
            self.panels.append(item)
            self.cv.notify_all()
        if not item["done"].wait(timeout):
            raise TimeoutError("the edit waited too long in the queue")
        if item["error"] is not None:
            raise item["error"]
        return item["result"]

    def is_held(self, rel: str) -> bool:
        with self.cv:
            return rel in self.held or rel in self.after

    def join_held(self, rel: str, new: str | None) -> None:
        """A panel write to a held file: written to the real file at once, and it reloads with the rest at the release."""
        with self.cv:
            entry = self.held.get(rel) or self.after[rel]
            entry["new"] = new
            entry["panel"] = True

    def _release(self, source: dict, why: str, track: bool, turn: int | None = None):
        """Under self.cv: `source` goes to the queue as one batch behind what is already waiting, without settling. A file
        also still waiting from before joins this batch, keeping its older side; the newest content wins."""
        if not source:
            return None
        self.epoch += 1
        now = time.time()
        rels = []
        for rel, h in source.items():
            waiting = self.files.pop(rel, None)
            self.seq += 1
            first = waiting or h
            sides = {k: first[k] for k in ("old", "built") if k in first}
            self.files[rel] = {**{k: v for k, v in h.items() if k != "built"}, **sides, "epoch": self.epoch,
                               "seq": self.seq, "releasedBy": why, "turn": turn}
            rels.append(rel)
        record = {"epoch": self.epoch, "files": sorted(rels), "why": why, "at": now, "event": threading.Event(),
                  "lock": threading.Lock(), "row": None, "error": None}
        if track:
            self.tracked[self.epoch] = record
        self.epoch += 1
        source.clear()
        self.first_add = now
        self.last_add = 0.0  # no settling: the batch is complete
        self.cv.notify_all()
        return record

    def release(self, why: str) -> list[str]:
        with self.cv:
            record = self._release(self.held, why, track=False, turn=self.turn_of())
        return record["files"] if record else []

    def freeze(self, why: str = "Stop") -> dict | None:
        """The turn's held files become the frozen batch, tracked: the record's event is set once it has been applied."""
        with self.cv:
            return self._release(self.held, why, track=True, turn=self.turn_of())

    def release_after(self, why: str) -> list[str]:
        """The separate list (changes seen while closing): its own batch, behind the frozen one."""
        with self.cv:
            record = self._release(self.after, why, track=False)
        return record["files"] if record else []

    def reopen(self) -> list[str]:
        """The turn opened again while closing: the separate list is held again (newest content wins)."""
        with self.cv:
            for rel, a in self.after.items():
                if rel in self.held:
                    self.held[rel].update(new=a["new"], lastAt=a.get("lastAt"))
                else:
                    self.held[rel] = a
            moved = sorted(self.after)
            self.after.clear()
            return moved

    def drop_files(self) -> int:
        """After a new build: what was waiting is moot, a batch the worker had already taken and that waited for
        `Edits.lock` too. A change is either in the build, or was saved after its copy was made and is seen again at the
        watcher's next look (`Edits.tree_as_built`, which runs after this, so what that look adds isn't dropped). A batch a
        turn released stays: a Stop may wait for it, and it is a Changes step (`new_build` says what of it is built)."""
        with self.cv:
            kept = {rel: f for rel, f in self.files.items() if "releasedBy" in f}
            n = len(self.files) - len(kept)
            self.drops += 1
            self.files = kept
            if not kept:
                self.first_add = 0.0
            return n

    def new_build(self, known: dict, on_disk) -> list[str]:
        """The app now runs a build of `known` (rel -> text), and the watcher compares with it from here on. For every change
        a turn holds or released, that is where the route starts (`built`). Its `new` stays only if it was seen after the
        copy was made: not the built text, and still what `on_disk(rel)` reads. Those files are returned. Any other `new` is
        the built text: a save the watcher had not seen is in the build, and a later one is found at its next look."""
        later = []
        with self.cv:
            released = [f for f in [*self.files.values(), *self.taken] if "releasedBy" in f]
            for f in [*self.held.values(), *self.after.values(), *released]:
                f["built"] = known.get(f["rel"])
                if f["new"] != f["built"] and on_disk(f["rel"]) == f["new"]:
                    later.append(f["rel"])
                else:
                    f["new"] = f["built"]
        return later

    def status(self) -> dict:
        with self.cv:
            return {"waiting": sorted(self.files), "panelsWaiting": len(self.panels), "held": sorted(self.held),
                    "after": sorted(self.after), "frozen": [r["files"] for r in self.tracked.values()],
                    "applying": None if not self.busy else {k: v for k, v in self.busy.items() if k != "fn"},
                    "longestWaitS": round(self.longest_wait_s, 2)}

    # MARK: the worker

    def _next(self):
        """Under self.cv: the next item, or None while the tree is still settling."""
        if not self.files and not self.panels:
            return None
        if self.files:
            now = time.time()
            settling = now - self.last_add < SETTLE_S and now - self.first_add < SETTLE_CAP_S
            if settling and (not self.panels or min(p["epoch"] for p in self.panels) > min(f["epoch"] for f in self.files.values())):
                return None
        try:
            ctx = self.e.ctx()
            self.order.refresh(ctx)
        except Exception:  # noqa: BLE001
            pass
        first_panel = min(self.panels, key=lambda p: (p["epoch"], p["seq"])) if self.panels else None
        first_file_epoch = min((f["epoch"] for f in self.files.values()), default=None)
        if first_panel and (first_file_epoch is None or first_panel["epoch"] < first_file_epoch):
            self.panels.remove(first_panel)
            return ("panel", first_panel)
        batch = [f for f in self.files.values() if f["epoch"] == first_file_epoch]
        for f in batch:
            del self.files[f["rel"]]
        if not self.files:
            self.first_add = 0.0
        batch.sort(key=lambda f: (self.order.rank(f["rel"]), f["seq"]))
        return ("files", batch)

    def around(self, fn, *args) -> None:
        """A batch hook (`before_batch`, `after_batch`, `after_files`): it never stops a batch. Also run by an Undo, which
        lands as a panel edit does (slice 11 step 3) but is seen as a batch."""
        if fn is None:
            return
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001
            self.e.h.log("images_error", error=f"{type(e).__name__}: {e}")

    def _worker(self) -> None:
        while True:
            with self.cv:
                item = self._next()
                while item is None:
                    self.cv.wait(0.05)
                    item = self._next()
                kind, payload = item
                self.taken = payload if kind == "files" else []
                drops = self.drops
                self.busy = {"kind": kind, "files": [f["rel"] for f in payload] if kind == "files" else None,
                             "rel": payload.get("rel") if kind == "panel" else None, "since": time.time()}
            try:
                if kind == "panel":
                    self.longest_wait_s = max(self.longest_wait_s, time.time() - payload["at"])
                    try:
                        with self.e.lock:
                            payload["result"] = payload["fn"]()
                    except Exception as e:  # noqa: BLE001
                        payload["error"] = e
                    finally:
                        payload["done"].set()
                else:
                    self.longest_wait_s = max(self.longest_wait_s, time.time() - min(f["at"] for f in payload))
                    with self.cv:
                        record = self.tracked.get(payload[0]["epoch"])
                    try:
                        if record is not None and self.apply_delay_s:
                            delay, self.apply_delay_s = self.apply_delay_s, 0.0
                            record["applyDelayS"] = delay
                            time.sleep(delay)
                        files = [f["rel"] for f in payload]
                        self.around(self.before_batch, files)
                        with self.e.lock:
                            with self.cv:
                                self.taken = []  # no new build can come before it now
                            if self.drops != drops and not any("releasedBy" in f for f in payload):
                                continue  # a new build came first (`drop_files`); a turn's files still get their Changes step
                            row = self.e.apply_files(payload)
                        if record is not None:
                            record["row"] = row
                        self.around(self.after_batch, files, row)
                        self.around(self.after_files, payload, row)
                    except Exception as e:  # noqa: BLE001
                        if record is not None:
                            record["error"] = f"{type(e).__name__}: {e}"
                        raise
                    finally:
                        if record is not None:
                            with self.cv:
                                self.tracked.pop(record["epoch"], None)
                            record["doneAt"] = time.time()
                            if self.on_batch_done:  # first: it decides the answer (a block) before the Stop wakes
                                try:
                                    self.on_batch_done(record)
                                except Exception as e:  # noqa: BLE001
                                    self.e.h.log("batch_done_error", error=f"{type(e).__name__}: {e}")
                            record["event"].set()
            except Exception as e:  # noqa: BLE001
                self.e.h.log("apply_queue_error", error=f"{type(e).__name__}: {e}")
            finally:
                with self.cv:
                    self.busy, self.taken = None, []
