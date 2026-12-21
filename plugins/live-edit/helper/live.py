"""The value override, helper side (plan step 15; spec 4.2, 6.5): a drag's values reach the app through `/api/live` at most
once a frame, the release writes the file through the normal edit, and a drag whose release never comes is cleared after 5 s
with a line saying so (the page can lose a pointer-up)."""
from __future__ import annotations

import json
import threading
import time

LIVE_FIELDS = {"paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "radius"}
# The generator's `liveCalls` and `liveLabels` (Live.swift): a leaf there, reached through ternaries, arithmetic and
# parentheses but not into a call, is an override site (plan 5 steps 2 and 4).
LIVE_CALLS = {"padding", "frame", "cornerRadius", "opacity", "offset", "lineSpacing", "shadow"}
LIVE_LABELS = {"spacing", "cornerRadius"}
FAILSAFE_S = 5.0
ABANDONED = "A drag ended without a release, so the value went back and nothing was written."
SAME_VALUE = "Didn't write: you let go on the value it already had"


def module_of(rel: str, app_module: str) -> str:
    parts = rel.split("/")
    if "Sources" in parts:
        i = parts.index("Sources")
        if i + 2 < len(parts):
            return parts[i + 1]
    return app_module


class Live:
    def __init__(self, edits):
        self.e = edits
        self.drags: dict[str, float] = {}  # key -> last value time, for drags not released yet
        self.lock = threading.Lock()
        self.abandoned: list[dict] = []
        self._tokens_key = None
        self._tokens: dict[str, float] = {}

    def tokens(self, ctx) -> dict[str, float]:
        path = ctx.gen_state / "gen-state.json"
        try:
            stamp = path.stat().st_mtime_ns
        except FileNotFoundError:
            return {}
        if stamp != self._tokens_key:
            self._tokens = json.loads(path.read_text()).get("tokens") or {}
            self._tokens_key = stamp
        return self._tokens

    def app_module(self, ctx) -> str:
        return json.loads((ctx.gen_state / "options.json").read_text()).get("appModule", "App")

    def key(self, ctx, rel: str, line: int, column: int) -> str:
        return f"{module_of(rel, self.app_module(ctx))}/{rel.split('/')[-1]}:{line}:{column}"

    def number(self, ctx, text: str) -> float | None:
        text = text.strip()
        try:
            return float(text)
        except ValueError:
            return self.tokens(ctx).get(text)

    def decorate(self, ctx, rel: str, field: str, plan: dict, f: dict) -> None:
        """A field the override can drag: its site key, its number now, and each token option's number."""
        if field not in LIVE_FIELDS or f.get("readOnly") or plan["kind"] not in ("literal", "member", "name"):
            return
        if not self.e.routes or not self.e.routes.router or not self._override_on(ctx):
            return
        value = self.number(ctx, plan["old"])
        if value is None:
            return
        f["liveKey"] = self.key(ctx, rel, plan["line"], plan["column"])
        f["liveValue"] = value
        if f.get("options"):
            tok = self.tokens(ctx)
            f["optionValues"] = {o: tok[o] for o in f["options"] if o in tok}

    def decorate_row(self, ctx, rel: str, r: dict) -> None:
        """A row the override can drag (plan 5): a number or a numeric token at an override site."""
        if r.get("readOnly") or r.get("control") not in ("number", "tokens") or r.get("family") == "colour":
            return
        in_call = any(p["kind"] == "call" for p in r.get("parents") or [])
        site = (r.get("modifier") in LIVE_CALLS and not in_call) or r.get("argLabel") in LIVE_LABELS
        if not site or not self.e.routes or not self.e.routes.router or not self._override_on(ctx):
            return
        value = self.number(ctx, r["old"])
        if value is None:
            return
        r["liveKey"] = self.key(ctx, rel, r["line"], r["column"])
        r["liveValue"] = value
        tok = self.tokens(ctx)
        opts = [o["value"] for o in r.get("options") or []] + [s["value"] for s in r.get("shortcuts") or []]
        if r.get("control") == "tokens":
            r["optionValues"] = {o: tok[o] for o in opts if o in tok}

    def _override_on(self, ctx) -> bool:
        try:
            return bool(json.loads((ctx.gen_state / "options.json").read_text()).get("liveOverride"))
        except (FileNotFoundError, ValueError):
            return False

    # MARK: the page's calls

    def live(self, data: dict) -> dict:
        values = {str(k): float(v) for k, v in (data.get("values") or {}).items()}
        with self.lock:
            now = time.time()
            for k in values:
                self.drags[k] = now
        return self.e.h.ask_app("live", {"values": values}, timeout=1.0)

    def dragged(self, data: dict) -> dict:
        keys = [str(k) for k in data.get("keys") or []]
        with self.lock:
            for k in keys:
                self.drags.pop(k, None)
        if data.get("end") and data.get("why") == "no change":
            self.e.h.ask_app("liveClear", {"keys": keys}, timeout=1.0)
            self.e.lines.append({"text": SAME_VALUE, "ok": False, "at": time.time()})
        return {"ok": True}

    def released(self, keys: list[str]) -> None:
        """The release came as an edit: the edit path owns the override from here."""
        with self.lock:
            for k in keys:
                self.drags.pop(k, None)

    def watchdog(self) -> None:
        while True:
            time.sleep(0.5)
            with self.lock:
                stale = [k for k, t in self.drags.items() if time.time() - t > FAILSAFE_S]
                for k in stale:
                    self.drags.pop(k, None)
            if stale:
                self.e.h.ask_app("liveClear", {"keys": stale}, timeout=1.0)
                self.abandoned.append({"keys": stale, "at": time.time()})
                self.e.lines.append({"text": ABANDONED, "ok": False, "at": time.time()})
                self.e.h.log("drag_abandoned", keys=stale)


def install(helper, web, edits) -> Live:
    live = Live(edits)
    edits.live = live
    threading.Thread(target=live.watchdog, name="drag-watchdog", daemon=True).start()
    web.routes["/api/live"] = live.live
    web.routes["/api/dragged"] = live.dragged
    return live
