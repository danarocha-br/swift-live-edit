"""The routes after the edit is written (plan step 14; spec 4.4, 4.5, 4.9, 3.9): which way a change reaches the running app,
edits waiting for a Rebuild, the reset notice, and the branch watch that turns editing off after a `git checkout`.

The classifier is `live-edit-gen route`, long-lived, warmed when the helper starts or after a setup (its cold pass reads every
Swift file once, about 2 s on a large app). Every page edit and every change seen in the real tree asks it first.
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

NEEDS_REBUILD = "Needs a rebuild: {reason}. It takes about a minute and the app reopens on {screen}."
REBUILDING = "The app is closed while it rebuilds. This page reconnects by itself."
RESET = "Started this screen again, because {reason}."
BRANCH_CHANGED = "The branch changed ({what}). Editing is off until you rebuild: the app still runs the old branch's code."
REBUILT = "Rebuilt and reopened in {s:.0f} s."
REBUILD_FAILED = "The rebuild failed: {reason}"


# Refusals whose sentence is the whole reason, without the step's name before it: S10-82, when setup's step 2 stopped
# because the app didn't close (the page never forces: only a yes in chat does), and S10-90, a real-data run that couldn't
# be recorded.
OWN_SENTENCE = ("app-didnt-close", "real-data-not-recorded")


def own_sentence(out: dict) -> str | None:
    refusal = out.get("refusal") or {}
    return refusal.get("sentence") if refusal.get("id") in OWN_SENTENCE else None


class Router:
    """`live-edit-gen route`, one request line in, one answer line out. Restarted once on a failure; if it still can't
    answer, the change routes as a reload, which is what a slice without a classifier did."""

    def __init__(self, edits):
        self.e = edits
        self.proc: subprocess.Popen | None = None
        self.key = None
        self.lock = threading.Lock()
        self.warm_ms = None

    def _start(self, ctx) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        argv = [str(self.e.gen()), "route", str(ctx.worktree), str(ctx.copy), str(ctx.gen_state)]
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, bufsize=1)
        ready = json.loads(self.proc.stdout.readline() or "{}")
        if not ready.get("ready"):
            raise RuntimeError(ready.get("error") or "the classifier didn't start")
        self.warm_ms = ready.get("warmMs")
        self.key = (str(ctx.worktree), _mtime_ns(ctx.gen_state / "gen-state.json"))

    def warm(self, ctx) -> None:
        with self.lock:
            if self.key != (str(ctx.worktree), _mtime_ns(ctx.gen_state / "gen-state.json")) or not self.proc \
                    or self.proc.poll() is not None:
                self._start(ctx)

    def classify(self, ctx, files: list[dict]) -> dict:
        """files: [{"rel", "old": text | None, "new": text | None}]."""
        line = json.dumps({"files": files}) + "\n"
        for attempt in (1, 2):
            try:
                with self.lock:
                    if self.key != (str(ctx.worktree), _mtime_ns(ctx.gen_state / "gen-state.json")) or not self.proc \
                            or self.proc.poll() is not None:
                        self._start(ctx)
                    self.proc.stdin.write(line)
                    self.proc.stdin.flush()
                    answer = json.loads(self.proc.stdout.readline())
                if "route" in answer:
                    return answer
                raise RuntimeError(answer.get("error") or "no route")
            except Exception as e:  # noqa: BLE001
                self.e.h.log("router_error", attempt=attempt, error=f"{type(e).__name__}: {e}")
                self.key = None
        return {"route": "reload", "reason": "the route classifier isn't answering", "files": [], "ms": 0}

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


class Notices:
    """What the page shows above the edit lines. A notice stays until dismissed (spec 4.5, the user missed a 90 s one); the
    needs-rebuild notice stays while anything waits for a Rebuild, and a failed Rebuild's goes once a later one works."""

    def __init__(self):
        self.items: list[dict] = []
        self.next = 0
        self.lock = threading.Lock()

    def add(self, kind: str, text: str, **extra) -> dict:
        with self.lock:
            self.next += 1
            n = {"id": self.next, "kind": kind, "text": text, "at": time.time(), **extra}
            self.items.append(n)
            self.items = self.items[-30:]
            return n

    def replace(self, kind: str, text: str, **extra) -> dict:
        """One notice of this kind: the newest text replaces the old one."""
        with self.lock:
            self.items = [n for n in self.items if n["kind"] != kind]
        return self.add(kind, text, **extra)

    def drop(self, *kinds: str) -> None:
        with self.lock:
            self.items = [n for n in self.items if n["kind"] not in kinds]

    def dismiss(self, nid: int) -> bool:
        with self.lock:
            before = len(self.items)
            self.items = [n for n in self.items if n["id"] != nid or n["kind"] in ("rebuild", "branch")]
            return len(self.items) != before

    def visible(self) -> list[dict]:
        with self.lock:
            return list(self.items)


class BranchWatch:
    """Git's own record of a branch switch: the worktree's HEAD reflog. While git holds `index.lock` the real-tree watcher
    waits (a checkout writes files first and the reflog last). A new reflog entry that isn't a commit, or a new branch name,
    turns editing off until a Rebuild. Read-only: it never runs a git command that writes."""

    def __init__(self, routes):
        self.r = routes
        self.readonly: dict | None = None  # {"what", "since", "actions"}
        self.git_busy = False
        self.events: list[dict] = []
        self.root: Path | None = None
        self.gitdir: Path | None = None
        self.log_seen: tuple | None = None  # which file the reflog was, its time and its size, when it was last read
        self.log_lines: list[str] = []
        self.seen = 0
        self.branch = ""

    def _git(self, *args: str) -> str:
        return subprocess.run(["/usr/bin/git", "-C", str(self.root), *args], capture_output=True, text=True).stdout.strip()

    def _reflog(self) -> list[str]:
        """The reflog's lines, read again only when its file changed: the loop asks ten times a second."""
        try:
            log = self.gitdir / "logs" / "HEAD"
            st = os.stat(log)  # before the read: an entry added in between is seen at the next look
            now = (log, st.st_ino, st.st_mtime_ns, st.st_size)
            if now != self.log_seen:
                self.log_lines = log.read_text(errors="ignore").splitlines()
                self.log_seen = now
            return self.log_lines
        except (FileNotFoundError, TypeError):
            return []

    def _attach(self, root: Path) -> None:
        self.root = root
        self.gitdir = Path(self._git("rev-parse", "--absolute-git-dir"))
        self.seen = len(self._reflog())
        self.branch = self._git("symbolic-ref", "-q", "--short", "HEAD")

    def reset_baseline(self, built: str | None = None) -> None:
        """After a Rebuild that launched its new build: the branch it built is the one to compare against. When the
        branch moved again while it built, editing stays off, from the built branch to the one checked out now."""
        if self.root is not None:
            self._attach(self.root)
        self.readonly = None
        if built is not None and self.root is not None and built != self.branch:
            self.go_readonly(f"{built or '(detached)'} → {self.branch or '(detached)'}", [])

    def loop(self) -> None:
        while True:
            time.sleep(0.1)
            try:
                root = self.r.e.h.worktree
                if root is None:
                    continue
                if root != self.root:
                    self._attach(root)
                lock = (self.gitdir / "index.lock").exists()
                if lock and not self.git_busy:
                    self.git_busy = True
                    self.events.append({"at": time.time(), "event": "git busy"})
                lines = self._reflog()
                if not lock and self.git_busy:
                    time.sleep(0.3)  # a checkout drops index.lock just before it writes HEAD and the reflog
                    lines = self._reflog()
                new = lines[self.seen:]
                if new:
                    self.seen = len(lines)
                    actions = [ln.split("\t", 1)[1] if "\t" in ln else "" for ln in new]
                    now = self._git("symbolic-ref", "-q", "--short", "HEAD")
                    moved = [a for a in actions if not a.startswith("commit")]
                    self.events.append({"at": time.time(), "event": "reflog", "actions": actions, "branch": now})
                    if moved or now != self.branch:
                        what = (f"{self.branch or '(detached)'} → {now or '(detached)'}" if now != self.branch
                                else moved[-1].split(":")[0])
                        self.go_readonly(what, actions)
                    self.branch = now
                if not lock and self.git_busy:
                    self.git_busy = False
                    self.events.append({"at": time.time(), "event": "git done"})
            except Exception as e:  # noqa: BLE001
                self.r.e.h.log("branch_watch_error", error=f"{type(e).__name__}: {e}")
                time.sleep(2)

    def go_readonly(self, what: str, actions: list[str]) -> None:
        self.readonly = {"what": what, "since": time.time(), "actions": actions}
        text = BRANCH_CHANGED.format(what=what)
        self.r.notices.replace("branch", text, rebuild=True)
        self.r.e.h.log("readonly", what=what, actions=actions)
        undo = getattr(self.r.e.h, "undo", None)
        if undo is not None:
            undo.close("branch")  # plan 6 step 5: a branch switch closes the undo history there
        self.check_location()

    def check_location(self) -> None:
        """Slice 3 step 7: the new branch's `data` section, read as config only. A changed `base`, `folder` or `file` adds
        the notice that says so; nothing from the new source is read before the Rebuild, and the old copy is kept."""
        from . import config, datamode  # noqa: PLC0415
        from .reasons import location_changed  # noqa: PLC0415
        plan = (self.r.e.h.app_rec or {}).get("data") or {}
        if plan.get("mode") not in ("copy", "no-file") or self.root is None:
            return
        try:
            data = config.read(self.root).data
        except Exception as e:  # noqa: BLE001  a bad config is refused by name at the Rebuild itself
            self.r.e.h.log("location_check_skipped", error=f"{type(e).__name__}: {e}")
            return
        if data.none or datamode.key_for(data) == plan.get("key"):
            self.r.notices.drop("location-changed")
            return
        a = plan.get("source") or f"{self.r.e.h.app_rec.get('dataFolder', '?')}/{plan.get('file')}"
        b = data.declared
        self.r.notices.replace("location-changed", location_changed(a, b), rebuild=True)
        self.r.e.h.log("location_changed", a=a, b=b)

    def refusal(self) -> str | None:
        return BRANCH_CHANGED.format(what=self.readonly["what"]) if self.readonly else None


class Routes:
    def __init__(self, edits):
        self.e = edits
        self.router = Router(edits)
        self.notices = Notices()
        self.branch = BranchWatch(self)
        self.needs_rebuild: dict[str, str] = {}  # rel -> reason, waiting for a Rebuild ("held" is Claude's turn, in the queue)
        self.rebuilding: dict | None = None
        self.last_rebuild: dict | None = None

    def start(self) -> None:
        threading.Thread(target=self.branch.loop, name="branch-watch", daemon=True).start()

        def warm():
            for _ in range(600):
                try:
                    if self.e.h.worktree is not None and not self.e.h.setup["running"]:
                        ctx = self.e.ctx()
                        if (ctx.gen_state / "gen-state.json").exists():
                            self.router.warm(ctx)
                            return
                except Exception as e:  # noqa: BLE001
                    self.e.h.log("router_warm_error", error=f"{type(e).__name__}: {e}")
                time.sleep(1)
        threading.Thread(target=warm, name="router-warm", daemon=True).start()

    def screen(self, ctx) -> str:
        """The screen the app reopens on: the `attach-window` entry point's `openWith` argument (the tab it opens on)."""
        for e in ctx.config.entry_points:
            if e.get("template") == "attach-window" and (e.get("args") or {}).get("openWith"):
                return str(e["args"]["openWith"]).replace("-", " ").title()
        return "its first screen"

    def wait_for_rebuild(self, ctx, answer: dict) -> str:
        for f in answer.get("files", []):
            if f.get("route") == "rebuild":
                reason = next((x["reason"] for x in f.get("findings", []) if x["route"] == "rebuild"), answer["reason"])
                self.needs_rebuild[f["rel"]] = reason
        text = NEEDS_REBUILD.format(reason=answer.get("line") or answer["reason"], screen=self.screen(ctx))
        self.notices.replace("rebuild", text, rebuild=True, files=sorted(self.needs_rebuild))
        return text

    def reset(self, reason: str, ask=None) -> dict:
        """The screen started again, and its notice; `ask` is how the app is asked (Landing's `app`)."""
        reply = (ask or self.e.h.ask_app)("reset", timeout=3.0)
        if reply.get("ok"):
            text = RESET.format(reason=reason)
            with self.notices.lock:  # the same reason again moves its notice to now instead of adding a copy
                self.notices.items = [n for n in self.notices.items if not (n["kind"] == "reset" and n["text"] == text)]
            self.notices.add("reset", text)
        return reply

    # MARK: Rebuild (the button)

    def turn_busy(self) -> bool:
        """F8 (slice 3): a turn of the pinned session is open or closing."""
        turns = getattr(self.e.h, "turns", None)
        return bool(turns is not None and turns.machine.state in ("open", "closing"))

    def refresh(self, _data: dict | None = None) -> dict:
        """`Refresh copy` (slice 3 step 6): a Rebuild that always makes a new copy. Copy mode only."""
        rec = self.e.h.app_rec or {}
        if (rec.get("data") or {}).get("mode") != "copy":
            return {"ok": False, "error": "Refresh copy works only on a copy"}
        return self.rebuild(_data, refresh=True)

    def rebuild(self, _data: dict | None = None, refresh: bool = False, real: bool | None = None) -> dict:
        if real is None:  # the Rebuild button keeps the mode; a real-data run is compared at the copy step (step 9)
            app = self.e.h.app_rec or {}
            # An app whose run is over but that didn't close (`ending`) doesn't get real data again.
            real = (app.get("data") or {}).get("mode") == "real" and not app.get("ending")
        if self.turn_busy():
            from .reasons import TURN_BUSY  # noqa: PLC0415
            return {"ok": False, "id": "turn-busy", "sentence": TURN_BUSY, "error": TURN_BUSY}
        if self.rebuilding:
            return {"ok": False, "error": "a rebuild is already running"}
        if self.e.h.worktree is None:
            return {"ok": False, "error": "no app set up yet"}
        # `held` stays the key (rule 64): the status answer carries `rebuilding` as it was before the rename. It lists the
        # files waiting for a Rebuild.
        self.rebuilding = {"since": time.time(), "held": sorted(self.needs_rebuild), "readonly": self.branch.readonly,
                           "refresh": refresh, "real": real}
        self.notices.replace("rebuilding", REBUILDING)

        def run():
            t0 = time.time()
            # The Rebuild's row keeps `held` as its key (rule 64): rows written before the rename have it, and readers expect it.
            row = {"kind": "real" if real else "refresh" if refresh else "rebuild", "held": sorted(self.needs_rebuild),
                   "readonlyBefore": self.branch.readonly}
            try:
                with self.e.holding_copy():  # nothing else reaches the copy while it is made again; a reload's wait ends
                    out = self.e.h.run_setup(self.e.h.worktree, rebuild=True, refresh=refresh, real=real)
                    row.update(ok=bool(out.get("ok")), totalS=round(time.time() - t0, 1), error=out.get("error"),
                               steps=[(s.get("step"), s.get("s")) for s in out.get("steps", [])])
                    if out.get("ok"):
                        rd = getattr(self.e.h, "real_data", None)
                        if rd is not None:
                            rd.after_rebuild()
                        self.notices.add("rebuilt", REBUILT.format(s=time.time() - t0))
                    elif real:
                        # The real-data launch failed: no record may outlive it (the next Run is on the copy), unless
                        # an app is still up on real data, the old run's or the new launch's: its run has not ended.
                        from . import datamode  # noqa: PLC0415
                        from .paths import clone_id  # noqa: PLC0415
                        if not datamode.on_real_data(self.e.h.paths, self.e.h.worktree, self.e.h.app_rec):
                            with contextlib.suppress(OSError):  # a full disk: the record stays, the reason still shows
                                datamode.clear_record(self.e.h.paths, clone_id(self.e.h.worktree),
                                                      "real-data launch failed")
                        elif (rd := getattr(self.e.h, "real_data", None)) is not None:
                            rd.after_rebuild()  # no "back on the copy" line beside an app on real data
                        self.notices.drop("rebuilding")
                        self.notices.replace("rebuild-failed", REBUILD_FAILED.format(
                            reason=own_sentence(out) or out.get("error") or "see the log"))
                    elif (out.get("refusal") or {}).get("id") == "copy-kept-old":
                        row["refusal"] = out["refusal"]
                        self.notices.drop("rebuilding")
                        self.notices.add("copy-kept-old", out["refusal"]["sentence"])
                    else:
                        from .setup import launched as setup_launched  # noqa: PLC0415
                        if out.get("built") and setup_launched(out):
                            # The app runs the new build though a later step failed, so run_setup reset the baseline (9a
                            # finding 4: a failed prime left editing off on the branch it had just built).
                            row["baselineReset"] = True
                        # The compiler names the copy's file; the line numbers are the real file's, so name the real one.
                        ctx = self.e.ctx()
                        reason = (out.get("error") or "see the log").replace(str(ctx.copy) + "/", "")
                        reason = own_sentence(out) or reason
                        self.notices.drop("rebuilding")
                        self.notices.replace("rebuild-failed", REBUILD_FAILED.format(reason=reason))
            except Exception as e:  # noqa: BLE001
                row.update(ok=False, error=f"{type(e).__name__}: {e}")
                self.notices.drop("rebuilding")
                self.notices.replace("rebuild-failed", REBUILD_FAILED.format(reason=row["error"]))
            finally:
                self.rebuilding = None
                self.last_rebuild = row
                with open(self.e.h.paths.state / "edits.jsonl", "a") as f:
                    f.write(json.dumps(row, default=str) + "\n")
        threading.Thread(target=run, name="rebuild", daemon=True).start()
        return {"ok": True, "started": True}

    def after_new_build(self, out: dict) -> Callable:
        """What a new build changes here, called by run_setup for every setup that launched one (the page's Rebuild,
        `swift-live-edit rebuild`, a stale `start`), even when a later step failed: the edits waiting for a Rebuild are in it, its branch is the
        baseline, and the classifier reads the new copy (returned, for once the setup has ended: it can take seconds). What the
        build has is the tree as it was copied: a file saved since is the watcher's next change. An older Rebuild's failure goes only when this one worked: a failure after the launch
        gets a notice from the page's `rebuild`, and none from chat."""
        ctx = self.e.built_ctx()
        self.needs_rebuild.clear()
        self.notices.drop("rebuild", "branch", "rebuilding", "location-changed", "real-data-stuck")
        if out.get("ok"):
            self.notices.drop("rebuild-failed")
        try:
            self.branch.reset_baseline((out.get("built") or {}).get("branch"))
        finally:  # the build is known whatever git says: a save made during it would be lost otherwise
            if self.e.queue is not None:
                self.e.queue.drop_files()
            self.e.tree_as_built(ctx)
        return lambda: self.router.warm(ctx)

    def dismiss(self, data: dict) -> dict:
        return {"ok": self.notices.dismiss(int(data.get("id") or 0))}

    def status(self) -> dict:
        from .reasons import TURN_BUSY  # noqa: PLC0415
        busy = self.turn_busy()
        # `held` stays the status answer's key (rule 64): `tools/queue-check` reads `heldReason` from it, and the page may
        # hold an answer from before the rename. It maps each file waiting for a Rebuild to its reason.
        return {"notices": self.notices.visible(), "held": dict(self.needs_rebuild), "readonly": self.branch.readonly,
                "turnBusy": busy, "rebuildBlocked": TURN_BUSY if busy else None,
                "gitBusy": self.branch.git_busy, "rebuilding": self.rebuilding, "lastRebuild": self.last_rebuild,
                "routerWarmMs": self.router.warm_ms}


def _mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def install(helper, web, edits) -> Routes:
    r = Routes(edits)
    edits.routes = r
    r.start()
    helper.on_new_build = r.after_new_build
    web.routes["/api/rebuild"] = r.rebuild
    web.routes["/api/refresh"] = r.refresh
    web.routes["/api/dismiss"] = r.dismiss
    return r
