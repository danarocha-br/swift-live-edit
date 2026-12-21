"""Hand edits (spec 4.7 rules 3, 7, 8, 9; 4.8; 6.5 minimal; plan step 11).

A typed value plus Return: stale check, splice into the real file (one byte range, atomic), regenerate that one file into
the copy, wait for the reload from the app's stdout (no short timeout: a crash, a relaunch or Rebuild ends it), and on a
failed reload the compiler's answer about the real file. Every Return ends in exactly one line.
"""
from __future__ import annotations

import contextlib
import difflib
import json
import os
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path

from . import appctl, build, datamode, fields as fields_mod, injection, setup as setup_mod, tokens as tokens_mod
from .config import REDIRECT_TEMPLATES
from .ledger import Ledger
from .names import APP_TARGET_LINE, WARMING, Names

# The scan's refusals a held reload shows in their own words: each says which database and what didn't move it.
REFUSALS_IN_OWN_WORDS = frozenset({"database-outside-home", "database-not-redirected"})

FIELDS = [("paddingTop", "Padding top"), ("paddingRight", "Padding right"), ("paddingBottom", "Padding bottom"),
          ("paddingLeft", "Padding left"), ("foreground", "Colour"), ("background", "Background"), ("radius", "Radius"),
          ("text", "Text")]
WATCH_IDLE_S = 0.25  # the real-tree poll while nothing changes (slice 1: 0.3 s)
WATCH_FAST_S = 0.05  # for WATCH_FAST_FOR_S after any change (the spike's value): the rest of a batch is seen quickly
WATCH_FAST_FOR_S = 3.0
# Measured on a large app's 432 files in scope (plan 2 step 3): one look is 2.2 ms; a fixed 50 ms poll costs 5.1 % of a core,
# 100 ms 2.6 %, 300 ms 1.05 %. The plan's target is under 2 %.
FAILSAFE_S = 600.0  # not a short timeout: only there so a thread never waits forever (14.3 row 2)
# A reload's result when a Rebuild asked for the copy while it waited for InjectionNext: the Rebuild builds what it wrote.
REBUILD_TOOK_OVER = "a rebuild took over before it reloaded"
DROP = ("-emit-dependencies-path", "-emit-const-values-path", "-emit-reference-dependencies-path",
        "-serialize-diagnostics-path", "-o", "-index-store-path", "-index-unit-output-path", "-emit-module-path",
        "-emit-module-doc-path", "-emit-module-source-info-path", "-supplementary-output-file-map")


class Edits:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.Lock()  # held by whatever writes the copy: the apply queue's worker, or a Rebuild
        self._rebuilds_waiting = 0  # Rebuilds waiting for `lock` (`holding_copy`): a reload under it stops its wait
        self._rebuilds_lock = threading.Lock()
        self._probe_lock = threading.Lock()  # `_probe_again` runs from a pick and from the warm-up after a launch
        self.tree_lock = threading.Lock()  # a panel write and the watcher's look never interleave
        self.queue = None  # applyqueue.ApplyQueue, set by install
        self.guard_log: list[dict] = []
        self.last_guard_ms = None
        self.listed_at = 0.0
        self.last_change = 0.0
        self.lines: list[dict] = []  # what the page shows, newest last
        self.timings: list[dict] = []
        self.gen_proc = None
        self.names: Names | None = None
        self.no_probe_seen: object = None  # gen-state's stamp when the LSP last had no name to warm with
        self.longest_wait_s = 0.0
        self.mtimes: dict[str, int] = {}
        self.known: dict[str, str | None] = {}  # the last text of each file in scope: the "old" side of a change
        self.known_root: Path | None = None
        self.routes = None  # routes.Routes, set by install
        self.on_changes = None  # slice 3: fn(ctx, batch) -> True when a real-data step-back took the batch
        self.live = None  # live.Live, set by install
        self._survey = None  # (worktree, token types, colour tokens)
        self._styled = None  # slice 7 step 9: ((rel, line, column, mtime, report id), custom modifiers on the line)
        self.index = None  # index.Index of the worktree (slice 7 step 2), refreshed at start and after a reread
        self._warmed: Names | None = None  # the SourceKit-LSP the first pick was warmed on (slice 9 step 14)
        self._asking = 0  # picks (props, fields) under way: the warm-up gives way to them
        self._ask_lock = threading.Lock()

    # MARK: context

    def ctx(self) -> setup_mod.Context:
        if self.h.worktree is None:
            raise RuntimeError("no app set up yet")
        return setup_mod.context(self.h.paths, self.h.worktree)

    @contextlib.contextmanager
    def holding_copy(self, rebuild: bool = True):
        """`lock`, for a setup (the page's Rebuild, `swift-live-edit rebuild`, `swift-live-edit start`): nothing else reaches the copy
        while it is made again. A reload holds the lock while it waits for InjectionNext, which may never answer (until
        FAILSAFE_S, ten minutes): while a Rebuild waits here, that wait ends at its next look, with REBUILD_TOOK_OVER, never
        "injected". The copy file was written whole before the wait began, so the Rebuild builds it.
        `rebuild=False` (a start, which may build nothing): the lock alone, so a reload is never ended for no build."""
        if not rebuild:
            with self.lock:
                yield
            return
        with self._rebuilds_lock:
            self._rebuilds_waiting += 1
        try:
            self.lock.acquire()
        finally:
            with self._rebuilds_lock:
                self._rebuilds_waiting -= 1
        try:
            yield
        finally:
            self.lock.release()

    def rebuild_waiting(self) -> bool:
        return self._rebuilds_waiting > 0

    def gen(self) -> Path:
        return build.ensure_generator(self.h.paths)

    def splice(self, *args: str) -> dict:
        t = time.time()
        r = subprocess.run([str(self.gen()), "splice", *args], capture_output=True, text=True)
        try:
            out = json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            out = {"ok": False, "error": (r.stdout + r.stderr).strip()[:300] or "splice gave no answer"}
        out["spliceMs"] = round((time.time() - t) * 1000)
        return out

    def ensure_names(self, ctx: setup_mod.Context) -> Names:
        """Started right after setup step 1, in parallel with the build (14.2 row 8); ready once a cross-module name answers."""
        if self.names is None or self.names.root != ctx.worktree:
            # SourceKit-LSP's background index builds into each local package's `.build/index-build`, inside the worktree
            # (gitignored there). Recorded first, so uninstall can remove what our LSP made.
            remember_lsp_index(Ledger(self.h.paths), ctx.worktree, ctx.facts.packages)
            # The probe first: setting a state after the LSP thread started raced with its own "warming" (an app with no
            # package stayed "Still reading the project…" for good; plan 4 step 13).
            probe = warm_probe(ctx)
            log = ctx.wt / "logs" / "lsp.stderr.log"
            if probe:
                self.names = Names(ctx.worktree, log)
                self.names.warm_with(*probe)
            elif not ctx.facts.packages:
                self.names = Names(ctx.worktree, log, warm=False)
            else:
                self.names = Names(ctx.worktree, log, failed=NO_PROBE)
                self.no_probe_seen = gen_stamp(ctx)
        else:
            self._probe_again(ctx)
        return self.names

    def _probe_again(self, ctx: setup_mod.Context) -> None:
        """Started before the copy had a gen-state (the warm name is read from it): look again each time gen-state changes,
        and warm the running LSP once a name turns up, instead of staying failed for the helper's life."""
        with self._probe_lock:
            names = self.names
            if names is None or names.state != NO_PROBE_STATE or names.lsp is None:
                return
            stamp = gen_stamp(ctx)
            if stamp != self.no_probe_seen:
                self.no_probe_seen = stamp
                probe = warm_probe(ctx)
                if probe:
                    names.failed = None
                    names.state = "warming"
                    names.warm_with(*probe)

    # MARK: the first pick, warmed after a start (slice 9 step 14)

    def warm_first_pick(self, app_rec: dict | None = None) -> None:
        """Called once the app is up after a setup (start, Rebuild, relaunch), after the setup's own steps: the first `props`
        on a running SourceKit-LSP pays a one-time cost (about 19 s on a large app at load 27, 9a: 24.8 s), and the first in each
        module more (3.6 s on `FeatureInbox` after the app's own module was warm; another file of a warm module, 0.2-1.3 s).
        So in the background, once per SourceKit-LSP, before anyone picks (#38 Q2): the `props` a pick would ask on the root
        view, then one lookup in each other module on screen, root first, giving way to a pick between lookups."""
        names = self.names
        if names is None or self._warmed is names:
            return
        if names.state == NO_PROBE_STATE:
            # A package project's first start: the LSP started at setup's step 1, before the copy had the gen-state its
            # warm name is read from. The setup has generated it now. Still none: not kept as warmed, so
            # the next launch tries again.
            try:
                self._probe_again(self.ctx())
            except Exception as e:  # noqa: BLE001  a warm-up never stops anything
                self.h.log("pick_warm_error", error=f"{type(e).__name__}: {e}")
            if names.state == NO_PROBE_STATE:
                return
        self._warmed = names
        threading.Thread(target=self._warm_picks, args=(names,), name="pick-warm", daemon=True).start()

    def _warm_picks(self, names: Names) -> None:
        t0 = time.time()
        try:
            while names.state != "ready" and not names.state.startswith("failed") and time.time() - t0 < WARM_WAIT_S:
                time.sleep(0.5)
            if names is not self.names or names.state != "ready":
                self.h.log("pick_warm", skipped=names.state, waitS=round(time.time() - t0, 1))
                return
            t1 = time.time()
            ctx = self.ctx()
            views = self.root_views(ctx)
            gave_way = 0.0
            for i, (rel, line, column) in enumerate(views):
                t = time.time()
                while self._asking and time.time() - t < WARM_YIELD_S:  # a pick goes first; the warm-up waits for it
                    time.sleep(0.05)
                gave_way += time.time() - t
                if i == 0:
                    # The helper's own first-time costs (the token survey, the syntax index, the origin rules) and the first
                    # module's are paid by one `props`, as a pick would ask it.
                    self._props({"path": rel, "line": line, "column": column, "key": "", "warm": True})
                else:
                    # Another module's: one lookup in one of its files is enough (4.9 s for 6 modules against 36.7 s with
                    # a `props` each, which held SourceKit-LSP while a pick waited 20 s).
                    names.definition(str(ctx.worktree / rel), line, column)
            self.h.log("pick_warm", files=[v[0] for v in views], waitS=round(t1 - t0, 1), s=round(time.time() - t1, 1),
                       gaveWayS=round(gave_way, 1))
        except Exception as e:  # noqa: BLE001  a warm-up never stops anything
            self.h.log("pick_warm_error", error=f"{type(e).__name__}: {e}")

    @contextlib.contextmanager
    def _user_ask(self):
        with self._ask_lock:
            self._asking += 1
        try:
            yield
        finally:
            with self._ask_lock:
                self._asking -= 1

    def root_views(self, ctx: setup_mod.Context) -> list[tuple[str, int, int]]:
        """The root-most view of each module in the app's layer tree, root first (at most WARM_MODULES; a key starts with
        its module, `FeatureInbox/InboxView.swift:67:17`); with no tree, the first view in the entry point's file."""
        manifest = json.loads(ctx.manifest.read_text())
        out: list[tuple[str, int, int]] = []
        modules: set[str] = set()

        def add(e: dict | None) -> None:
            if e and e["path"] not in {o[0] for o in out} and (ctx.worktree / e["path"]).is_file():
                out.append((e["path"], int(e["line"]), int(e.get("column") or 1)))
        for r in (self.h.ask_app("insp layers", {}, timeout=2.0) or {}).get("rows") or []:
            key = r.get("key") or ""
            module = key.split("/", 1)[0]
            if key in manifest and module not in modules:
                modules.add(module)
                add(manifest[key])
                if len(out) == WARM_MODULES:
                    return out
        if not out:
            files = [e.get("file") for e in ctx.config.entry_points if e.get("file")]
            entries = sorted((e for e in manifest.values() if files and e["path"] == files[0]),
                             key=lambda e: (e["line"], e.get("column") or 1))
            add(entries[0] if entries else None)
        return out

    # MARK: fields of a selection (asked on selection only)

    def field_cx(self, ctx: setup_mod.Context, real: Path, names: Names) -> fields_mod.Cx:
        """Token types and colour tokens, read once per worktree (about 1 s on a large app), then the classification context."""
        if self._survey is None or self._survey[0] != ctx.worktree:
            from . import config as C  # noqa: PLC0415
            try:
                cfg = C.read(ctx.worktree)
                scopes, cfg_tokens = C.scope_of(cfg), cfg.tokens
            except Exception:  # noqa: BLE001 - no config: the whole tree
                scopes, cfg_tokens = ["**"], None
            self._survey = (ctx.worktree, tokens_mod.survey(ctx.worktree, scopes, cfg_tokens)["types"],
                            tokens_mod.colours(ctx.worktree, scopes))
        return fields_mod.Cx(names=names, real=real, root=ctx.worktree, token_types=self._survey[1], colours=self._survey[2],
                             decl=lambda rel, line, name: self.splice("decl-plan", "clean", str(ctx.worktree / rel),
                                                                      f"{line}:1", name))

    def rows_for(self, ctx: setup_mod.Context, rel: str, line: int, column: int) -> dict:
        """Every value leaf of the view, classified (plan 5 step 2)."""
        real = ctx.worktree / rel
        rep = self.splice("fields", "clean", str(real), f"{line}:{column}")
        if not rep.get("ok"):
            return {"ok": False, "error": rep.get("error") or "No values to edit here."}
        names = self.ensure_names(ctx)
        rows = fields_mod.rows(self.field_cx(ctx, real, names), rep["leaves"])
        self.mark_branches(ctx, rel, rows)
        out = {"ok": True, "name": rep.get("name"), "fields": rows, "lsp": names.state}
        try:  # plan 5 step 8: the page names the component rule for this view's file
            cmap = json.loads((ctx.gen_state / "components.json").read_text())
            app = json.loads((ctx.gen_state / "options.json").read_text()).get("appModule", "App")
            from .components import key_of  # noqa: PLC0415
            if key_of(rel, app) in cmap:
                out["component"] = cmap[key_of(rel, app)]
        except (OSError, ValueError):
            pass
        return out

    def mark_branches(self, ctx: setup_mod.Context, rel: str, rows: list[dict]) -> None:
        """Plan 5 step 6: the recorder's answer for each ternary on the view, through the bridge; then the branch on screen
        comes first among its ternary's rows."""
        if self.live is None:
            return
        key_of = lambda line, col: self.live.key(ctx, rel, line, col)  # noqa: E731
        keys = sorted({key_of(r["branch"]["line"], r["branch"]["column"]) for r in rows
                       if r.get("branch") and r["branch"].get("line")})
        if not keys:
            return
        reply = self.h.ask_app("branches", {"keys": keys}, timeout=1.0) or {}
        fields_mod.mark_branches(rows, reply.get("branches") or {}, key_of)
        order = {"showing": 0, "differs": 1, "unknown": 1, "hidden": 2}
        editable = [r for r in rows if not r["readOnly"]]
        rest = [r for r in rows if r["readOnly"]]
        first = {}
        for i, r in enumerate(editable):
            first.setdefault((r.get("branch") or {}).get("expression") or id(r), i)
        editable.sort(key=lambda r: (first[(r.get("branch") or {}).get("expression") or id(r)],
                                     order.get(r.get("branchMark"), 1) if r.get("branch") else 0))
        rows[:] = editable + rest

    def fields(self, data: dict) -> dict:
        with self._user_ask():
            return self._fields(data)

    def _fields(self, data: dict) -> dict:
        """The selection's rows. With `defer` (plan 6 step 7), a parameter row comes back at once as "Still following…"
        (`pending`), and the page asks `/api/fields/follow` for the followed rows; without it, followed here as before."""
        ctx = self.ctx()
        rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        if not (ctx.worktree / rel).is_file():
            return {"ok": False, "error": "This view's file isn't in the worktree."}
        out = self.rows_for(ctx, rel, line, column)
        if not out.get("ok"):
            return out
        self.definition(ctx, data, rel, out)
        if data.get("keys") and any(r.get("parameter") for r in out["fields"]):
            if data.get("defer"):
                from . import follow as follow_mod  # noqa: PLC0415
                self._rows_cache = ((rel, line, column, (ctx.worktree / rel).stat().st_mtime_ns),
                                    [dict(r) for r in out["fields"]])
                out["fields"] = [dict(r, pending=True, readOnly=True, control="readonly", hint=follow_mod.STILL)
                                 if r.get("parameter") else r for r in out["fields"]]
                out["following"] = True
            else:
                out["fields"] = self.follow(ctx, out["fields"], [str(k) for k in data["keys"]])
        self.decorate(ctx, rel, out["fields"])
        return out

    def props(self, data: dict) -> dict:
        data = {k: v for k, v in data.items() if k != "warm"}  # the warm-up's own switch, never a caller's
        with self._user_ask():
            return self._props(data)

    def _props(self, data: dict) -> dict:
        """Slice 7 step 5: the selection's property set (its kind's rows), each with value and origin, read-only past its own
        line (7a, rule 46). A separate answer from `fields`, so the page stays as in 0.7.1 until step 10 renders it."""
        from . import origins  # noqa: PLC0415
        ctx = self.ctx()
        rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        key = str(data.get("key") or "")
        if not (ctx.worktree / rel).is_file():
            return {"ok": False, "error": "This view's file isn't in the worktree."}
        t = time.time()
        rep = self.splice("fields", "clean", str(ctx.worktree / rel), f"{line}:{column}")
        leaves = rep.get("leaves") or [] if rep.get("ok") else []
        index = self.ensure_index(ctx)
        if index.report is None:
            index.start()
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            manifest = {}
        line_rows, cx = {}, None
        try:  # slice 7 step 7: built for a view with no leaves too, whose inserts still offer the app's tokens
            cx = self.field_cx(ctx, ctx.worktree / rel, self.ensure_names(ctx))
        except Exception as e:  # noqa: BLE001 - the rows stand without tokens
            self.h.log("props_rows_failed", error=str(e)[:200])
        if leaves and cx is not None:
            try:
                rows = fields_mod.rows(cx, leaves)
                line_rows = {r.get("field"): r for r in rows if r.get("field")}
            except Exception as e:  # noqa: BLE001 - the origins stand without today's classification
                self.h.log("props_rows_failed", error=str(e)[:200])
        under, above, env, rect, untraced = None, None, None, None, False
        state = self.h.ask_app("insp state", {}, timeout=1.0) or {}
        sel = state.get("selected") or {}
        if key and sel.get("key") == key:
            rect = sel.get("rect")
            layers = (self.h.ask_app("insp layers", {}, timeout=1.0) or {}).get("rows") or []
            under = origins_under(layers, sel.get("id"))
            above = origins_above(layers, sel.get("id"))
            answer = self.h.ask_app("insp env", {}, timeout=1.0) or {}
            env, untraced = answer.get("keys"), answer.get("built") is False

        reps: dict[tuple, dict | None] = {}

        def fields_at(r: str, ln: int, col: int):
            if (r, ln, col) not in reps:
                reps[(r, ln, col)] = self.splice("fields", "clean", str(ctx.worktree / r), f"{ln}:{col}") \
                    if (ctx.worktree / r).is_file() else None
            return reps[(r, ln, col)]

        def leaves_at(r: str, ln: int, col: int):
            got = fields_at(r, ln, col)
            return got.get("leaves") if got and got.get("ok") else None

        src = origins.Sources(rel=rel, line=line, column=column, key=key, name=rep.get("name") or str(data.get("name") or ""),
                              leaves=leaves, root=ctx.worktree, index=index, leaves_at=leaves_at, manifest=manifest,
                              under=under, env=env, rect=rect, line_rows=line_rows, untraced=untraced,
                              chain=rep.get("chain") if rep.get("ok") else None, above=above, fields_at=fields_at)
        out = origins.props(src)
        if data.get("offer", True):  # slice 7 step 7 (7b): unset rows written by insert, set rows reset by remove
            from . import inserts  # noqa: PLC0415
            from . import origin_edits  # noqa: PLC0415
            try:
                inserts.offer(src, out, rep.get("chain") or [] if rep.get("ok") else [], cx)
                # slice 7 step 8 (7b): origin edits at the place each origin line names, overrides, the ⋯ alternatives
                origin_edits.offer(src, out, cx, lambda r, ln, col: self.rows_for(ctx, r, ln, col).get("fields"))
            except Exception as e:  # noqa: BLE001 - the rows stand read-only, as in 7a
                self.h.log("props_offer_failed", error=f"{type(e).__name__}: {e}"[:300])
        out["name"] = src.name
        out["ms"] = round((time.time() - t) * 1000)
        if data.get("internal"):
            out["src"] = src
        return out

    def decorate(self, ctx: setup_mod.Context, rel: str, rows: list[dict]) -> None:
        if self.live is None:
            return
        for r in rows:
            if not r.get("at") and not r.get("pending"):  # a followed row is written at its call site, by Return: no drag
                self.live.decorate_row(ctx, rel, r)

    def fields_follow(self, data: dict) -> dict:
        """Plan 6 step 7: the second half of a deferred selection: its parameter rows followed (the same 15 s budget, H9),
        in their order, each replacing its "Still following…" row."""
        ctx = self.ctx()
        rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        if not (ctx.worktree / rel).is_file():
            return {"ok": False, "error": "This view's file isn't in the worktree."}
        cached = getattr(self, "_rows_cache", None)
        if cached is not None and cached[0] == (rel, line, column, (ctx.worktree / rel).stat().st_mtime_ns):
            rows = [dict(r) for r in cached[1]]
        else:
            got = self.rows_for(ctx, rel, line, column)
            if not got.get("ok"):
                return got
            rows = got["fields"]
        params = [r for r in rows if r.get("parameter")]
        followed = self.follow(ctx, params, [str(k) for k in data.get("keys") or []]) if params else []
        by_field = {r.get("selectedField", r.get("field")): r for r in followed}
        out = [by_field.get(r["field"], r) for r in params]
        self.decorate(ctx, rel, out)
        return {"ok": True, "fields": out}

    def definition(self, ctx: setup_mod.Context, data: dict, rel: str, out: dict) -> None:
        """Plan 6 step 7 (H5, 14.3 row 7): a component as used here, the call first. The selection is a call of a type defined
        in another file of the worktree: the rows are the call's, and "Definition: `<file>:<line>`" says where the type is;
        ⌥↓ goes inside. The component line is the definition file's, when the call's own file has none."""
        from . import follow as follow_mod, reach  # noqa: PLC0415
        key = str(data.get("key") or "")
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            return
        e = manifest.get(key)
        name = follow_mod.base_name((e or {}).get("name") or "")
        if not name or not name[0].isupper():
            return
        files = sorted({m["path"] for m in manifest.values()
                        if reach.type_of(m.get("enclosing")) == name and m.get("path") and m["path"] != rel})
        for path in files:
            try:
                lines = (ctx.worktree / path).read_text(encoding="utf-8", errors="ignore").split("\n")
            except OSError:
                continue
            at = reach.declaration(lines, name)
            if at is None:
                continue
            where = f"{path}:{at[0]}"
            out["definition"] = {"path": path, "line": at[0], "type": name,
                                 "text": follow_mod.DEFINITION.format(where=f"`{where}`")}
            if "component" not in out:
                try:
                    cmap = json.loads((ctx.gen_state / "components.json").read_text())
                    app = json.loads((ctx.gen_state / "options.json").read_text()).get("appModule", "App")
                    from .components import key_of  # noqa: PLC0415
                    if key_of(path, app) in cmap:
                        out["component"] = cmap[key_of(path, app)]
                except (OSError, ValueError):
                    pass
            return

    def follow(self, ctx: setup_mod.Context, rows: list[dict], keys: list[str]) -> list[dict]:
        """Plan 5 step 14: each parameter row followed up the selection's ancestors (`keys`, nearest first, from the page)
        to the argument its caller passes. One 15 s budget per selection (H9); each follow goes to the helper's log."""
        from . import follow as follow_mod  # noqa: PLC0415
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            return rows
        ancestors = [manifest[k] for k in keys if k in manifest and (ctx.worktree / manifest[k]["path"]).is_file()]
        names = self.ensure_names(ctx)

        def leaves_at(rel: str, line: int, column: int) -> list[dict] | None:
            rep = self.splice("fields", "clean", str(ctx.worktree / rel), f"{line}:{column}")
            return rep.get("leaves") if rep.get("ok") else None

        def log(entry: dict) -> None:
            with open(self.h.paths.state / "follow.jsonl", "a") as f:
                f.write(json.dumps({**entry, "at": time.time()}) + "\n")

        return follow_mod.follow_rows(rows, ancestors, leaves_at,
                                      lambda rel: self.field_cx(ctx, ctx.worktree / rel, names), budget=follow_mod.BUDGET_S, log=log)

    def places(self, data: dict) -> dict:
        """Plan 5 step 15 (H6): N, the places in code that call the selected view's component (the type whose body holds
        the tag), with previews and stories counted apart. Asked by the page after the fields, so a slow index never holds
        the fields back; the answer goes to the helper's log with its time."""
        from . import reach  # noqa: PLC0415
        ctx = self.ctx()
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            return {"ok": False, "error": reach.NO_TYPE}
        key = str(data.get("key") or "")
        e = manifest.get(key)
        name = reach.type_of((e or {}).get("enclosing"))
        screen = self.on_screen(key) if e else None  # step 16: no tag, no M and K
        t = time.time()
        if not e or not name:
            out = {"state": "failed", "reason": reach.NO_TYPE}
        else:
            out = reach.places(self.ensure_names(ctx), ctx.worktree, e["path"], name)
        out["ms"] = round((time.time() - t) * 1000)
        out["line"] = reach.full_line(out, screen)
        if screen:
            out["screen"] = screen
            if reach.single_row(out.get("n"), screen["m"]):
                out["single"] = reach.SINGLE_ROW
        with open(self.h.paths.state / "places.jsonl", "a") as f:
            f.write(json.dumps({"type": name, "state": out["state"], "n": out.get("n"), "previews": out.get("previews"),
                                "m": (screen or {}).get("m"), "k": (screen or {}).get("k"),
                                "hidden": (screen or {}).get("hidden"), "clipped": (screen or {}).get("clipped"),
                                "screenMs": (screen or {}).get("ms"), "ms": out["ms"], "at": time.time()}) + "\n")
        return {"ok": True, **out}

    def on_screen(self, key: str) -> dict | None:
        """Plan 5 step 16: M and K for a tag key, from the runtime's copies; None while a change waits to reload (the tags
        may be stale until it lands) or when the app doesn't answer."""
        if self.queue is not None:
            q = self.queue.status()
            if q["waiting"] or q["held"] or q["after"] or q["applying"] or q["panelsWaiting"]:
                return None
        t = time.time()
        reply = self.h.ask_app("insp copies", {"key": key}, timeout=1.0) or {}
        if not reply.get("ok") or "m" not in reply:
            return None
        return {"m": int(reply["m"]), "k": int(reply["k"]), "hidden": int(reply.get("hidden", 0)),
                "clipped": int(reply.get("clipped", 0)), "rects": reply.get("rects") or [],
                "coveredRects": reply.get("coveredRects") or [], "ms": round((time.time() - t) * 1000)}

    def nearest_editable(self, data: dict) -> dict:
        """Spec 6.7: for a pick with nothing editable, the nearest ancestor that has an editable value (keys nearest first,
        at most 12). The selection doesn't move; the page offers the button."""
        ctx = self.ctx()
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            return {"ok": False}
        for i, key in enumerate((data.get("keys") or [])[:12]):
            e = manifest.get(str(key))
            if not e or not (ctx.worktree / e["path"]).is_file():
                continue
            out = self.rows_for(ctx, e["path"], int(e["line"]), int(e["column"]))
            if out.get("ok") and any(not r["readOnly"] for r in out["fields"]):
                return {"ok": True, "index": i, "name": e.get("name") or key}
        return {"ok": True, "index": None}

    def prepare(self, data: dict) -> dict:
        """Plan 5 step 7: the text of a prepared request, for the page's request box. Nothing is sent from here (rule 29)."""
        from . import asks  # noqa: PLC0415
        ctx = self.ctx()
        sel = data.get("selection") or {}
        kind = str(data.get("kind") or "")
        if kind == "row":
            return self.prepare_row(sel, str(data.get("prop") or ""), only=bool(data.get("only")))
        row, info = None, None
        if sel.get("path") and data.get("field"):
            out = self.rows_for(ctx, str(sel["path"]), int(sel["line"]), int(sel["column"]))
            row = next((r for r in out.get("fields") or [] if r["field"] == data["field"]), None)
            if row is None:
                return {"ok": False, "error": "this value isn't on the view any more"}
        if kind == "change-token" and row:
            info = self.token_info(ctx, row)
        if kind == "only-this-use":
            if row is None or row.get("readOnly") or row.get("at"):
                return {"ok": False, "error": "only an editable value of this view can get its own parameter"}
            if row.get("kind") == "metric":  # plan 6 step 8: §6.3 is about a component's values, not a `*Metrics` constant
                return {"ok": False, "error": "a shared `*Metrics` constant isn't this view's own value"}
            info = self.call_site(ctx, sel, [str(k) for k in data.get("keys") or []])
            if not info.get("where"):
                return {"ok": False, "error": info.get("error") or "can't see where this component is used"}
        if self._survey is None:
            self.field_cx(ctx, ctx.worktree / str(sel.get("path") or ""), self.ensure_names(ctx))
        try:
            text = asks.prepared(kind, sel, row, self._survey[1], self._survey[2], info)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        out = {"ok": True, "text": text, "info": info}
        if kind == "only-this-use":  # slice 7 step 9: a new parameter, so Send says it needs a rebuild (rule 40)
            from . import origin_edits  # noqa: PLC0415
            out["rebuild"] = origin_edits.SEND_REBUILD
        return out

    def prepare_row(self, sel: dict, prop: str, only: bool = False) -> dict:
        """Slice 7 step 9: "Ask Claude…" from a property row: the row, its value and its origin, with the shared value's
        use places (#8). Read from `props` again, so the text says what the files say now."""
        from . import asks  # noqa: PLC0415
        if not sel.get("path"):
            return {"ok": False, "error": "This view has no line of its own to name."}  # final (slice 7)
        ans = self.props({k: sel.get(k) for k in ("path", "line", "column", "key", "name")})
        if not ans.get("ok"):
            return ans
        row = next((p for p in ans["props"] if p["prop"] == prop), None)
        if row is None:
            return {"ok": False, "error": "This row is no longer on the view."}  # final (slice 7)
        names = (getattr(self.ensure_index(self.ctx()), "report", None) or {}).get("names") or {}
        o = row.get("origin") or {}
        info: dict = {}
        shared = o.get("name") if o.get("kind") in ("metric", "modifier") else o.get("owner")
        if shared and names.get(shared):
            info["places"] = [u.rsplit(":", 1)[0] for u in names[shared].get("uses") or []]
        if o.get("kind") == "default" and names.get(o.get("key") or ""):
            info["decl"] = names[o["key"]].get("decl")
        text = asks.prepared("row", dict(sel, name=ans.get("name") or sel.get("name")), row, info=info)
        if only:  # slice 7 step 8: ⋯ "Only this use…" on a value set inside: a new parameter, so a rebuild (#8 §5)
            from . import origin_edits  # noqa: PLC0415
            text = text.replace("Change it to: ", origin_edits.ASK_ONLY + "Change it to: ", 1)
            return {"ok": True, "text": text, "info": info, "row": row, "rebuild": origin_edits.SEND_REBUILD}  # step 9
        return {"ok": True, "text": text, "info": info, "row": row}

    def styled_by(self, sel: dict) -> list[dict]:
        """Slice 7 step 9: the custom modifiers applied on the selection's line, for the selection line (#10). Cached per
        line and file version; empty while the index is being built."""
        from . import origins  # noqa: PLC0415
        rel, line, column = sel.get("path"), sel.get("line"), sel.get("column")
        if not rel or not line or not column:
            return []
        ctx = self.ctx()
        p = ctx.worktree / str(rel)
        try:
            mtime = p.stat().st_mtime_ns
        except OSError:
            return []
        index = self.ensure_index(ctx)
        if index.report is None:
            index.start()
            return []
        key = (str(rel), int(line), int(column), mtime, id(index.report))
        if self._styled and self._styled[0] == key:
            return self._styled[1]
        rep = self.splice("fields", "clean", str(p), f"{line}:{column}")
        src = origins.Sources(rel=str(rel), line=int(line), column=int(column), key=str(sel.get("key") or ""),
                              name=rep.get("name") or "", leaves=(rep.get("leaves") or []) if rep.get("ok") else [],
                              root=ctx.worktree, index=index)
        mods = origins.styled_by(src)
        self._styled = (key, mods)
        return mods

    def call_site(self, ctx: setup_mod.Context, sel: dict, keys: list[str]) -> dict:
        """Plan 5 step 17: the component the selection sits in (the type whose body holds its tag) and the call of it this
        copy comes from: the nearest ancestor tag that calls the type."""
        from . import follow as follow_mod, reach  # noqa: PLC0415
        try:
            manifest = json.loads(ctx.manifest.read_text())
        except (OSError, ValueError):
            return {"error": reach.NO_TYPE}
        name = reach.type_of((manifest.get(str(sel.get("key") or "")) or {}).get("enclosing"))
        if not name:
            return {"error": reach.NO_TYPE}
        for k in keys:
            e = manifest.get(k)
            if e and follow_mod.base_name(e.get("name") or "") == name:
                return {"type": name, "where": f"{e['path']}:{e['line']}"}
        return {"type": name, "error": f"can't see where `{name}` is used on screen"}

    def token_info(self, ctx: setup_mod.Context, row: dict) -> dict:
        """A token's own value and use count (spec 6.4: the row shows them, no hand field)."""
        c = (row.get("class") or {})
        rel, line = c.get("definedIn"), c.get("line")
        out = {"definedIn": rel, "line": line, "uses": None, "value": None}
        if not rel or not line:
            return out
        p = ctx.worktree / rel
        try:
            text = p.read_text(encoding="utf-8").split("\n")[line - 1]
        except (OSError, IndexError):
            return out
        name = row["old"].split(".")[-1]
        m = re.search(r"\bstatic\s+(?:let|var)\s+(" + re.escape(name) + r")\b[^=]*=\s*(.*)$", text)
        m2 = re.search(r"\bstatic\s+(?:let|var)\s+(" + re.escape(name) + r")\b", text)
        if m:
            out["value"] = m.group(2).strip()
        elif (body := re.search(r"\{\s*(.*?)\s*\}\s*$", text)):  # `static var accent: Color { Color(dark: …) }`
            out["value"] = body.group(1)
        if m2:
            col = len(text[: m2.start(1)].encode("utf-8")) + 1
            refs = self.ensure_names(ctx).references(str(p), line, col)
            out["uses"] = None if refs is None else len(refs)
        return out

    # MARK: the edit

    # MARK: the real tree, watched (an edit made outside the panel, e.g. `git checkout -- <file>`, reaches the app too)

    def scope_files(self, ctx: setup_mod.Context) -> list[str]:
        r = subprocess.run(["/usr/bin/git", "-C", str(ctx.worktree), "ls-files", "-co", "--exclude-standard", "-z"],
                           capture_output=True, text=True)
        scope = json.loads((ctx.gen_state / "options.json").read_text()).get("tagInclude") or []
        prefixes = [g.split("*")[0] for g in scope]
        return [f for f in r.stdout.split("\0") if f.endswith(".swift") and any(f.startswith(p) for p in prefixes)]

    def reread_tree(self, ctx: setup_mod.Context) -> None:
        """The texts and mtimes of every Swift file in scope, as they are now: the "old" side of the next change. Run at
        start and after a Rebuild, which generated every file from the tree as it is."""
        files = self.scope_files(ctx)
        self.known = {f: _read(ctx.worktree / f) for f in files}
        self.mtimes = {f: _mtime(ctx.worktree / f) for f in files}
        self.known_root = ctx.worktree
        self.ensure_index(ctx).start()

    def ensure_index(self, ctx: setup_mod.Context):
        """The syntax index of the worktree (slice 7 step 2); `start()` refreshes it off the request path."""
        from .index import MODIFIERS, Index, write_modifier_map  # noqa: PLC0415
        if self.index is None or self.index.root != ctx.worktree:
            self.index = Index(self.gen, ctx.worktree, self.h.paths.state, log=getattr(self.h, "log", None))
            # Step 4: the runtime follows the custom modifiers' body lines as edits move them.
            self.index.after = lambda report: write_modifier_map(ctx.gen_state / MODIFIERS, report, ctx.facts.app_module)
        return self.index

    def look(self, ctx: setup_mod.Context, list_new: bool = False) -> int:
        """One look at the real tree: files whose mtime changed (and, with `list_new`, files added since the last listing)
        go to the apply queue as one batch. Returns how many changed. Used by the watcher, and at once by a turn's Stop and
        "Reload now": a file Claude added a moment before stopping must be in the frozen batch (slice 2 step 6)."""
        if self.known_root != ctx.worktree:
            self.reread_tree(ctx)
            self.listed_at = time.time()
            return 0
        if list_new or time.time() - self.listed_at > 30:
            for f in self.scope_files(ctx):  # files added since: "old" is None, which routes to Rebuild
                if f not in self.mtimes:
                    self.mtimes[f] = -1
            self.listed_at = time.time()
        with self.tree_lock:
            changed = [f for f in list(self.mtimes) if _mtime(ctx.worktree / f) != self.mtimes.get(f)]
            if not changed:
                return 0
            self.last_change = time.time()
            batch = []
            for f in changed:
                self.mtimes[f] = _mtime(ctx.worktree / f)
                new = _read(ctx.worktree / f) if self.mtimes[f] else None
                batch.append({"rel": f, "old": self.known.get(f), "new": new, "seenAt": time.time()})
                if new is None:
                    self.mtimes.pop(f, None)
        if self.index is not None:
            self.index.start()  # slice 7 step 4: body lines move with edits; the runtime reads the new ones
        if self.routes and self.routes.branch.readonly:
            for b in batch:
                self.known[b["rel"]] = b["new"]
            return len(batch)
        if self.on_changes is not None and self.on_changes(ctx, batch):
            # Slice 3 step 9: a data-code change ended a real-data run before anything applied; the Rebuild on the copy
            # takes these files (it regenerates from the tree), so nothing reaches the queue.
            for b in batch:
                self.known[b["rel"]] = b["new"]
            return len(batch)
        self.queue.add_files(batch)
        return len(batch)

    def look_now(self) -> int:
        """A look right now, new files included, from another thread (a turn's Stop)."""
        if self.h.worktree is None or self.h.setup["running"] or (self.routes and self.routes.rebuilding):
            return 0
        try:
            return self.look(self.ctx(), list_new=True)
        except Exception as e:  # noqa: BLE001
            self.h.log("look_now_error", error=f"{type(e).__name__}: {e}")
            return 0

    def watch_real_tree(self) -> None:
        """Polls the mtimes of the Swift files in scope (adaptive, see WATCH_IDLE_S). The files that changed in one look, and
        that the edit path didn't just write itself, go to the apply queue. While git holds its index lock nothing is read;
        while editing is off after a branch change, nothing reaches the copy."""
        def loop():
            self.listed_at = 0.0
            self.last_change = 0.0
            while True:
                time.sleep(WATCH_FAST_S if time.time() - self.last_change < WATCH_FAST_FOR_S else WATCH_IDLE_S)
                if self.h.worktree is None or self.h.setup["running"] or (self.routes and self.routes.rebuilding):
                    continue
                if self.routes and self.routes.branch.git_busy:
                    continue
                try:
                    self.look(self.ctx())
                except Exception as e:  # noqa: BLE001
                    self.h.log("real_tree_watch_error", error=f"{type(e).__name__}: {e}")
                    time.sleep(2)

        threading.Thread(target=loop, name="real-tree-watch", daemon=True).start()

    def apply_files(self, items: list[dict]) -> dict:
        """The apply queue's worker, holding self.lock: one settled batch of real-tree changes, in module order."""
        ctx = self.ctx()
        return self.outside_batch(ctx, [{"rel": i["rel"], "old": i["old"], "new": i["new"]} for i in items],
                                  queued={i["rel"]: {"seenAt": i.get("seenAt"), "waitS": round(time.time() - i["at"], 2),
                                                     "coalesced": i.get("coalesced", 0)} for i in items})

    def outside_batch(self, ctx: setup_mod.Context, batch: list[dict], queued: dict | None = None) -> dict:
        """One batch of real-tree changes, files already in module order: the data guard, the route (classified together),
        then held for a Rebuild, or reloaded one at a time with one line per file, then at most one reset."""
        rels = [b["rel"] for b in batch]
        names = ", ".join(rels)
        guard = self.data_guard(ctx, rels)
        answer = guard or (self.routes.router.classify(ctx, batch) if self.routes
                           else {"route": "reload", "reason": "", "files": []})
        for b in batch:
            self.known[b["rel"]] = b["new"]
        row = {"files": rels, "by": "file change", "route": answer["route"], "routeReason": answer.get("reason"),
               "routeMs": answer.get("ms"), "guard": (guard or {}).get("id"), "guardMs": self.last_guard_ms, "queued": queued,
               "load": round(os.getloadavg()[0], 1)}
        if answer["route"] == "rebuild":
            text = self.routes.hold(ctx, answer)
            row.update(result="held")
            self.lines.append({"text": f"{names} changed outside the panel. {text}", "ok": True, "at": time.time()})
        else:
            # Override values first (spec 4.10): every value the classifier can show at once is shown before the reloads, and
            # cleared after them, whatever the batch's own route.
            live_keys = []
            if self.live is not None:
                values = {}
                for fa in answer.get("files", []):
                    for k, text in (fa.get("liveValues") or {}).items():
                        v = self.live.number(ctx, text)
                        if v is not None:
                            values[k] = v
                if values:
                    reply = self.h.ask_app("live", {"values": values}, timeout=1.0)
                    live_keys = list(values)
                    row.update(live=values, liveOk=bool(reply.get("ok")), liveAt=round(time.time() * 1000, 1))
            extra = [f["rel"] for f in answer.get("files", []) if f["rel"] not in rels]
            results = []
            for f in rels + extra:
                if f in (self.routes.held if self.routes else {}):
                    continue
                r = self.reload(ctx, f, 0, {"line": 0}, {"bytesAfter": 0, "bytesBefore": 0}, time.time())
                results.append({"file": f, **r})
                if r["result"] == "injected":
                    self.lines.append({"text": f"Reloaded {f} after a change outside the panel ({r['ms'] / 1000:.1f} s)",
                                       "ok": True, "at": time.time()})
                else:
                    self.lines.append({"text": f"{f} changed outside the panel and didn't reload: "
                                               f"{(r.get('cleanErrors') or r.get('errors') or [r['result']])[0]}",
                                       "ok": False, "at": time.time()})
            row["reloads"] = results
            stale = [r for r in results if r["result"] == "needs rebuild"]
            if stale and self.routes:
                # A stale module (dlopen "symbol not found", spec 4.10): the Rebuild line, never Claude.
                reason = ("another module in the running app is older than this change (a symbol it needs isn't there "
                          "yet)")
                self.routes.hold(ctx, {"route": "rebuild", "reason": reason, "files": [
                    {"rel": r["file"], "route": "rebuild", "findings": [{"route": "rebuild", "reason": reason}]} for r in stale]})
            if live_keys:
                self.h.ask_app("liveClear", {"keys": live_keys}, timeout=1.0)
                row["liveClearedAt"] = round(time.time() * 1000, 1)
            ok = all(r["result"] == "injected" for r in results)
            if ok and results and answer["route"] == "reset":
                reset = self.routes.reset(answer["reason"])
                row["reset"] = reset.get("ok")
                row["resetAt"] = round(time.time() * 1000, 1)
                if not reset.get("ok"):
                    self.lines.append({"text": f"Reloaded {names}, but the screen didn't start again: {reset.get('error')}",
                                       "ok": False, "at": time.time()})
            row["result"] = "injected" if ok else "error"
        with open(self.h.paths.state / "edits.jsonl", "a") as out:
            out.write(json.dumps(row, default=str) + "\n")
        return row

    # MARK: the data guard on reloads (decision E1)

    def data_guard(self, ctx: setup_mod.Context, rels: list[str]) -> dict | None:
        """Before files reach the copy by reload: the setup scan only runs at Run and Rebuild, so reloaded code would reach no
        other layer (spec 3b.3). A change to the dataRedirect entry's own file, or an uncovered data path in these files,
        holds the batch as Rebuild; the Rebuild's own scan then refuses if the path is still uncovered."""
        t = time.time()
        redirect_files = {e.get("file") for e in ctx.config.entry_points if e.get("template") in REDIRECT_TEMPLATES}
        touched = sorted(set(rels) & redirect_files)
        hit = None
        if touched:
            hit = {"id": "redirect-file-changed",
                   "reason": f"`{touched[0]}` holds the data redirect, so a reload can't be trusted to keep this run off "
                             f"your real data; a rebuild checks it again"}
        else:
            scan = subprocess.run([str(self.gen()), "scan", str(ctx.worktree), str(ctx.copy), str(ctx.gen_state),
                                   "--options", str(ctx.gen_state / "options.json"), "--files", "\n".join(rels)],
                                  capture_output=True, text=True)
            try:
                report = json.loads(scan.stdout.strip().splitlines()[-1])
            except (IndexError, ValueError):
                report = {"ok": False, "id": "scan-failed", "error": (scan.stdout + scan.stderr).strip()[:300]}
            if scan.returncode != 0 or not report.get("ok", False):
                bad = next((m for m in report.get("matches", []) if not m.get("covered")), {})
                where = f"`{bad['file']}:{bad['line']}`" if bad else "a changed file"
                hit = {"id": report.get("id", "scan-failed"),
                       "reason": f"{where} builds a path to your app's data that no `dataRedirect` entry covers, so a "
                                 f"reload can't keep this run off your real data"
                       if report.get("id", "").startswith("redirect-uncovered") else
                       report["error"] if report.get("id") in REFUSALS_IN_OWN_WORDS else
                       f"the data check couldn't read the changed files ({report.get('error', 'no answer')})"}
        ms = round((time.time() - t) * 1000)
        self.guard_log = (self.guard_log + [{"files": rels, "ms": ms, "held": (hit or {}).get("id")}])[-50:]
        self.last_guard_ms = ms
        if not hit:
            return None
        return {"route": "rebuild", "reason": hit["reason"], "id": hit["id"], "ms": ms,
                "files": [{"rel": r, "route": "rebuild", "findings": [{"route": "rebuild", "reason": hit["reason"]}]}
                          for r in rels]}

    def edit(self, data: dict) -> dict:
        t_recv = time.time()
        images = getattr(self.h, "images", None)
        seen: dict = {}

        def run():
            # Plan 6 step 4: the screen's before-image just before the write (the first per screen only), in the queue's turn.
            if images is not None:
                seen["pending"] = images.panel_before([str(data.get("path") or "")])
            return self._edit(data, t_recv)
        row = self.queue.run_panel(run, rel=str(data.get("path") or "") or None)
        if images is not None and row.get("writtenAt"):
            images.panel_after([str(row.get("file"))] + list(row.get("readers") or []), row, seen.get("pending"))
        review = getattr(self.h, "review", None)
        step = None
        if review is not None:  # plan 6 step 2: recorded before the answer goes back
            try:
                step = review.panel_write(data, row)
                if step:
                    row["step"] = step["id"]
                    row["stepN"] = step.get("n")  # slice 9 step 6: its number in this run, for the Δ mark
            except Exception as e:  # noqa: BLE001  the record never stops an edit
                self.h.log("review_error", error=f"{type(e).__name__}: {e}")
        if getattr(self.h, "undo", None) is not None:  # plan 6 step 5: its snapshot becomes the last step's
            self.h.undo.panel_step(step)
        self.lines.append({"text": row["line"], "ok": row["ok"], "at": time.time()})
        self.timings.append(row)
        with open(self.h.paths.state / "edits.jsonl", "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        return row

    def written(self, data: dict) -> None:
        """A panel write is in the file. Called at each place a write lands, before the reload is waited for: the warm-up
        then runs while the app reloads, so it is done before the next edit can arrive (the page sends none while this one
        is answered). Started after the answer, it began 3-6 s late and the next edit waited on it (step 10's gate)."""
        self.warm_rows(data)

    def warm_rows(self, data: dict) -> None:
        """Slice 9 step 7 (#38 Q1): once a write lands, the row lookup `/api/fields` runs, again, in the background. The write
        changed the file's mtime, which the class cache is keyed on, so the next write's row check finds it warm instead of
        going back to SourceKit-LSP. That check itself is unchanged: it reads the file as it is then."""
        try:
            ctx = self.ctx()
            rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        except (KeyError, TypeError, ValueError, AttributeError):
            return

        def run():
            t = time.time()
            try:
                ok = bool(self.rows_for(ctx, rel, line, column).get("ok"))
            except Exception as e:  # noqa: BLE001  a warm-up that fails leaves the next check cold, as before
                ok = f"{type(e).__name__}: {e}"[:120]
            self.h.log("rows_warm", file=rel, ok=ok, ms=round((time.time() - t) * 1000))
        threading.Thread(target=run, name="rows-warm", daemon=True).start()

    def turn_open(self) -> bool:
        turns = getattr(self.h, "turns", None)
        return bool(turns is not None and turns.machine.state != "closed")

    def _refuse(self, row: dict, reason: str) -> dict:
        row.update(ok=False, line=f"Didn't write: {reason}")
        return row

    def _edit(self, data: dict, t_recv: float) -> dict:
        t_start = time.time()
        if self.live is not None and data.get("liveKey"):
            self.live.released([str(data["liveKey"])])
        row = self._edit_inner(data, t_recv)
        row["queueWaitMs"] = round((t_start - t_recv) * 1000)
        if row.get("ok") and row.get("branchMark") == "hidden":
            row["line"] += f" · {fields_mod.APPLIED_HIDDEN}"  # the branch is not on screen
        return row

    def _edit_inner(self, data: dict, t_recv: float) -> dict:
        ctx = self.ctx()
        rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        field, expect, value = str(data["field"]), str(data["expect"]), str(data["value"])
        row = {"file": rel, "lc": f"{line}:{column}", "field": field, "from": expect, "to": value,
               "returnAt": data.get("returnAt"), "receivedAt": round(t_recv * 1000, 1), "load": round(os.getloadavg()[0], 1)}
        real = ctx.worktree / rel
        if not real.is_file():
            return self._refuse(row, f"`{rel}` isn't in the worktree")
        if self.routes and self.routes.branch.readonly:
            return self._refuse(row, self.routes.branch.refusal())
        if self.routes and self.routes.rebuilding:
            return self._refuse(row, "the app is rebuilding; edit again once it reopens")
        if field.startswith("="):
            return self._edit_decl(ctx, data, row)
        if field[:1] in ("+", "-"):
            return self._edit_insert(ctx, data, row, t_recv)
        swap = field.startswith("~")
        if swap:  # slice 7 step 8: a `*Metrics` constant swapped on its reading line only ("Change on … only…")
            from . import origin_edits  # noqa: PLC0415
            field = field[1:]
            rows = self.rows_for(ctx, rel, line, column)
            r = next((x for x in rows.get("fields") or [] if x.get("leaf") == field and x.get("kind") == "metric"), None)
            if r is None:
                return self._refuse(row, origin_edits.R_LINE_GONE)
            if r.get("warming"):
                return self._refuse(row, WARMING)
            family = r.get("family")
            tokens = []
            if family in fields_mod.TOKEN_FAMILIES:
                tokens = [n for _, n in self.field_cx(ctx, real, self.ensure_names(ctx)).token_values(family)]
            why = fields_mod.allowed({"control": "number", "familyTokens": tokens, "label": r.get("label") or ""}, value)
            if why:
                return self._refuse(row, why)
            if expect != (r.get("metric") or {}).get("name"):
                return self._refuse(row, f"stale: the line reads `{(r.get('metric') or {}).get('name')}`, the panel "
                                         f"showed `{expect}`")
        plan = self.splice("plan", "clean", str(real), f"{line}:{column}", field)
        if not plan.get("ok"):
            return self._refuse(row, plan.get("error", "no such value here"))
        string = field == "text" or plan.get("kind") in ("string", "localized")
        expect_src = json.dumps(expect, ensure_ascii=False) if string else expect
        if field.startswith("@") and not swap:  # a swap's row was checked above, as the metric it reads
            # The row the page showed, classified again: the value must be one it offers (plan 5 step 2).
            rows = self.rows_for(ctx, rel, line, column)
            base = field.split("#")[0]
            r = next((x for x in rows.get("fields") or [] if x["field"] == base), None)
            if r is None:
                return self._refuse(row, "this value isn't on the view any more")
            if r.get("warming"):
                return self._refuse(row, WARMING)
            why = fields_mod.allowed(r, value)
            if why:
                return self._refuse(row, why)
            row["branchMark"] = r.get("branchMark")
        if plan["old"] != expect_src:
            if self.turn_open():
                row["refusal"] = "claude-changed"
                return self._refuse(row, f"Claude changed this value. The file now holds `{plan['old']}`.")
            return self._refuse(row, f"stale: the file holds `{plan['old']}`, the panel showed `{expect_src}`")
        if field.startswith("@") or swap:
            pass  # checked above, by its row
        elif plan["kind"] in ("member", "name"):
            c = self.ensure_names(ctx).classify(str(real), plan["nameLine"], plan["nameColumn"], plan["old"].split(".")[-1])
            if c.get("warming"):
                return self._refuse(row, WARMING)
            if c["kind"] != "token":
                return self._refuse(row, c.get("reason") or APP_TARGET_LINE)
        elif plan["kind"] not in ("literal", "string"):
            return self._refuse(row, "this value is an expression, not a literal or a token")
        with self.tree_lock:
            before = real.read_text(encoding="utf-8")
            if getattr(self.h, "undo", None) is not None:
                self.h.undo.before_write([rel])  # plan 6 step 5: the step's files before its write
            t_w0 = time.time()
            out = self.splice("apply", "clean", str(real), f"{line}:{column}", field, expect_src, value)
            t_written = time.time()
            if not out.get("ok"):
                if out.get("id") == "claude-changed":  # the compare and swap just before the rename (rule 9)
                    row["refusal"] = "claude-changed"
                    return self._refuse(row, "Claude changed this file while the panel was writing it. Nothing was written.")
                return self._refuse(row, out.get("error", "the splice refused"))
            after = real.read_text(encoding="utf-8")
            self.mtimes[rel] = _mtime(real)
            self.known[rel] = after
        diff = [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
                if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        if out.get("unchanged"):
            row.update(ok=False, result="unchanged", line=f"Didn't write: the file already holds `{out['new']}`")
            return row
        row.update(new=json.loads(out["new"]) if string else out["new"], changedLines=len(diff) // 2 or len(diff),
                   writtenAt=round(t_written * 1000, 1), spliceMs=round((t_written - t_w0) * 1000))
        self.written(data)
        row["lineAt"] = plan["line"]
        name, n = self.origin_count(ctx, data.get("originName"), rel)
        if name:  # slice 7 step 8 (rule 42): an origin edit names what it covers
            from . import origin_edits  # noqa: PLC0415
            where = f"{rel}:{plan['line']}"
            row["reviewText"] = origin_edits.review_text(str(data.get("label") or field), expect, str(row["new"]), where,
                                                         name, n)
            return self._land(ctx, data, row, rel, line, before, after, t_written, t_recv,
                              where=origin_edits.where_text(where, name, n))
        return self._land(ctx, data, row, rel, line, before, after, t_written, t_recv)

    def _land(self, ctx: setup_mod.Context, data: dict, row: dict, rel: str, line: int, before: str, after: str,
              t_written: float, t_recv: float, where: str | None = None) -> dict:
        """A panel write that is in the file: held with Claude's turn, held for a rebuild, or reloaded (and overridden
        first, when it can be). `row` has `changedLines` and `lineAt`; its "Landed in your files" line is set here."""
        where = where or f"{rel}:{row['lineAt']}"
        if self.queue is not None and self.queue.is_held(rel):
            # Claude's turn holds this file: written now, reloaded with the rest when Claude finishes (rule 10).
            self.queue.join_held(rel, after)
            row.update(ok=True, result="held-turn", route="held-turn",
                       line=f"Landed in your files: {where}, {row['changedLines']} line changed. Written. It reloads when "
                            f"Claude finishes.")
            return row
        guard = self.data_guard(ctx, [rel])
        answer = guard or (self.routes.router.classify(ctx, [{"rel": rel, "old": before, "new": after}]) if self.routes
                           else {"route": "reload", "reason": "", "files": []})
        row.update(guard=(guard or {}).get("id"), guardMs=self.last_guard_ms)
        if self.routes and rel in self.routes.held and answer["route"] != "rebuild":
            # The running app still has this file's old layout: a reload of it would fail. It waits with the rest.
            answer = {**answer, "route": "rebuild", "reason": self.routes.held[rel],
                      "files": [{"rel": rel, "route": "rebuild", "findings": []}]}
        row.update(route=answer["route"], routeReason=answer.get("reason"), routeMs=answer.get("ms"))
        if answer["route"] == "rebuild":
            text = self.routes.hold(ctx, answer)
            row.update(ok=True, result="held", line=f"Landed in your files: {where}, {row['changedLines']} line changed. {text}")
            return row
        live_keys, t_live = [], None
        if answer["route"] == "override" and self.live is not None:
            # Shown at once through the override, then compiled in by the reload; the override goes after the reload, so
            # the screen shows the running code again (spec 4.2).
            values = {}
            for fa in answer.get("files", []):
                for k, text in (fa.get("liveValues") or {}).items():
                    v = self.live.number(ctx, text)
                    if v is not None:
                        values[k] = v
            if values:
                reply = self.h.ask_app("live", {"values": values}, timeout=1.0)
                t_live = time.time()
                live_keys = list(values)
                row.update(live=values, liveOk=bool(reply.get("ok")), liveAt=round(t_live * 1000, 1))
        result = self.reload(ctx, rel, line, {}, {}, t_written)
        row.update(result)
        if live_keys:
            self.h.ask_app("liveClear", {"keys": live_keys}, timeout=1.0)
            row["liveClearedAt"] = round(time.time() * 1000, 1)
        applied = ""
        if t_live is not None:
            t0 = float(data["returnAt"]) / 1000 if data.get("returnAt") else t_recv
            applied = f"applied in {t_live - t0:.2f} s, "
        if result["result"] == "injected" and answer["route"] == "reset":
            reset = self.routes.reset(answer["reason"])
            row.update(reset=reset.get("ok"), ok=True,
                       line=f"Landed in your files: {where}, {row['changedLines']} line changed, reloaded in "
                            f"{result['ms'] / 1000:.1f} s, then started this screen again" if reset.get("ok") else
                            f"Landed in your files: {where}, {row['changedLines']} line changed, reloaded, but the screen "
                            f"didn't start again: {reset.get('error')}")
        elif result["result"] == "injected":
            row.update(ok=True, line=f"Landed in your files: {where}, {row['changedLines']} line changed, {applied}"
                                     f"reloaded in {result['ms'] / 1000:.1f} s")

        else:
            reason = (result.get("cleanErrors") or result.get("errors") or [result["result"]])[0]
            row.update(ok=False, line=f"Landed in your files: {where}, {row['changedLines']} line changed, "
                                      f"but it didn't reload: {reason}")
        return row

    def _edit_insert(self, ctx: setup_mod.Context, data: dict, row: dict, t_recv: float) -> dict:
        """Slice 7 step 7 (7b, #9): `+<prop>` writes a row nothing sets, as an insert on the selection; `-<prop>` is "Reset
        to default", a remove. The row is worked out again here from the file as it is (the page's is only a request); the
        generator checks the chain the page read (`chain`) and the removed text (`expect`) against the file (rule 31)."""
        from . import inserts, origin_edits  # noqa: PLC0415
        # The selection's place (`sel`, slice 7 step 8): the rows are worked out there, and the write goes where the row's
        # edit says (`at`: the selection, its style's body, the use of the view that reads a key).
        sel = data.get("selection") if isinstance(data.get("selection"), dict) else data
        rel, line, column = str(sel["path"]), int(sel["line"]), int(sel["column"])
        field, expect, value = str(data["field"]), str(data["expect"]), str(data["value"])
        op, pid = ("insert" if field[0] == "+" else "remove"), field[1:].split(".")[0]
        answer = self.props({"path": rel, "line": line, "column": column, "key": sel.get("key") or "",
                             "name": sel.get("name") or ""})
        p = next((x for x in answer.get("props") or [] if x.get("prop") == pid), None) if answer.get("ok") else None
        target = (p or {}).get("edit" if op == "insert" else "reset")
        if not target or target.get("field") != field:
            target = origin_edits.find(answer, field) if answer.get("ok") else None
        if not target:
            return self._refuse(row, (p or {}).get("hint") if p and p.get("readOnly") and p.get("hint") else inserts.R_GONE)
        if target.get("at"):
            rel, line, column = str(target["at"]["path"]), int(target["at"]["line"]), int(target["at"]["column"])
            row.update(file=rel, lc=f"{line}:{column}")
        real = ctx.worktree / rel
        if not real.is_file():
            return self._refuse(row, f"`{rel}` isn't in the worktree")
        label = str(data.get("label") or target.get("label") or p["label"])
        row.update(op=op, prop=pid)
        if op == "insert":
            why = fields_mod.allowed(target, value)
            if why:
                return self._refuse(row, why)
            if inserts.same(target, value):
                row.update(ok=False, result="unchanged", line=f"Didn't write: {inserts.R_SAME.format(label=label, value=value)}")
                return row
            spec, why = inserts.spec(target, value)
            if spec is None:
                return self._refuse(row, why)
            spec["expectChain"] = [str(n) for n in data["chain"]] if isinstance(data.get("chain"), list) else target["chain"]
            spec["fontModifiers"] = target.get("fontModifiers") or []
            row.update(**{"from": inserts.NONE, "to": value})
        else:
            if expect != target["expect"]:
                return self._refuse(row, f"stale: the file holds `{target['expect']}`, the panel showed `{expect}`")
            spec = dict(target["spec"])
            row.update(**{"from": expect, "to": inserts.NONE})
        row["spec"] = spec
        with self.tree_lock:
            before = real.read_text(encoding="utf-8")
            if getattr(self.h, "undo", None) is not None:
                self.h.undo.before_write([rel])
            t_w0 = time.time()
            out = self.splice(op, "clean", str(real), f"{line}:{column}", json.dumps(spec))
            t_written = time.time()
            if not out.get("ok"):
                if out.get("id") == "claude-changed":
                    row["refusal"] = "claude-changed"
                    return self._refuse(row, "Claude changed this file while the panel was writing it. Nothing was written.")
                return self._refuse(row, out.get("error", "the splice refused"))
            after = real.read_text(encoding="utf-8")
            self.mtimes[rel] = _mtime(real)
            self.known[rel] = after
        diff = [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
                if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        at = int(out.get("line") or line)
        # An override names its key even on the selection: it changes every view inside that reads it (rule 42).
        env = str(data.get("field") or "")[1:].startswith("environment.")
        name, n = self.origin_count(ctx, target.get("originName") if target.get("at") or env else None, rel)
        row.update(new=row["to"], changedLines=max(len([l for l in diff if l[0] == "+"]), len([l for l in diff if l[0] == "-"])),
                   writtenAt=round(t_written * 1000, 1), spliceMs=round((t_written - t_w0) * 1000), lineAt=at,
                   reviewText=inserts.review_text(op, label, row["from"], row["to"],
                                                  origin_edits.where_text(f"{rel}:{at}", name, n)))
        self.written(data)
        return self._land(ctx, data, row, rel, line, before, after, t_written, t_recv,
                          where=origin_edits.where_text(f"{rel}:{at}", name, n))

    def origin_count(self, ctx: setup_mod.Context, name, rel: str | None = None,
                     line: int | None = None) -> tuple[str | None, int | None]:
        """Slice 7 step 8 (rule 42): what an origin write covers, named by the row (`originName`) and counted by the index,
        for its "Landed in your files" line and its review step. (None, None) when the index can't say.

        A name declared in more than one file (a `private enum Metrics` in each) is keyed `name@file` in the index; `rel`,
        the file it's declared in, picks that one (step 14: #18's `Metrics.bar` went unnamed). With `line`, the entry must be
        that declaration: a file can declare the name twice (`AppSnapshotParts.swift` has four `Metrics`), and then the
        index's one entry counts both."""
        if not name:
            return None, None
        try:
            names = (self.ensure_index(ctx).report or {}).get("names") or {}
        except Exception:  # noqa: BLE001
            return None, None
        e = names.get(str(name)) or (names.get(f"{name}@{rel}") if rel else None) or {}
        if line is not None and e.get("decl") and e["decl"] != f"{rel}:{line}":
            return None, None
        return (str(name), e.get("count")) if e.get("count") is not None else (None, None)

    def _edit_decl(self, ctx: setup_mod.Context, data: dict, row: dict) -> dict:
        """A metric edited on its declaration (plan 5 step 5, spec 6.2): only the declaration's value changes (rule 31); its
        file reloads, then every file that reads it (H10), one at a time; a reader that doesn't reload holds a Rebuild
        ("Needs a rebuild")."""
        rel, line, column = str(data["path"]), int(data["line"]), int(data["column"])
        field, expect, value = str(data["field"]), str(data["expect"]), str(data["value"])
        drel, dline, name = field[1:].rsplit(":", 2)
        dline = int(dline)
        rows = self.rows_for(ctx, rel, line, column)
        r = next((x for x in rows.get("fields") or [] if x["field"] == field), None)
        if r is None and data.get("selection"):
            # slice 7 step 8: "Change the default…", a key's default declaration, offered by the selection's rows
            from . import origin_edits  # noqa: PLC0415
            sel = data["selection"]
            answer = self.props({k: sel.get(k) for k in ("path", "line", "column", "key", "name")})
            r = origin_edits.find(answer, field) if answer.get("ok") else None
            r = dict(r, metric={"readers": []}) if r and r.get("default") else None
        if r is None:
            return self._refuse(row, "this value isn't on the view any more")
        if r.get("warming"):
            return self._refuse(row, WARMING)
        why = fields_mod.allowed(r, value)
        if why:
            return self._refuse(row, why)
        string = bool(r.get("string"))
        expect_src = json.dumps(expect, ensure_ascii=False) if string else expect
        readers = list((r.get("metric") or {}).get("readers") or [])
        real = ctx.worktree / drel
        row.update(file=drel, declaration=f"{drel}:{dline}", metric=name, readers=readers)
        with self.tree_lock:
            before = real.read_text(encoding="utf-8")
            if getattr(self.h, "undo", None) is not None:
                self.h.undo.before_write([drel])
            t_w0 = time.time()
            out = self.splice("decl-apply", "clean", str(real), f"{dline}:1", name, expect_src, value)
            t_written = time.time()
            if not out.get("ok"):
                if out.get("id") == "claude-changed":
                    row["refusal"] = "claude-changed"
                    return self._refuse(row, "Claude changed this file while the panel was writing it. Nothing was written.")
                return self._refuse(row, out.get("error", "the splice refused"))
            if out.get("unchanged"):
                row.update(ok=False, result="unchanged", line=f"Didn't write: the file already holds `{out['new']}`")
                return row
            after = real.read_text(encoding="utf-8")
            self.mtimes[drel] = _mtime(real)
            self.known[drel] = after
        diff = [l for l in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
                if l[:1] in "+-" and l[:3] not in ("+++", "---")]
        row.update(new=json.loads(out["new"]) if string else out["new"], changedLines=len(diff) // 2 or len(diff),
                   writtenAt=round(t_written * 1000, 1), spliceMs=round((t_written - t_w0) * 1000))
        self.written(data)
        # Slice 7 step 8 (rule 42): a metric or a key's default names itself and how often it's used.
        from . import origin_edits  # noqa: PLC0415
        name, n = self.origin_count(ctx, data.get("originName"), drel, dline)
        uses = (r.get("metric") or {}).get("uses")
        if data.get("originName") and isinstance(uses, int) and uses > 0:
            # The count the row showed ("used N times", SourceKit-LSP's references), so the Landed line says what the row
            # said (step 14, #18: the index counted another `Metrics.bar` in the same file).
            name, n = str(data["originName"]), uses
        where = origin_edits.where_text(f"{drel}:{dline}", name, n)
        if name:  # the review step names it too, as the Landed line does (step 9's run: it named only the place)
            row["reviewText"] = origin_edits.review_text(str(data.get("label") or r.get("label") or field), expect,
                                                         str(row["new"]), f"{drel}:{dline}", name, n)
        if self.queue is not None and self.queue.is_held(drel):
            self.queue.join_held(drel, after)
            row.update(ok=True, result="held-turn", route="held-turn",
                       line=f"Landed in your files: {where}, {row['changedLines']} line changed. Written. It reloads when "
                            f"Claude finishes.")
            return row
        guard = self.data_guard(ctx, [drel] + readers)
        answer = guard or (self.routes.router.classify(ctx, [{"rel": drel, "old": before, "new": after}]) if self.routes
                           else {"route": "reload", "reason": "", "files": []})
        extra = [f["rel"] for f in answer.get("files", []) if f["rel"] != drel and f["rel"] not in readers]
        readers += extra
        row.update(route=answer["route"], routeReason=answer.get("reason"), guard=(guard or {}).get("id"), readers=readers)
        if answer["route"] == "rebuild":
            text = self.routes.hold(ctx, answer)
            row.update(ok=True, result="held", line=f"Landed in your files: {where}, {row['changedLines']} line changed. {text}")
            return row
        live_keys = []
        if answer["route"] == "override" and self.live is not None:
            values = {}
            for fa in answer.get("files", []):
                for k, text in (fa.get("liveValues") or {}).items():
                    v = self.live.number(ctx, text)
                    if v is not None:
                        values[k] = v
            if values:
                reply = self.h.ask_app("live", {"values": values}, timeout=1.0)
                live_keys = list(values)
                row.update(live=values, liveOk=bool(reply.get("ok")), liveAt=round(time.time() * 1000, 1))
        t0 = time.time()
        result = self.reload(ctx, drel, dline, {"line": dline}, out, t_written)
        row.update(result)
        reloads = []
        if result["result"] == "injected":
            for f in readers:
                rr = self.reload(ctx, f, 0, {"line": 0}, {"bytesAfter": 0, "bytesBefore": 0}, time.time(), force=True)
                reloads.append({"file": f, **{k: rr.get(k) for k in ("result", "ms", "errors")}})
                if rr["result"] != "injected":
                    break
        row["readerReloads"] = reloads
        row["batchMs"] = round((time.time() - t0) * 1000)
        if live_keys:
            self.h.ask_app("liveClear", {"keys": live_keys}, timeout=1.0)
        n = len(readers)
        failed = next((x for x in reloads if x["result"] != "injected"), None)
        if result["result"] != "injected":
            reason = (result.get("cleanErrors") or result.get("errors") or [result["result"]])[0]
            row.update(ok=False, line=f"Landed in your files: {where}, {row['changedLines']} line changed, but it didn't "
                                      f"reload: {reason}")
        elif failed:
            reason = f"`{failed['file']}` reads `{name}` and didn't reload"
            if self.routes and failed["result"] != REBUILD_TOOK_OVER:  # that Rebuild is already on its way
                self.routes.hold(ctx, {"route": "rebuild", "reason": reason, "files": [
                    {"rel": failed["file"], "route": "rebuild", "findings": [{"route": "rebuild", "reason": reason}]}]})
            row.update(ok=True, result="held", line=f"Landed in your files: {where}, {row['changedLines']} line changed. "
                                                    f"Needs a rebuild: {reason}.")
        else:
            also = f", with {n} file{'s' if n != 1 else ''} that read{'s' if n == 1 else ''} it" if n else ""
            row.update(ok=True, line=f"Landed in your files: {where}, {row['changedLines']} line changed, reloaded{also} in "
                                     f"{row['batchMs'] / 1000:.1f} s")
        return row

    # MARK: regenerate one file, then wait for the reload

    def regenerate(self, ctx: setup_mod.Context, rel: str) -> dict:
        if self.gen_proc is None or self.gen_proc.poll() is not None:
            self.gen_proc = subprocess.Popen([str(self.gen()), "stdin", str(ctx.worktree), str(ctx.copy), str(ctx.gen_state)],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.gen_proc.stdin.write(rel + "\n")
        self.gen_proc.stdin.flush()
        return json.loads(self.gen_proc.stdout.readline())

    def reload(self, ctx: setup_mod.Context, rel: str, line: int, plan: dict, out: dict, t_written: float,
               force: bool = False) -> dict:
        """`force`: a file whose own text didn't change still reloads (a reader of a changed metric, H10): the copy file
        is saved again with a comment line at its end, as a nudge does."""
        why = datamode.not_applied(self.h.app_rec)
        if why:  # before the copy is written: InjectionNext reloads whatever is saved there
            return {"result": why, "ms": 0}
        app = appctl.running(self.h.paths)
        if not app:
            return {"result": "app not running", "ms": 0}
        log = Path(app["log"])
        n_before = _text(log).count("[live-edit] injected")
        off = _size(log)
        report = self.regenerate(ctx, rel)
        t_gen = time.time()
        self.update_manifest(ctx, rel, report)
        res = {"genMs": round(report.get("ms", 0), 1), "genAt": round(t_gen * 1000, 1)}
        if not report.get("wrote"):
            if not force:
                return {**res, "result": "no change in the copy", "ms": 0}
            with open(ctx.copy / rel, "a") as f:
                f.write(f"\n// live-edit reload {int(time.time() * 1000)}\n")
            res["forced"] = True
        pid0 = app["pid"]
        nudged = injection.nudge(ctx.copy / rel, log, off, give_way=self.rebuild_waiting)
        res["nudges"] = nudged["nudges"]
        while time.time() - t_written < FAILSAFE_S:
            now_app = appctl.running(self.h.paths)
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
            if self.rebuild_waiting():  # after the look for "injected": a reload that landed says so
                return {**res, "result": REBUILD_TOOK_OVER, "ms": round((time.time() - t_written) * 1000)}
            since = _text(log, off)
            if any(s in since for s in ("Injection failed", "Could not locate", "Injection could not load", "dlopen failed")):
                time.sleep(0.1)
                since = _text(log, off)
                errors = [l.strip()[:300] for l in since.split("\n")
                          if (": error:" in l and l.startswith("/")) or "Could not locate" in l or "dlopen failed" in l]
                r = {**res, "result": "needs rebuild" if "dlopen failed" in since else "error",
                     "ms": round((time.time() - t_written) * 1000), "errors": errors[:6]}
                r.update(self.clean_check(ctx, rel))
                return r
            time.sleep(0.02)
        return {**res, "result": "no reload result after 10 minutes", "ms": round(FAILSAFE_S * 1000)}

    def update_manifest(self, ctx: setup_mod.Context, rel: str, report: dict) -> None:
        if report.get("parseError"):
            return
        manifest = json.loads(ctx.manifest.read_text())
        manifest = {k: v for k, v in manifest.items() if v["path"] != rel}
        for e in report.get("entries", []):
            manifest[e["key"]] = e
        tmp = ctx.manifest.with_suffix(".tmp")
        tmp.write_text(json.dumps(manifest, sort_keys=True))
        os.replace(tmp, ctx.manifest)

    def clean_check(self, ctx: setup_mod.Context, rel: str) -> dict:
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


NO_PROBE = "no cross-module name to warm with"
NO_PROBE_STATE = f"failed: {NO_PROBE}"  # the one failed state that recovers: the copy had no gen-state yet
WARM_MODULES = 12  # slice 9 step 14: modules on screen the warm-up reaches (props on the root view, one lookup in each other)
WARM_WAIT_S = 300.0  # how long the warm-up waits for SourceKit-LSP to be ready
WARM_YIELD_S = 60.0  # how long, at most, it gives way to a pick before its next lookup


def gen_stamp(ctx: setup_mod.Context) -> int | None:
    try:
        return os.stat(ctx.gen_state / "gen-state.json").st_mtime_ns
    except OSError:
        return None


def warm_probe(ctx: setup_mod.Context) -> tuple[str, int, int] | None:
    """A cross-module name to ask while warming: the first `Type.member` in a file of another module, where `Type` is an
    enum or struct the runtime module declares (for example `Space.s4` in FeatureInbox). Its definition answers only once the
    LSP has the packages loaded. A call like `FilterStepper(` is no good: a synthesized init has no definition to return.
    The file must import the runtime module, and `.self`/`.init` are not members: a large app's `Billing/StatusLine.swift`
    (30 Nov) has `decoder.decode(Line.self, …)` with its own `Line`, which never answers, so the LSP stayed warming."""
    try:
        gen_state = json.loads((ctx.gen_state / "gen-state.json").read_text())
        folder = ctx.worktree / gen_state["runtime"]["folder"].rsplit("/", 1)[0]
        module = gen_state["runtime"]["module"]
    except (FileNotFoundError, ValueError, KeyError, TypeError, AttributeError):
        return None
    imports = re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*import\s+(?:\w+\s+)?" + re.escape(module) + r"\b", re.M)
    types: set[str] = set()
    for f in folder.rglob("*.swift"):
        types.update(re.findall(r"^\s*(?:public\s+|package\s+)?(?:enum|struct)\s+([A-Z]\w*)", f.read_text(errors="ignore"), re.M))
    if not types:
        return None
    pattern = re.compile(r"\b(" + "|".join(sorted(types)) + r")\.([a-z]\w*)\b")
    for scope in json.loads((ctx.gen_state / "options.json").read_text()).get("scanInclude", []):
        base = ctx.worktree / scope.split("*")[0]
        for f in sorted(base.rglob("*.swift")) if base.is_dir() else []:
            if str(f).startswith(str(folder)) or "/Tests/" in str(f) or "/Sources/" not in str(f):
                continue
            text = f.read_text(errors="ignore")
            if not imports.search(text):
                continue
            for n, line in enumerate(text.split("\n"), 1):
                if line.lstrip().startswith("//"):
                    continue
                for m in pattern.finditer(line):
                    if m.group(2) not in ("self", "init"):
                        return (str(f), n, len(line[: m.start(2)].encode("utf-8")) + 1)
    return None


def setup_mod_module(ctx: setup_mod.Context, rel: str) -> str:
    parts = rel.split("/")
    if "Sources" in parts and parts.index("Sources") + 2 < len(parts):
        return parts[parts.index("Sources") + 1]
    return ctx.facts.app_module


def _text(path: Path, offset: int = 0) -> str:
    try:
        with open(path, errors="ignore") as f:
            f.seek(offset)
            return f.read()
    except FileNotFoundError:
        return ""


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        return None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def origins_under(layers: list[dict], selected_id) -> list[dict] | None:
    """The layers under the selection, in tree order, depth counted from it (1 = its child)."""
    at = next((i for i, r in enumerate(layers) if r.get("id") == selected_id), None)
    if at is None:
        return None
    base = int(layers[at].get("indent") or 0)
    out = []
    for r in layers[at + 1:]:
        ind = int(r.get("indent") or 0)
        if ind <= base:
            break
        if r.get("key"):
            out.append({"key": r["key"], "name": r.get("name"), "depth": ind - base})
    return out


def origins_above(layers: list[dict], selected_id) -> list[dict] | None:
    """The layers around the selection, nearest first (slice 7 step 8: the use of the view a key is read in)."""
    at = next((i for i, r in enumerate(layers) if r.get("id") == selected_id), None)
    if at is None:
        return None
    out, ind = [], int(layers[at].get("indent") or 0)
    for r in reversed(layers[:at]):
        i = int(r.get("indent") or 0)
        if i < ind:
            ind = i
            if r.get("key"):
                out.append({"key": r["key"], "name": r.get("name")})
    return out


def install(helper, web) -> None:
    edits = Edits(helper)
    helper.edits = edits
    from helper.applyqueue import ApplyQueue  # noqa: PLC0415  slice 2 step 3
    edits.queue = ApplyQueue(edits)
    edits.watch_real_tree()
    helper.on_setup_begin = lambda worktree: edits.ensure_names(setup_mod.context(helper.paths, worktree))
    helper.on_launched = edits.warm_first_pick  # slice 9 step 14: after the setup's own steps, off its path
    web.routes["/api/fields"] = edits.fields
    web.routes["/api/fields/follow"] = edits.fields_follow  # plan 6 step 7: "Still following…", then the followed rows
    web.routes["/api/props"] = edits.props  # slice 7 step 5: property sets and origins (read side)
    web.routes["/api/edit"] = edits.edit
    web.routes["/api/nearest-editable"] = edits.nearest_editable
    web.routes["/api/places"] = edits.places  # plan 5 step 15
    web.routes["/api/prepare"] = edits.prepare
    from helper import routes as routes_mod  # noqa: PLC0415  plan step 14
    routes_mod.install(helper, web, edits)
    from helper import live as live_mod  # noqa: PLC0415  plan step 15
    live_mod.install(helper, web, edits)
    original_status = helper.status

    def status():
        s = original_status()
        s["lines"] = edits.lines[-20:]
        s["queue"] = edits.queue.status()
        s.update(edits.routes.status())
        n = edits.names
        s["lsp"] = None if n is None else {"state": n.state, "readyS": n.ready_s, "warmTries": n.warm_tries,
                                           "lastWarmError": n.last_warm_error, "lastAnswer": n.last_answer}
        return s

    helper.status = status


def remember_lsp_index(ledger: Ledger, worktree: Path, packages) -> None:
    """Each local package's `.build/index-build`, recorded before the helper's LSP makes it (or makes it again)."""
    for pkg in packages:
        index = worktree / pkg / ".build" / "index-build"
        if not index.exists():
            ledger.remember("dir", index, "SourceKit-LSP background index (made by the helper's LSP)")
