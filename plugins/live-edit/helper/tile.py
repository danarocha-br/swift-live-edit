"""The In the app picture (plan 8 step 16; map #16, #20; rules 48 and 49).

The tile on Inspect shows a cropped picture of the app's window with the selected view outlined. This module decides when
that picture is taken, takes it, and answers `/api/tile`.

- **The signals come from the poll, the pictures don't.** The page already polls `insp state` through `/api/app` every
  500 ms. Each answer is handed to `observe`, which only compares it with the one before and notes what changed. A picture
  is taken on the tile's own thread, never inside the page's request, and only when something changed (rule 48):
  - a new screen (another window) or another tab in the app: at once;
  - a reload (`generation`): after the 0.3 s settle `images.py` uses;
  - the selected view's rect, or the window's size, changing: once it has stood still for 250 ms;
  - a new selection only when the picture no longer matches the screen, tab, generation and window size. A walk on the
    same screen reuses the picture, and only the page's outline moves.
- **At most one in flight.** Triggers before a picture is taken make one picture. A trigger while one is in flight makes
  one more after it. The page's retake is refused while one is in flight.
- **The After shot is shared** through `Images.latest`. When an edit lands, `images.py` is about to take its After, so the
  tile leaves that reload to it and adopts the After as its picture: the app isn't asked twice.
- **`"pictures": false`** in the app's `live-edit.json` (rule 49): no picture is ever taken, and the route serves none, not
  even the After shot (which `images.py` still takes for Changes, as before). A config that can't be read counts as off.
- **The page never names a path.** The tile's pictures go to `Images.tile_path()`, and the route sends the PNG itself.
  `PAGE_APP_COMMANDS` is unchanged: `insp shot` is asked only from here and from `images.py`.

The log keeps each picture's times and sizes, never the picture (rule 49), for step 19's cost measure.
"""
from __future__ import annotations

import base64
import threading
import time
from pathlib import Path

from .images import AFTER_SETTLE_S, SHOT_TIMEOUT_S

SETTLE_S = AFTER_SETTLE_S  # after a reload, as the After shot waits
# [mine] (plan step 16): a scroll or a resize moves the rect on every tick. The tile sees it once per page poll (0.5 s), so
# the wait outlasts a poll; at 0.25 s it took a picture between every two polls of one scroll (code review, step 21).
DEBOUNCE_S = 0.75


def pictures_setting(worktree: Path | None) -> bool:
    """The app's `"pictures"` setting, read from its `live-edit.json`. Unreadable, or no app: off."""
    if worktree is None:
        return False
    from . import config as C  # noqa: PLC0415
    try:
        return C.read(Path(worktree)).pictures
    except Exception:  # noqa: BLE001 - a config that can't be read takes no pictures
        return False


def _fingerprint(s: dict) -> dict:
    return {"window": s.get("window"), "tab": s.get("tab"), "generation": s.get("generation"),
            "windowSize": s.get("windowSize")}


class Tile:
    def __init__(self, helper, images, *, clock=time.monotonic, thread: bool = True, pictures=None):
        self.h = helper
        self.images = images
        self.clock = clock
        self.pictures = pictures or self._setting
        self.cond = threading.Condition()
        self.last: dict | None = None  # the newest state answer seen
        self.due: float | None = None  # when the next picture is to be taken
        self.why: set[str] = set()
        self.in_flight = False
        self.again = False  # a trigger came while a picture was in flight
        self.after_coming = False  # images.py is about to take an After shot
        self.reload_waits = False  # a reload seen while an After was coming: the After answers it, or the tile does
        self.after_held: set[str] = set()  # a tab, size or screen change while an After was coming: taken once it lands
        self.failed: dict | None = None  # the fingerprint a picture just failed on: not retried until something changes
        self._cache: tuple | None = None
        images.on_after_start = self.after_start
        images.on_after_end = self.after_end
        if thread:
            threading.Thread(target=self._loop, name="tile", daemon=True).start()

    # MARK: the setting

    def _setting(self) -> bool:
        wt = getattr(self.h, "worktree", None)
        try:
            stamp = (Path(wt) / "live-edit.json").stat().st_mtime_ns if wt else None
        except OSError:
            stamp = None
        if self._cache is None or self._cache[:2] != (wt, stamp):
            self._cache = (wt, stamp, pictures_setting(wt) if stamp is not None else False)
        return self._cache[2]

    # MARK: what changed

    def _picture(self) -> dict | None:
        rec = self.images.latest
        return rec if rec and rec.get("file") else None

    def _stale(self, pic: dict, s: dict) -> bool:
        fp = _fingerprint(s)
        for k, v in fp.items():
            if k == "generation" and (pic.get(k) is None or self.after_coming):
                continue
            if k in pic and pic[k] is not None and pic[k] != v:
                return True
        return False

    def observe(self, s: dict) -> None:
        """A state answer the page's poll (or a row, ↑ or ↓) brought back. Notes what changed; takes nothing itself."""
        if not isinstance(s, dict) or not s.get("ok") or "generation" not in s:
            return
        with self.cond:
            prev, self.last = self.last, s
            if not self.pictures():
                return
            sel = s.get("selected")
            pic = self._picture()
            if pic is not None and pic.get("generation") is None and "window" in pic:
                # An After taken before the poll saw its reload: adopt it.
                pic = self.images.update_latest(pic.get("id"), {"generation": s.get("generation")}) or self._picture()
            if not sel or not s.get("windowVisible"):
                return
            psel = (prev or {}).get("selected")
            if pic is None or not psel or not (prev or {}).get("windowVisible"):
                # The first picture, or a selection or the window back: only if the picture doesn't match.
                if (pic is None or self._stale(pic, s)) and self._idle() and self.failed != _fingerprint(s):
                    self._want(SETTLE_S if pic is not None and pic.get("generation") != s.get("generation") else 0, "screen")
                return
            if (s.get("window"), s.get("tab")) != (prev.get("window"), prev.get("tab")):
                self._want(0, "screen" if s.get("window") != prev.get("window") else "tab")
            if s.get("generation") != prev.get("generation"):
                if self.after_coming:
                    self.reload_waits = True
                elif pic.get("generation") != s.get("generation"):
                    self._want(SETTLE_S, "reload")
            if s.get("windowSize") != prev.get("windowSize"):
                self._want(DEBOUNCE_S, "size")
            if sel.get("key") == psel.get("key"):
                if sel.get("rect") != psel.get("rect"):
                    self._want(DEBOUNCE_S, "rect")
            elif self._stale(pic, s) and self._idle():
                self._want(0, "selection")

    def _idle(self) -> bool:
        return self.due is None and not self.in_flight and not self.after_coming

    def _want(self, delay: float, why: str) -> None:
        """Called with the lock held. Triggers before a picture make one; one while a picture is in flight makes one more."""
        if self.in_flight:
            self.again = True
            self.why.add(why)
            return
        at = self.clock() + delay
        self.due = at if self.due is None else max(self.due, at)
        self.why.add(why)
        self.failed = None
        self.cond.notify_all()

    # MARK: the After shot (images.py)

    def after_start(self) -> None:
        with self.cond:
            self.after_coming = True

    def after_end(self, record: dict | None) -> None:
        with self.cond:
            self.after_coming = False
            if record is not None:
                # The After is the window as it is now. Its generation is the one the poll sees next, if it hasn't yet.
                s = self.last or {}
                fp = _fingerprint(s)
                fp["generation"] = None if not self.reload_waits else s.get("generation")
                self.images.update_latest(record.get("id"), fp)
                if self.reload_waits:
                    self.due, self.why = None, set()
                self.reload_waits = False
            elif self.reload_waits:
                self.reload_waits = False
                self._want(SETTLE_S, "reload")
            held, self.after_held = self.after_held, set()
            for why in sorted(held):
                self._want(0, why)

    # MARK: taking it

    def pump(self) -> bool:
        """Takes the picture that is due, if any. The tile's thread calls it; tests call it with their own clock."""
        with self.cond:
            if self.due is None or self.in_flight or self.clock() < self.due:
                return False
            why, self.due, self.why = sorted(self.why), None, set()
            if self.after_coming:  # the After shot is about to show the window as it is
                self.reload_waits = True
                self.after_held.update(w for w in why if w != "reload")  # the After answers a reload, not these
                return False
            s = self.last or {}
            if not (self.pictures() and s.get("windowVisible") and s.get("selected") and self.h.app.get("conn")):
                return False
            self.in_flight, self.again = True, False
            fp = _fingerprint(s)
        record = None
        try:
            record = self._shoot(why, fp)
        except Exception as e:  # noqa: BLE001 - a picture never stops the helper
            self.h.log("tile_error", error=f"{type(e).__name__}: {e}")
        finally:
            with self.cond:
                self.in_flight = False
                if record is None:
                    self.failed = fp
                if self.again:
                    self.again = False
                    self._want(0, "again")
                self.cond.notify_all()
        return record is not None

    def _shoot(self, why: list[str], fp: dict) -> dict | None:
        path = self.images.tile_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        t0 = time.time()
        reply = self.h.ask_app("insp shot", {"path": str(path)}, timeout=SHOT_TIMEOUT_S)
        roundtrip = round((time.time() - t0) * 1000, 1)
        if not reply.get("ok"):
            self.h.log("tile_failed", why=why, error=reply.get("error"))
            return None
        size = [reply.get("width"), reply.get("height")]
        self.h.log("tile_shot", why=why, appMs=round(float(reply.get("ms") or 0), 1), roundtripMs=roundtrip,
                   bytes=reply.get("bytes"), size=size, scale=reply.get("scale"))
        return self.images.set_latest({"kind": "tile", "file": str(path), "time": time.time(), "size": size,
                                       "scale": reply.get("scale"), "points": reply.get("points"), **fp})

    def _loop(self) -> None:
        while True:
            with self.cond:
                while self.due is None or self.in_flight:
                    self.cond.wait()
                wait = self.due - self.clock()
                if wait > 0:
                    self.cond.wait(wait)
                    continue
            self.pump()

    # MARK: /api/tile

    def route(self, data: dict) -> dict:
        """The latest picture's facts and the selection's rect and visible; the PNG when the page asks for it and lacks
        it (`have`); a retake through the same one-in-flight rule. The page never names a file."""
        on = self.pictures()
        if data.get("retake"):
            with self.cond:
                if not on:
                    return {"ok": False, "pictures": False, "error": "pictures are off for this app"}
                if self.in_flight or self.after_coming:
                    return {"ok": False, "busy": True, "error": "a picture is being taken"}
                self._want(0, "retake")
            return {"ok": True, "pictures": True, "retaking": True}
        with self.cond:
            s = self.last or {}
            busy = self.in_flight or self.due is not None or self.after_coming
        sel = s.get("selected") or {}
        out = {"ok": True, "pictures": on, "picture": None, "busy": bool(busy and on),
               "rect": sel.get("rect"), "visible": sel.get("visible"), "windowVisible": s.get("windowVisible"),
               "windowSize": s.get("windowSize")}
        pic = self._picture() if on else None
        if pic is None:
            return out
        path = Path(pic["file"])
        if not path.is_file():
            return out
        out["picture"] = {k: pic.get(k) for k in ("id", "kind", "time", "generation", "scale", "points", "size")}
        if data.get("png") and data.get("have") != pic.get("id"):
            out["png"] = base64.b64encode(path.read_bytes()).decode()
        return out


def install(helper, web, images) -> Tile:
    tile = Tile(helper, images)
    helper.tile = tile
    helper.on_app_reply = tile.observe  # daemon.py hands it every answer the page's /api/app brings back
    web.routes["/api/tile"] = tile.route
    return tile
