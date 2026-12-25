"""Before and after images per applied batch (spec 9.6, 9.7; plan 2 step 9, decision E5).

- **The screen** is the app's window title plus its tab (9.6 item 3). The app answers `insp screen` with them and the source
  files of the tags drawn on it, and `insp shot` with a PNG of its own window, drawn by the app (no Screen Recording grant).
- **Before** (9.7 item 1): just before a batch applies (a Rebuild is applied inside the batch, so it is captured here too),
  the screen on view is captured unless it already has an image in this run: the oldest stays.
- **After** (9.6): when the batch's result lands, the screen on view again; the latest per screen is kept.
- **The pair stays** (9.7 item 5) only if the screen holds a tag from a file in the batch, or a file in the batch draws no
  view at all (`Tokens.swift`, a helper: "may have touched it").
- **Earlier edits** (9.7 item 6): a before-image taken after an earlier batch of this run that could have touched the screen
  (by the same rule) carries the notice.
- **Per project** (finding #4 of the slice 6 Mac checks): each worktree has its own folder,
  `state/images/<worktree id>/`, as the review record and undo do; a project's Done or new run never touches another's.
  The helper follows the open project (`sync`) before each use.
- **The session** (plan 6 step 4): images live under `state/images/<worktree id>/<run-id>/` with `screens.json` (each edited screen's pair
  and the files that touched it). The run id is kept in `state/images/current` and lasts until Done (`close`), across
  `/swift-live-edit:run`s and helper restarts, as the review record does (rule 36); a run with no session open starts fresh.
- **Panel edits** get images too (step 4): the before just before the write, the after once the edit has reloaded (a metric:
  after the last reader, H10), taken off the panel's answer path. An edit waiting for a Rebuild gets its after at the next batch
  that touches the screen.
- **Undone edits** (finding #6): the review lists, under each screen, only the files still in the session; a screen none of
  whose files is left is not shown (its images stay on disk until Done, so a redo keeps the oldest before).
- **Not on view** (9.7 item 2): a change whose files drew nothing on the screen on view (or with no window on view) is noted;
  the review shows the notice while any of the session's files has no pair.
- **The latest shot** (plan 8 step 16, #16 §4): one record of the newest picture of the window, shared by the After shot and the
  In the app tile (`helper/tile.py`): its file, time, scale, size in points and pixels, and the screen it was taken on. The
  After shot writes it, so after an edit the tile shows the After and the app isn't asked again. The tile's own pictures go
  to `state/images/<worktree id>/tile.png`, written over each time; Done deletes it with everything else. A before-image
  never writes it: it shows the window as it was before the change.
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import threading
import time
import json
from pathlib import Path

from .paths import worktree_id

EARLIER_EDITS = "Before the latest change only. Earlier edits are already in this image."  # final (round 1)
NOT_ON_VIEW = "Only screens that were on view when a change landed have images. Open the others to see them live."  # final (round 1)
NOTHING_ON_VIEW = "Nothing in this change draws on the screen that was on view, so no images were kept."  # final (round 1) [mine]
AFTER_SETTLE_S = 0.3  # [mine]: one or two frames after the last reload before the after-image
SHOT_TIMEOUT_S = 5.0
_NAME = re.compile(r"^\d{3,}-(before|after)\.png$")


def screen_key(screen: dict) -> str:
    title, tab = screen.get("title") or "", screen.get("tab") or ""
    return f"{title} · {tab}" if tab and tab != title else (title or tab or "window")


class Images:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.Lock()
        self.run_id = ""
        self.befores: dict[str, dict] = {}  # screen key → the oldest before-image of this session
        self.afters: dict[str, str] = {}  # screen key → the latest after-image's name
        self.applied: list[str] = []  # files of the batches applied in this session
        self.screens: dict[str, dict] = {}  # screen key → {screen, before, after, files, notice}: edited screens only
        self.unimaged: list[str] = []  # files of changes that left no pair (nothing of them on view)
        self.pending: dict | None = None  # what `before` saw, for `after`
        self.last: dict | None = None
        self.seq = 0  # image names
        self.batches = 0  # the page's "last batch" id
        self.latest: dict | None = None  # plan 8 step 16: the newest picture of the window, After's or the tile's
        self.latest_n = 0
        # The tile hears when an After is on its way and what it took, so it doesn't shoot the same reload again.
        self.on_after_start = lambda: None
        self.on_after_end = lambda record: None
        self.wid = self.project()
        if not self.load():
            self.new_run()

    # MARK: the project (finding #4)

    def project(self) -> str:
        wt = getattr(self.h, "worktree", None)
        return worktree_id(Path(wt)) if wt else "_none"

    def base(self) -> Path:
        return self.h.paths.images / self.wid

    def sync(self) -> None:
        """The open project changed (`projects.open`, a new `/swift-live-edit:run` elsewhere): read that project's session, or start
        one, and leave the other's images as they are."""
        wid = self.project()
        if wid == self.wid:
            return
        with self.lock:
            self.wid = wid
            self.run_id = ""
            self.befores, self.afters, self.applied, self.screens, self.unimaged = {}, {}, [], {}, []
            self.pending, self.last, self.seq = None, None, 0
            self.latest = None
        self.h.log("images_project", project=wid)
        if not self.load():
            self.close(why="project")

    # MARK: the session

    def current_file(self):
        return self.base() / "current"

    def load(self) -> bool:
        """An open session's images, after a helper restart."""
        try:
            run = self.current_file().read_text().strip()
        except OSError:
            return False
        folder = self.base() / run
        if not run or "/" in run or not folder.is_dir():
            return False
        self.run_id = run
        try:
            saved = json.loads((folder / "screens.json").read_text())
        except (OSError, ValueError):
            saved = {}
        self.screens = saved.get("screens") or {}
        self.unimaged = saved.get("unimaged") or []
        self.applied = saved.get("applied") or []
        self.befores = {k: v["before"] for k, v in self.screens.items() if v.get("before")}
        self.befores.update(saved.get("befores") or {})
        self.afters = {k: v["after"]["name"] for k, v in self.screens.items() if v.get("after")}
        names = [int(n.name[:3]) for n in folder.iterdir() if _NAME.match(n.name)]
        self.seq = max(names, default=0)
        return True

    def save(self) -> None:
        if not self.run_id:
            return
        path = self.folder() / "screens.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"screens": self.screens, "unimaged": self.unimaged, "applied": self.applied,
                                   "befores": self.befores}))
        os.replace(tmp, path)

    def new_run(self) -> None:
        """A `/swift-live-edit:run`: an open session (a review not yet Done) keeps its images; otherwise a new run id, and any
        images left from before go."""
        self.sync()
        with self.lock:
            if self.run_id and (self.screens or self.befores) and self.current_file().is_file():
                self.h.log("images_run", run=self.run_id, kept=True)
                return
        self.close(why="run")

    def close(self, why: str = "done") -> None:
        """Done (plan 6 step 6), or a run with no session open: every image of this project goes, and a new run id starts."""
        self.sync()  # Done on the project open now, never on the one these images were read for
        with self.lock:
            root = self.base()
            if root.is_dir():
                for old in root.iterdir():
                    shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
            self.run_id = time.strftime("%Y%m%d-%H%M%S")
            self.befores, self.afters, self.applied, self.screens, self.unimaged = {}, {}, [], {}, []
            self.pending, self.last, self.seq = None, None, 0
            self.latest = None  # tile.png went with the rest of the folder
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.current_file().write_text(self.run_id)
        self.h.log("images_run", run=self.run_id, why=why)

    def folder(self):
        f = self.base() / self.run_id
        f.mkdir(mode=0o700, parents=True, exist_ok=True)
        return f

    # MARK: the latest shot (plan 8 step 16)

    def tile_path(self) -> Path:
        """The tile's one picture, written over each time; `close` deletes it with the rest of the folder."""
        return self.base() / "tile.png"

    def set_latest(self, record: dict) -> dict:
        with self.lock:
            self.latest_n += 1
            self.latest = {**record, "id": f"{self.wid}-{self.run_id}-{self.latest_n}"}
            return self.latest

    def update_latest(self, rec_id: str | None, fields: dict) -> dict | None:
        """Adds `fields` to the latest shot, under the lock, only while it is still the shot `rec_id` names: a newer one is
        never given an older one's facts (slice 9 step 2, #40 Q5 (c)). A new record replaces the old, so a reader holding
        the old one never sees it half changed. The new record, or None when the shot was replaced."""
        with self.lock:
            if self.latest is None or rec_id is None or self.latest.get("id") != rec_id:
                return None
            self.latest = {**self.latest, **fields}
            return self.latest

    # MARK: the app

    def screen(self) -> dict | None:
        reply = self.h.ask_app("insp screen", timeout=2.0)
        return reply if reply.get("ok") else None

    def shot(self, kind: str) -> dict | None:
        with self.lock:
            self.seq += 1
            name = f"{self.seq:03d}-{kind}.png"
        path = self.folder() / name
        t0 = time.time()
        reply = self.h.ask_app("insp shot", {"path": str(path)}, timeout=SHOT_TIMEOUT_S)
        roundtrip = round((time.time() - t0) * 1000, 1)
        if not reply.get("ok"):
            self.h.log("image_failed", kind=kind, error=reply.get("error"))
            return None
        row = {"name": name, "appMs": round(float(reply.get("ms") or 0), 1), "roundtripMs": roundtrip,
               "bytes": reply.get("bytes"), "size": [reply.get("width"), reply.get("height")]}
        self.h.log("image", kind=kind, run=self.run_id, **row)
        if kind == "after":  # plan 8 step 16: the After shot is the window as it is now, so it is the latest shot too
            self.set_latest({"kind": "after", "file": str(path), "time": time.time(), "size": row["size"],
                             "scale": reply.get("scale"), "points": reply.get("points")})
        return row

    def drawing_files(self) -> set[str] | None:
        """Files that draw a view (they have tags in the manifest); None when the manifest can't be read."""
        try:
            manifest = json.loads(self.h.edits.ctx().manifest.read_text())
        except Exception:  # noqa: BLE001
            return None
        return {v.get("path") for v in manifest.values()}

    def may_touch(self, files, screen_files: set[str], drawing: set[str] | None) -> list[str]:
        """The files that could have changed this screen: its own tags' files, and any file that draws no view."""
        return sorted(f for f in files if f in screen_files or (drawing is not None and f not in drawing))

    # MARK: around a batch (called by the apply queue's worker; for an Undo, in its turn under `Edits.lock`)

    def before(self, files: list[str]) -> dict | None:
        self.sync()
        if not self.h.app.get("conn"):
            self.pending = None
            return None
        scr = self.screen()
        if scr is None or not scr.get("visible"):
            self.pending = {"files": files, "key": None}
            return self.pending
        key = screen_key(scr)
        shown = set(scr.get("files") or [])
        if key not in self.befores:
            drawing = self.drawing_files()
            image = self.shot("before")
            if image:
                image["earlier"] = bool(self.may_touch(self.applied, shown, drawing))
                image["at"] = time.time()
                self.befores[key] = image
                self.save()
        self.pending = {"files": files, "key": key, "shown": shown}
        return self.pending

    def after(self, files: list[str], row: dict | None, pending: dict | None = None, *, own: bool = False) -> None:
        """`own`: `pending` is this change's own (a panel edit, taken off the queue's path), not the shared one. The tile
        hears that an After is coming and, at the end, the latest shot it took, or None."""
        took = self.latest_n
        self.on_after_start()
        try:
            self._after(files, row, pending, own=own)
        finally:
            self.on_after_end(self.latest if self.latest_n != took and (self.latest or {}).get("kind") == "after" else None)

    def _after(self, files: list[str], row: dict | None, pending: dict | None = None, *, own: bool = False) -> None:
        self.sync()
        if not own:
            pending, self.pending = self.pending, None
        self.applied += [f for f in files if f not in self.applied]
        if pending is None or not self.h.app.get("conn"):
            self.save()
            return
        time.sleep(AFTER_SETTLE_S)
        scr = self.screen()
        self.batches += 1
        batch = {"id": self.batches, "at": time.time(), "files": files, "result": (row or {}).get("result"),
                 "screens": [], "note": NOT_ON_VIEW}
        if scr is None or not scr.get("visible"):
            batch["note"] = "The app's window was not on view, so no images were taken."  # final (round 1) [mine]
            self.not_imaged(files)
            self.last = batch
            return
        key = screen_key(scr)
        shown = set(scr.get("files") or []) | (pending.get("shown") or set())
        touched = self.may_touch(files, shown, self.drawing_files())
        if not touched:
            batch["note"] = NOTHING_ON_VIEW
            self.h.log("images_kept", batch=files, kept=False, screen=key)
            self.not_imaged(files)
            self.last = batch
            return
        image = self.shot("after")
        if image:
            old = self.afters.get(key)
            self.afters[key] = image["name"]
            if old and old != image["name"]:
                (self.folder() / old).unlink(missing_ok=True)
        before = self.befores.get(key)
        notice = EARLIER_EDITS if before and before.get("earlier") else None
        batch["screens"].append({"screen": key, "before": before, "after": image, "because": touched, "notice": notice})
        with self.lock:
            kept = self.screens.get(key) or {"screen": key, "files": []}
            kept.update(before=before, after=image or kept.get("after"), notice=notice,
                        files=sorted(set(kept["files"]) | set(touched)))
            self.screens[key] = kept
            self.unimaged = [f for f in self.unimaged if f not in touched]
        # A mixed batch (one file on view, one drawn elsewhere: a Claude turn on two screens) keeps its pair for the
        # first and notes the other as not on view (9.7 item 2); before, only a batch touching nothing was noted.
        self.not_imaged([f for f in files if f not in touched])
        self.h.log("images_kept", batch=files, kept=True, screen=key, because=touched)
        self.last = batch

    def not_imaged(self, files: list[str]) -> None:
        with self.lock:
            imaged = {f for s in self.screens.values() for f in s["files"]}
            self.unimaged = sorted(set(self.unimaged) | {f for f in files if f not in imaged})
        self.save()

    # MARK: panel edits (plan 6 step 4)

    def panel_before(self, files: list[str]) -> dict | None:
        try:
            return self.before(files)
        except Exception as e:  # noqa: BLE001  an image never stops an edit
            self.h.log("images_error", error=f"{type(e).__name__}: {e}")
            return None
        finally:
            self.pending = None  # the queue's own pair is not this one

    def panel_after(self, files: list[str], row: dict, pending: dict | None) -> None:
        """After the panel's answer has gone: the edit has reloaded (or not); an edit that waits for a Rebuild is not reloaded yet."""
        # `held` and `held-turn` are the rows' written words (rule 64): a Rebuild is awaited, or Claude's turn.
        if pending is None or row.get("result") in ("held", "held-turn") or not row.get("writtenAt"):
            return

        def take():
            try:
                self.after(files, row, pending, own=True)
            except Exception as e:  # noqa: BLE001
                self.h.log("images_error", error=f"{type(e).__name__}: {e}")
        threading.Thread(target=take, name="panel-after-image", daemon=True).start()

    # MARK: the review (plan 6 step 4)

    def review_view(self, session_files: set[str] | None = None) -> dict:
        """Edited screens only, each with its pair; the not-on-view notice while a session file has no pair. With
        `session_files`, a screen lists only the files still in the session, and one with none left is not shown (#6)."""
        self.sync()
        with self.lock:
            screens = []
            for s in self.screens.values():
                if not (s.get("after") or s.get("before")):
                    continue
                s = dict(s)
                if session_files is not None:
                    s["files"] = [f for f in s.get("files") or [] if f in session_files]
                    if not s["files"]:
                        continue
                screens.append(s)
            missing = [f for f in self.unimaged if session_files is None or f in session_files]
        return {"run": self.run_id, "screens": screens, "notOnView": NOT_ON_VIEW if missing else None, "unimaged": missing}

    # MARK: the page

    def view(self) -> dict | None:
        return self.last

    def image(self, data: dict) -> dict:
        name = str(data.get("name") or "")
        if not _NAME.match(name):
            return {"ok": False, "error": "no such image"}
        self.sync()
        path = self.base() / self.run_id / name
        if not path.is_file():
            return {"ok": False, "error": "no such image"}
        return {"ok": True, "name": name, "png": base64.b64encode(path.read_bytes()).decode()}


def drop_shared_layout(root: Path) -> None:
    """Before finding #4, images lay under `state/images/<run-id>/` for every project at once; they can't be told apart, so
    they go once (a run id never looks like a worktree id)."""
    if not root.is_dir():
        return
    for old in root.iterdir():
        if old.name == "current" or (old.is_dir() and re.fullmatch(r"\d{8}-\d{6}", old.name)):
            shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)


def install(helper, web) -> Images:
    drop_shared_layout(helper.paths.images)
    images = Images(helper)
    helper.images = images
    q = helper.edits.queue
    q.before_batch = images.before
    q.after_batch = images.after
    web.routes["/api/image"] = images.image
    helper.on_run = images.new_run
    original_status = helper.status

    def status():
        s = original_status()
        s["lastBatch"] = images.view()  # kept for tools; the page shows the review instead (plan 6 step 4)
        return s

    helper.status = status
    return images
