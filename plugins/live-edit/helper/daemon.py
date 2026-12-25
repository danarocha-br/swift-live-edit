#!/usr/bin/env python3
"""The Swift Live Edit helper daemon (spec 2.4, 2.9, 10.2; plan step 8).

  python3 -I daemon.py --data <plugin data folder>

One per Mac (a lock in the socket folder). It owns setup, the app's bridge, the edit queue and the page:
- `state/run/ctl.sock` (0600): `bin/swift-live-edit` asks for tickets, status, setup and Rebuild.
- `state/run/app.sock` (0600): the app dials in and the helper asks it.
- HTTP on 127.0.0.1, OS-assigned port: only the page and its /api, behind the guard (Host allowlist, exact Origin, JSON only,
  per-launch key in a header, one-time ticket in the URL fragment).
It exits after an hour with no app and no page poll.
"""
from __future__ import annotations

import contextlib
import fcntl
import hmac
import json
import os
import secrets
import socket
import socketserver
import sys
import threading
import time
import traceback
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helper import appctl, setup as setup_mod  # noqa: E402
from helper.ledger import ensure_state_folders  # noqa: E402
from helper.paths import Paths  # noqa: E402
from helper.protocol import CTL_PROTOCOL  # noqa: E402
from helper.reasons import Refusal  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PAGE_DIR = PLUGIN_ROOT / "page"
TICKET_TTL = 120  # [guess, as in the spike]: the link handed straight to `preview_start`
CHAT_TICKET_TTL = 600  # G7 [mine]: a link shown in chat for the user to click; one use, like every ticket
MAX_BODY = 64 * 1024
# The inspector commands page.js sends through /api/app, and no others. `insp shot` writes a PNG to a path it is given, so
# it stays internal (helper/images.py asks the app directly); a new page command has to be added here.
PAGE_APP_COMMANDS = frozenset("insp " + c for c in ("layers", "outline", "state", "row", "up", "down", "show"))
CTL_MAX = 1024 * 1024  # a hook's input carries up to 2000 characters of prompt and of reply, plus a long transcript path
IDLE_S = float(os.environ.get("LIVE_EDIT_IDLE_S", "3600"))
# Slice 9 step 3 (#35 Q5, rule 54): `start` or `rebuild` from another project, while this helper runs a copy for one, closes
# nothing: it is refused by name before setup starts.
OTHER_PROJECT = "Swift Live Edit is already running on `{project}`. Run `/swift-live-edit:stop` there first."  # final (round 11)

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src blob:; "
                               "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class Helper:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.key = secrets.token_urlsafe(32)  # per launch, memory only
        self.tickets: dict[str, float] = {}
        self.lock = threading.Lock()
        self.app = {"conn": None, "hello": None, "since": None, "next": 0, "waiting": {}}
        self.port = 0
        self.last_page = 0.0
        self.last_app = time.time()
        self.started = time.time()
        self.worktree: Path | None = None
        self.setup = {"running": False, "last": None, "lines": []}
        self.app_rec: dict | None = None
        self.edits = None  # the edit queue (plan step 11)
        self.names = None  # SourceKit-LSP (plan step 10)
        self.events_log = paths.state / "helper-events.jsonl"
        self.ctl_routes: dict = {}  # ctl.sock type -> fn(msg, wfile, conn); the fn writes its own reply lines (slice 2)
        self.stopping = False  # set while `stop` runs: no new Run or Rebuild starts (plan 4 step 1)

    # MARK: Log (no secret is ever written)

    def log(self, event: str, **kw) -> None:
        kw.update(event=event, t=round(time.time(), 3))
        # A line that can't be written (a full disk) never stops what it was logging.
        with self.lock, contextlib.suppress(OSError), open(self.events_log, "a") as f:
            f.write(json.dumps(kw, default=str) + "\n")

    # MARK: The app

    def ask_app(self, cmd: str, args: dict | None = None, timeout: float = 2.0) -> dict:
        if cmd in ("live", "liveClear", "reset"):  # those that change what a running app shows (a reload has its own check)
            from helper import datamode  # noqa: PLC0415
            why = datamode.not_applied(self.app_rec)
            if why:
                return {"ok": False, "error": why}
        with self.lock:
            conn = self.app["conn"]
            self.app["next"] += 1
            rid = self.app["next"]
        if not conn:
            return {"ok": False, "error": "app not connected"}
        waiter = {"event": threading.Event(), "reply": None}
        self.app["waiting"][rid] = waiter
        try:
            send_bounded(conn, (json.dumps({"id": rid, "cmd": cmd, "args": args or {}}) + "\n").encode(), timeout)
        except OSError as e:
            self.app["waiting"].pop(rid, None)
            return {"ok": False, "error": str(e) or type(e).__name__}
        if not waiter["event"].wait(timeout):
            self.app["waiting"].pop(rid, None)
            return {"ok": False, "error": "app did not answer"}
        return waiter["reply"]

    def window_state(self) -> dict:
        """The inspector's state, for the start's window step: `window` and `windowVisible`."""
        reply = self.ask_app("insp state", timeout=2.0)
        return reply if isinstance(reply, dict) else {}

    def quit_app(self) -> None:
        reply = self.ask_app("quit", timeout=2.0)
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "no quit"))

    # MARK: Tickets

    def ticket(self, chat: bool = False) -> str:
        """A one-time ticket in the URL fragment. 120 s for `preview_start`; 10 minutes for a link sent through chat (G7).
        The log records the life of each ticket, never the ticket."""
        ttl = CHAT_TICKET_TTL if chat else TICKET_TTL
        t = secrets.token_urlsafe(24)
        with self.lock:
            now = time.time()
            self.tickets = {k: v for k, v in self.tickets.items() if v > now}
            self.tickets[t] = now + ttl
        self.log("ticket_issued", ttl=ttl, chat=chat)
        return f"http://127.0.0.1:{self.port}/#t={t}"

    def redeem(self, ticket: str) -> bool:
        with self.lock:
            expiry = self.tickets.pop(ticket, None)
        return bool(expiry and expiry >= time.time())

    # MARK: Setup and launch

    def other_project(self, worktree: Path) -> Path | None:
        """The project this helper runs a copy for, when a request names another one and that copy's app is still up."""
        cur = self.worktree
        if cur is None or Path(cur).resolve() == Path(worktree).resolve():
            return None
        if not (self.app["conn"] or appctl.running(self.paths)):
            return None  # nothing of the other project's is running, so switching closes nothing
        return Path(cur)

    def other_project_refusal(self, worktree: Path) -> dict | None:
        """The answer to a start or Rebuild from another project while this one's app is up (#35 Q5): logged, closes
        nothing. None lets the request go on."""
        other = self.other_project(worktree)
        if other is None:
            return None
        self.log("start_refused", running=str(other), asked=str(worktree))
        return {"ok": False, "id": "other-project", "sentence": OTHER_PROJECT.format(project=other.name),
                "running": str(other)}

    def run_setup(self, worktree: Path, rebuild: bool = False, refresh: bool = False, real: bool = False,
                  force: bool = False) -> dict:
        """`force` only after the user's yes in chat to `app-didnt-close`'s question (setup's step 2, slice 10 step 14)."""
        refused = self.other_project_refusal(worktree)
        if refused is not None:
            return refused
        with self.lock:
            if self.setup["running"]:
                return {"ok": False, "error": "setup is already running"}
            self.setup.update(running=True, lines=[])
        try:
            row, afterwards = self._run_setup(worktree, rebuild=rebuild, refresh=refresh, real=real, force=force)
        finally:
            self.setup["running"] = False
        if afterwards is not None:
            try:
                afterwards()
            except Exception as e:  # noqa: BLE001
                self.log("new_build_error", error=f"{type(e).__name__}: {e}")
        if self.app_rec and not self.app_rec.get("ending") and self.on_launched:
            try:
                self.on_launched(self.app_rec)
            except Exception as e:  # noqa: BLE001  the setup's row is written; nothing after it may fail the setup
                self.log("launched_error", error=f"{type(e).__name__}: {e}")
        return row

    def _run_setup(self, worktree: Path, *, rebuild: bool, refresh: bool, real: bool, force: bool) -> tuple[dict, Callable | None]:
        """The setup, until a new build is taken as known, and what `on_new_build` leaves for afterwards. `running` stays on
        for all of it: the watcher starts no look that would compare the files with the build before, and take a save that
        is in the new one for a change."""
        self.worktree = worktree
        before = self.app_rec  # a setup that fails before the launch hands back no app

        def before_copy(ctx):
            try:
                return self.on_copy(ctx) if self.on_copy else None
            except Exception as e:  # noqa: BLE001  a tree that can't be read here never fails the setup
                self.log("before_copy_error", error=f"{type(e).__name__}: {e}")

        def say(line: str) -> None:
            self.setup["lines"].append(line)
            self.log("setup", line=line)

        try:
            # Whole or not at all: a restarted helper finds the real-data record through this file.
            tmp = self.paths.state / "worktree.json.tmp"
            tmp.write_text(json.dumps({"path": str(worktree)}))
            os.replace(tmp, self.paths.state / "worktree.json")
            # Read first: a config that is refused leaves the app that is running, and the watch on it, as they were.
            ctx = setup_mod.read_config(self.paths, worktree)
            if self.app_rec and self.app_rec.get("watch"):
                self.app_rec["watch"].stop()
            if self.on_setup_begin:
                try:
                    self.on_setup_begin(worktree)  # SourceKit-LSP starts now, in parallel with the build
                except Exception as e:  # noqa: BLE001
                    self.log("names_start_failed", error=str(e))
            stale = setup_mod.stale_reasons(ctx)
            builds = bool(stale or rebuild or refresh or real)
            running = not builds and appctl.running(self.paths)
            if not builds and not running and setup_mod.swift_changed(ctx):
                stale, builds = [setup_mod.SWIFT_CHANGED], True  # the row's reason; the setup itself finds nothing stale
            if not builds:
                if running:
                    row = {"ok": True, "kind": "already running", "steps": []}
                else:
                    row, self.app_rec = setup_mod.relaunch(self.paths, worktree, say=say, quit_event=self.quit_app if self.app["conn"] else None,
                                                           ask_state=self.window_state, force=force)
            else:
                row, self.app_rec = setup_mod.setup(self.paths, worktree, rebuild=rebuild or refresh or real, refresh=refresh,
                                                    real=real, say=say,
                                                    quit_event=self.quit_app if self.app["conn"] else None,
                                                    ask_state=self.window_state, force=force, before_copy=before_copy)
            row["stale"] = stale
        except Refusal as r:
            row = {"ok": False, "error": r.sentence, "refusal": r.as_json(), "steps": []}
        except Exception as e:  # noqa: BLE001
            row = {"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-800:]}
        finally:
            if self.app_rec is None and before and before.get("ending"):
                self.app_rec = before  # closed, but its real-data run is still to be ended (`session_tick`)
        if not row.get("ok") and appctl.running(self.paths) and not (self.app_rec and self.app_rec.get("watch")
                                                                      and not self.app_rec["watch"]._stop.is_set()):
            # Setup stopped the watch first; a setup that failed before stopping the app leaves it running. The check
            # after launch goes back on an app on a copy (step 14: a failed Rebuild left it unwatched).
            try:
                if watch_unless_real(self, before):
                    row["watchResumed"] = True
            except Exception as e:  # noqa: BLE001  the caller still gets the setup's own answer
                self.log("watch_not_resumed", error=f"{type(e).__name__}: {e}")
        rd = getattr(self, "real_data", None)
        if rd is not None and not appctl.running(self.paths):
            rd.unsay_stuck()  # the setup closed an app that hadn't closed, then launched none
        self.setup["last"] = {k: v for k, v in row.items() if k != "trace"}
        # A full disk must not turn the setup's own answer, a refusal say, into an OSError.
        with contextlib.suppress(OSError), open(self.paths.state / "setup-runs.jsonl", "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        afterwards = None
        if self.on_new_build and row.get("built") and setup_mod.launched(row):
            # Slice 9 step 12: whatever asked for the setup (the page's Rebuild, `swift-live-edit rebuild`, a stale `start`), the
            # app now runs a build of the branch it recorded, so editing follows that branch.
            try:
                afterwards = self.on_new_build(row)
            except Exception as e:  # noqa: BLE001
                self.log("new_build_error", error=f"{type(e).__name__}: {e}")
        return row, afterwards

    def run_setup_holding_copy(self, worktree: Path, rebuild: bool = False, force: bool = False) -> dict:
        """A setup asked from outside the page (`swift-live-edit start`, `swift-live-edit rebuild`), under the lock the page's Rebuild
        holds: nothing else reaches the copy while it is made again, and the new build's resets (`on_new_build`: the apply
        queue's files, the tree, the edits waiting for a Rebuild) don't race the apply queue's worker (slice 9 step 16, code review). A reload
        waiting for InjectionNext under that lock stops waiting for a Rebuild, not for a start (`Edits.holding_copy`, a
        review)."""
        edits = getattr(self, "edits", None)
        with edits.holding_copy(rebuild=rebuild) if edits is not None else contextlib.nullcontext():
            return self.run_setup(worktree, rebuild=rebuild, force=force)

    on_launched = None
    on_copy = None  # edits: the tree as a setup is about to copy it, so a save during the build isn't taken as built
    # routes: a setup that launched a new build resets the branch baseline (slice 9 step 12). Returns what can wait until the
    # setup has ended, or None.
    on_new_build = None
    on_setup_begin = None
    carrier = None  # sessions.carry: `swift-live-edit start` and `ticket` hand over and pin (slice 2 step 2)

    def status(self) -> dict:
        hello = self.app["hello"] or {}
        rec = appctl.running(self.paths)
        return {
            "ok": True, "helper": "running", "pid": os.getpid(), "protocol": CTL_PROTOCOL, "port": self.port,
            "app": bool(self.app["conn"]),
            "appPid": hello.get("pid") or (rec or {}).get("pid"), "worktree": str(self.worktree) if self.worktree else None,
            "setup": {"running": self.setup["running"], "last": self.setup["last"], "lines": self.setup["lines"][-12:]},
            "watch": None if not (self.app_rec and self.app_rec.get("watch")) else {
                "looks": self.app_rec["watch"].looks, "confirmed": self.app_rec["watch"].confirmed_at is not None,
                "killed": self.app_rec["watch"].killed},
            "dataLine": self.data_line().get("text"),
            "data": self.data_line(),
            "tokens": self.token_line(),
            "idleS": round(time.time() - max(self.last_page, self.last_app), 1),
        }

    _tokens: tuple | None = None  # (worktree, line or None while it is read)

    def token_line(self) -> str | None:
        """Spec 9.10's "Found…" line (plan 4 step 13): read once per worktree, off the request thread (about 1 s on a large app)."""
        wt = self.worktree
        if wt is None:
            return None
        if self._tokens is not None and self._tokens[0] == wt:
            return self._tokens[1]
        self._tokens = (wt, None)

        def read():
            from helper import config as C, tokens  # noqa: PLC0415
            try:
                cfg = C.read(wt)
                line = tokens.survey(wt, C.scope_of(cfg), cfg.tokens)["line"]
            except Exception:  # noqa: BLE001 - a page line only; nothing depends on it
                line = None
            if self._tokens is not None and self._tokens[0] == wt:
                self._tokens = (wt, line)
        threading.Thread(target=read, name="token-line", daemon=True).start()
        return None

    def data_line(self) -> dict:
        """One line at a time (slice 3 step 3), computed from the plan the app was launched on and its check."""
        from helper import datamode  # noqa: PLC0415
        rec = self.app_rec or {}
        if not rec or not appctl.running(self.paths):
            return {}
        blocked = None
        routes = getattr(self.edits, "routes", None) if self.edits is not None else None
        if routes is not None:
            from helper.reasons import TURN_BUSY  # noqa: PLC0415
            blocked = TURN_BUSY if routes.turn_busy() else ("A rebuild is running." if routes.rebuilding else None)
        plan = rec.get("data")
        rd = getattr(self, "real_data", None)
        if plan and rd is not None and rd.stepped_back and plan.get("mode") == "copy":
            plan = {**plan, "again": True}
        return datamode.data_line(plan, rec.get("watch"), rec.get("appName") or "The app", blocked=blocked)

    # MARK: Idle exit

    def idle_watch(self) -> None:
        """Spec 1.7: after an hour with no app and no page, the helper exits through the stop sequence (plan 4 step 2), with
        no question and never forcing. An edit still unwritten makes it wait and try again."""
        while True:
            time.sleep(min(30.0, IDLE_S / 4))
            if self.app["conn"] or appctl.running(self.paths) or self.setup["running"]:
                self.last_app = time.time()
                continue
            if time.time() - max(self.last_page, self.last_app) > IDLE_S:
                self.log("idle_exit", idleS=IDLE_S)
                self.stop_unattended("idle exit")

    def stop_unattended(self, why: str) -> dict:
        """The stop sequence with nobody to ask (the idle exit, the data-folder watch): no question, an unwritten edit waits,
        an app that won't close is never forced. Not stopped → logged; the caller tries again later."""
        from helper import stop as stop_mod  # noqa: PLC0415
        out = stop_mod.run(self, ask=False, why=why, on_unwritten="wait", can_ask_force=False)
        if not out.get("ok"):
            self.log("stop_unattended_not_done", why=why, waiting=bool(out.get("waiting")), refused=bool(out.get("refused")),
                     error=out.get("error"))
        return out

    def data_folder_watch(self, poll_s: float = 10.0) -> None:
        """Spec 3.8: `claude plugin uninstall` deletes `${CLAUDE_PLUGIN_DATA}`; the helper then runs the stop sequence. A kqueue
        on the folder (delete, rename, revoke) wakes it at once; a poll every 10 s [mine] is the backstop. Armed only once the
        folder exists. With `--keep-data` there is no signal, and the idle exit is the backstop."""
        import select  # noqa: PLC0415
        folder = self.paths.plugin_data
        fd, ino = None, None
        kq = select.kqueue()
        while True:
            try:
                st = os.stat(folder)
            except FileNotFoundError:
                st = None
            if ino is not None and (st is None or st.st_ino != ino):
                self.log("data_folder_gone", folder=str(folder))
                out = self.stop_unattended("plugin data folder removed")
                if out.get("ok"):
                    return
                time.sleep(poll_s)
                continue
            if st is not None and ino is None:
                try:
                    fd = os.open(folder, getattr(os, "O_EVTONLY", 0x8000))
                    ino = os.fstat(fd).st_ino
                    kq.control([select.kevent(fd, filter=select.KQ_FILTER_VNODE, flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                                              fflags=select.KQ_NOTE_DELETE | select.KQ_NOTE_RENAME | select.KQ_NOTE_REVOKE)], 0)
                    self.log("data_folder_watch", folder=str(folder))
                except OSError as e:
                    self.log("data_folder_watch_error", error=str(e))
                    fd, ino = None, None
            try:
                kq.control(None, 1, poll_s) if fd is not None else time.sleep(poll_s)
            except OSError:
                time.sleep(poll_s)

    def stop(self, ask: bool = True, why: str = "stop", app_wait: float | None = None, force: bool = False) -> dict:
        """`/swift-live-edit:stop` (spec 1.7, plan 4 step 1): the whole sequence lives in `helper/stop.py`. `force` only after the
        user's yes in chat to the force question (G12)."""
        from helper import stop as stop_mod  # noqa: PLC0415
        return stop_mod.run(self, ask=ask, why=why, app_wait=app_wait, force=force)

    def shutdown(self, *_args) -> None:
        """The helper's own children go with it: SourceKit-LSP was started in its own session, so it would outlive us. Its
        two sockets go too (12.10 item 1: no socket left in `state/run/`); it holds the helper lock, so they are its own."""
        try:
            if self.edits is not None and self.edits.names is not None and self.edits.names.lsp is not None:
                self.edits.names.lsp.proc.terminate()
        finally:
            for sock in (self.paths.ctl_sock, self.paths.app_sock):
                try:
                    sock.unlink()
                except OSError:
                    pass
            os._exit(0)


def watch_unless_real(h: Helper, before: dict | None) -> bool:
    """After a setup that failed with an app still up (the old one, or a new one a later step failed on). Nothing here
    quits it or clears a record. An app on real data has no check after launch; one on a copy gets it back, and True says
    that was tried."""
    from helper import datamode  # noqa: PLC0415
    rec = appctl.running(h.paths)
    if rec is None:
        return False  # it quit since the caller looked
    if datamode.on_real_data(h.paths, h.worktree, h.app_rec or before):
        if h.app_rec is None and before and before.get("pid") == rec["pid"]:
            h.app_rec = before  # the panel, `Back to copy` and the data-code step-back still know it is on real data
        return False
    watch_again(h, rec)
    return True


def resume_watch(h: Helper) -> None:
    """After a helper restart: the worktree it served, and the check after launch on an app that is still running, so a
    running app is never left unwatched. An app on real data is quit instead (F9)."""
    try:
        h.worktree = Path(json.loads((h.paths.state / "worktree.json").read_text())["path"])
    except (FileNotFoundError, ValueError, KeyError):
        return
    rec = appctl.running(h.paths)
    from helper import datamode  # noqa: PLC0415
    from helper.paths import clone_id  # noqa: PLC0415
    try:
        clone = clone_id(h.worktree)
    except ValueError:
        clone = None
    real = datamode.read_record(h.paths, clone) if clone else None
    if real:
        # F9: a restarted helper does not resume real data. It sends that app the quit event (TERM if the bridge does not
        # come back), never SIGKILL and never the check after launch; the next Run is on the copy.
        if rec and datamode.names_app(real, rec):
            h.app_rec = real_app(h, rec, real)  # known from the start: nothing is hot reloaded into it while it quits
            threading.Thread(target=quit_real_app, args=(h, rec, clone), name="real-data-quit", daemon=True).start()
        else:
            datamode.clear_record(h.paths, clone, "helper restart: the real-data app was gone")
        return
    if rec:
        watch_again(h, rec)


def watch_again(h: Helper, rec: dict) -> None:
    """The check after launch on an app that is already running on a copy."""
    from helper import datamode  # noqa: PLC0415
    try:
        ctx = setup_mod.context(h.paths, h.worktree, offline=True)  # no question to Xcode: it may be slow, or fail offline
    except Refusal as e:
        # Nothing kept to work from (a first helper after this version, a refused config):
        # the app stays running and the panel and Stop still reach it, but it isn't watched. Better than a helper that
        # never starts its servers.
        rec["resumed"] = True
        rec["watch"] = None
        h.app_rec = rec
        h.log("watch_not_resumed", pid=rec["pid"], reason=e.id)
        return
    try:
        plan = json.loads((h.paths.run_dir / "data.json").read_text())
    except (FileNotFoundError, ValueError):
        plan = {}
    if plan.get("pid") != rec["pid"]:
        # No record of what this app was launched on: never guess a folder. Watch the real folder with no private file,
        # so a real file open still kills it; the line stays "Starting on a copy…" / `copy-not-confirmed`.
        plan = {"mode": "copy", "folder": str(h.paths.copies_app(ctx.app_id) / "unknown"), "file": ctx.config.data.file
                if not ctx.config.data.none else None}
    if not plan.get("base") and not ctx.config.data.none:
        plan["base"] = ctx.config.data.base  # plan 5 step 9 (H2): a plan written before `base` was kept
    if plan.get("mode") == "copy" and "dataCode" not in plan:
        plan["dataCode"] = datamode.data_code_set(ctx)  # a plan written before slice 3 step 8 has no data-code set
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rec["watch"] = setup_mod.watch_plan(ctx, rec["pid"], plan, ctx.wt / "logs" / f"lsof-{stamp}-resumed.jsonl")
    rec["resumed"] = True
    rec["data"] = plan
    rec["appName"] = ctx.facts.app_name
    h.app_rec = rec
    h.log("watch_resumed" if rec["watch"] else "watch_not_resumed", pid=rec["pid"])
    if h.on_setup_begin:
        h.on_setup_begin(h.worktree)


def real_app(h: Helper, rec: dict, record: dict) -> dict:
    """What a restarted helper knows of a real-data app until it has closed: its data line, and that its run is over
    (`ending`), so nothing is applied to it and no Rebuild keeps real data."""
    try:
        name = setup_mod.context(h.paths, h.worktree, offline=True).facts.app_name
    except Exception:  # noqa: BLE001 - a name for a sentence only
        name = "The app"
    return {**rec, "watch": None, "appName": name, "data": {"mode": "real", "safety": record.get("safety")},
            "ending": {"files": []}}


def quit_real_app(h: Helper, rec: dict, clone: str, wait_bridge: float = 10.0) -> None:
    from helper import datamode  # noqa: PLC0415
    end = time.time() + wait_bridge
    while time.time() < end and not h.app["conn"]:
        time.sleep(0.2)
    try:
        out = appctl.stop(h.paths, quit_event=h.quit_app if h.app["conn"] else None)
    except (RuntimeError, OSError) as e:
        out = {"error": str(e)}
    if "error" in out and appctl.running(h.paths):
        # Still up on real data. The record stays, and `session_watch` ends the run once the app has closed.
        rd = getattr(h, "real_data", None)
        if rd is not None:
            from helper.reasons import real_data_left_open  # noqa: PLC0415
            rd.say_stuck(real_data_left_open((h.app_rec or {}).get("appName") or "The app"))
        h.log("real_data_quit_on_restart_failed", pid=rec["pid"], **out)
        return
    datamode.clear_record(h.paths, clone, "helper restart")
    h.app_rec = None
    h.log("real_data_quit_on_restart", pid=rec["pid"], **out)


H: Helper  # set in main


class AppHandler(socketserver.StreamRequestHandler):
    def handle(self):
        conn = self.request
        H.log("app_connected")
        for raw in self.rfile:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("type") == "hello":
                with H.lock:
                    H.app.update(conn=conn, hello=msg, since=time.time())
                H.last_app = time.time()
                H.log("app_hello", pid=msg.get("pid"), bundle=msg.get("bundle"), marker=msg.get("marker"))
            elif msg.get("type") == "reply":
                waiter = H.app["waiting"].pop(msg.get("id"), None)
                if waiter:
                    waiter["reply"] = msg
                    waiter["event"].set()
        with H.lock:
            if H.app["conn"] is conn:
                H.app.update(conn=None, hello=None, since=None)
        H.last_app = time.time()
        H.log("app_disconnected")


class CtlHandler(socketserver.StreamRequestHandler):
    def handle(self):
        raw = self.rfile.readline(CTL_MAX)
        try:
            msg = json.loads(raw)
        except ValueError:
            self.wfile.write(b'{"ok":false}\n')
            return
        kind = msg.get("type")
        if kind in H.ctl_routes:
            try:
                H.ctl_routes[kind](msg, self.wfile, self.request)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001
                H.log("ctl_error", type=kind, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-800:])
            return
        if kind in ("ticket", "run", "rebuild") and isinstance(msg.get("session"), dict) and H.carrier:
            try:
                if kind == "ticket":
                    H.carrier(msg, kind)
            except Exception as e:  # noqa: BLE001
                H.log("carrier_error", error=f"{type(e).__name__}: {e}")
        if kind == "ticket":
            reply = {"ok": True, "url": H.ticket(chat=msg.get("chat") is True),
                     "ttlS": CHAT_TICKET_TTL if msg.get("chat") is True else TICKET_TTL}
        elif kind == "status":
            reply = H.status()
        elif kind in ("run", "rebuild") and H.stopping:
            reply = {"ok": False, "id": "stopping", "sentence": "Swift Live Edit is stopping. Run it again once it has stopped."}
        elif kind in ("run", "rebuild"):
            worktree = Path(str(msg.get("worktree") or "")).expanduser()
            refused = H.other_project_refusal(worktree) if str(worktree) not in ("", ".") else None
            if not (worktree / "live-edit.json").is_file() and kind == "run":
                reply = {"ok": False, "id": "config-missing", "sentence": "No config file for this app. Ask Claude to write one."}
            elif refused is not None:
                reply = refused  # before the new run id, the pin and setup: nothing of the running project changes
            else:
                if kind == "run" and getattr(H, "on_run", None):
                    H.on_run()  # a new run id: the earlier run's images go (plan 2 step 9)
                if kind == "run" and getattr(H, "review", None) is not None:
                    try:
                        H.review.new_run(worktree.resolve())  # slice 9 step 6: the steps so far fold as an earlier run's
                    except Exception as e:  # noqa: BLE001  the review never stops a start
                        H.log("review_error", error=f"{type(e).__name__}: {e}")
                if kind == "run" and isinstance(msg.get("session"), dict) and H.carrier:
                    H.worktree = worktree.resolve()
                    try:
                        H.carrier(msg, "start")  # pinned before the build: the run turn's own Stop then finds it
                    except Exception as e:  # noqa: BLE001
                        H.log("carrier_error", error=f"{type(e).__name__}: {e}")
                reply = H.run_setup_holding_copy(worktree.resolve(), rebuild=kind == "rebuild", force=msg.get("force") is True)
                reply = json.loads(json.dumps(reply, default=str))
        elif kind == "stop":
            reply = H.stop(ask=not msg.get("yes"), why=str(msg.get("why") or "stop"), force=msg.get("force") is True)
        else:
            reply = {"ok": False, "error": "unknown request"}
        self.wfile.write((json.dumps(reply, default=str) + "\n").encode())


SEND_LOCK = threading.Lock()  # one writer at a time on the app's socket: a message is never interleaved with another


def send_bounded(conn, data: bytes, timeout: float) -> None:
    """Plan 6 step 8 (a carried finding): `sendall` on the app's socket blocked for good once the app stopped reading (an
    app that ignored its quit event, its buffer full of the page's polls), and a second `stop` hung until the script's
    20-minute timeout. Each write now waits at most `timeout` for room; past that the message is dropped as unanswered. A
    message cut half-way would break the app's line reader, so a partial write goes on until done or until the time is up,
    and then the socket is shut so the app reconnects clean.

    macOS ignores `MSG_DONTWAIT` on a blocking Unix socket (its buffers are 8 KiB), so a send larger than the free room
    blocked anyway (seen on the Mac, 25 Nov 2026). Each send is capped at the low-water mark: once `select` says writable,
    the kernel has at least that much room, so even a blocking send returns at once."""
    import select  # noqa: PLC0415
    end = time.monotonic() + max(0.1, timeout)
    try:
        step = max(2048, conn.getsockopt(socket.SOL_SOCKET, socket.SO_SNDLOWAT))
    except OSError:
        step = 2048
    with SEND_LOCK:
        sent = 0
        while sent < len(data):
            left = end - time.monotonic()
            if left <= 0:
                if sent:
                    try:
                        conn.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                raise TimeoutError("the app isn't reading")
            if conn.fileno() < 0:  # closed under us (the app quit): `select` would raise ValueError, not OSError
                raise ConnectionResetError("the app's connection is closed")
            _, writable, _ = select.select([], [conn], [], left)
            if not writable:
                continue
            try:
                sent += conn.send(data[sent:sent + step], socket.MSG_DONTWAIT)
            except BlockingIOError:
                continue


class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve_unix(path: Path, handler) -> None:
    if path.exists() or path.is_symlink():
        path.unlink()
    # No process-wide umask here (plan 5 step 5): a child spawned by another thread while it was 0o177 inherited it, and
    # SourceKit-LSP started under it never answered (its index build can't use what it makes). The socket folder is 0700,
    # so the socket is private from the moment it exists; the chmod is defence in depth.
    server = UnixServer(str(path), handler)
    os.chmod(path, 0o600)
    threading.Thread(target=server.serve_forever, daemon=True).start()


class Web(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    routes: dict = {}  # path -> fn(data) -> dict, filled by the edit and names modules

    def log_message(self, *a):
        pass

    @property
    def hosts(self) -> set[str]:
        return {f"127.0.0.1:{H.port}", f"localhost:{H.port}"}

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self, code, reason):
        H.log("http_refused", method=self.command, path=self.path.split("?")[0], host=self.headers.get("Host"),
              origin=self.headers.get("Origin"), reason=reason)
        n = min(int(self.headers.get("Content-Length") or 0), MAX_BODY)
        if n:
            self.rfile.read(n)
        self._send(code, {"ok": False, "error": reason})

    def do_OPTIONS(self):
        self._refuse(403, "preflight refused")

    def do_GET(self):
        if self.headers.get("Host") not in self.hosts:
            return self._refuse(421, "host not allowed")
        path = self.path.split("?")[0]
        files = {"/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
                 "/page.js": ("page.js", "text/javascript; charset=utf-8"), "/page.css": ("page.css", "text/css; charset=utf-8")}
        if path in files:
            name, ctype = files[path]
            return self._send(200, (PAGE_DIR / name).read_bytes(), ctype)
        self._refuse(404, "not found")

    def do_POST(self):
        h = self.headers
        if h.get("Host") not in self.hosts:
            return self._refuse(421, "host not allowed")
        if h.get("Origin") not in {"http://" + x for x in self.hosts}:
            return self._refuse(403, "origin not allowed")
        if h.get("Sec-Fetch-Site") not in (None, "same-origin"):
            return self._refuse(403, "not same-origin")
        if not (h.get("Content-Type") or "").startswith("application/json"):
            return self._refuse(415, "json only")
        n = int(h.get("Content-Length") or 0)
        if n > MAX_BODY:
            return self._refuse(413, "too large")
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._refuse(400, "bad json")
        if not isinstance(data, dict):
            return self._refuse(400, "bad json")
        path = self.path.split("?")[0]
        if path == "/api/redeem":
            if not H.redeem(str(data.get("ticket") or "")):
                H.log("http_refused", path=path, reason="ticket invalid or used")
                return self._send(401, {"ok": False, "error": "ticket invalid or used"})
            H.log("ticket_redeemed")
            return self._send(200, {"ok": True, "key": H.key})
        if not hmac.compare_digest(h.get("X-Live-Edit-Key") or "", H.key):
            H.log("http_refused", path=path, reason="key missing or wrong")
            return self._send(401, {"ok": False, "error": "key missing or wrong"})
        H.last_page = time.time()
        if path == "/api/state":
            out = H.status()
            if data.get("kinds"):  # slice 8 step 4 (#21 §2): kinds.py's name lists, asked once, so the page draws the glyphs
                from helper import kinds  # noqa: PLC0415
                out["kinds"] = kinds.name_lists()
            return self._send(200, out)
        if path == "/api/app":
            cmd = str(data.get("cmd") or "")
            if cmd not in PAGE_APP_COMMANDS:
                H.log("http_refused", path=path, reason="app command not allowed", cmd=cmd[:80])
                return self._send(200, {"ok": False, "error": "app command not allowed"})
            args = data.get("args") if isinstance(data.get("args"), dict) else None
            reply = H.ask_app(cmd, args=args)
            hook = getattr(H, "on_app_reply", None)  # slice 8 step 16: the tile notes what changed; it takes nothing here
            if hook is not None:
                try:
                    hook(reply)
                except Exception as e:  # noqa: BLE001 - the page's answer goes back whatever the tile makes of it
                    H.log("tile_error", error=f"{type(e).__name__}: {e}")
            return self._send(200, reply)
        fn = Web.routes.get(path)
        if fn is None:
            return self._refuse(404, "not found")
        try:
            return self._send(200, fn(data))
        except Exception as e:  # noqa: BLE001
            H.log("api_error", path=path, error=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-800:])
            return self._send(200, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def main(argv: list[str]) -> int:
    global H
    data = argv[argv.index("--data") + 1]
    paths = Paths.default(data)
    ensure_state_folders(paths)
    lock_fd = os.open(paths.helper_lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps({"ok": False, "error": "another helper is running"}))
        return 1
    H = Helper(paths)
    from helper import datamode  # noqa: PLC0415  slice 3: copies/ at 0700 and the .partial sweep at every start
    H.log("copies", **datamode.check_copies_mode(paths), **datamode.sweep_partials(paths))
    from helper import edits  # noqa: PLC0415  the edit path and names (plan steps 10, 11)
    edits.install(H, Web)
    from helper import turns  # noqa: PLC0415  slice 2: the hooks and the turn
    turns.install(H, Web)
    from helper import images  # noqa: PLC0415  slice 2: before and after images (plan 2 step 9)
    shots = images.install(H, Web)
    from helper import tile  # noqa: PLC0415  slice 8 step 16: the In the app picture, sharing images.py's latest shot
    tile.install(H, Web, shots)
    from helper import review  # noqa: PLC0415  slice 6: the review record (plan 6 step 2)
    review.install(H, Web)
    from helper import undo  # noqa: PLC0415  slice 6: undo of the last step (plan 6 step 5)
    undo.install(H, Web)
    from helper import done  # noqa: PLC0415  slice 6: Done (plan 6 step 6)
    done.install(H, Web)
    datamode.install(H, Web)  # slice 3: real-data mode and the cloud answer
    from helper import xcode  # noqa: PLC0415  slice 8 step 4: the hero's file line opens Xcode at the line
    xcode.install(H, Web)
    resume_watch(H)
    import signal  # noqa: PLC0415
    signal.signal(signal.SIGTERM, H.shutdown)
    serve_unix(paths.ctl_sock, CtlHandler)
    serve_unix(paths.app_sock, AppHandler)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Web)
    H.port = server.server_address[1]
    paths.helper_state.write_text(json.dumps({"pid": os.getpid(), "port": H.port, "started": H.started}))
    H.log("start", pid=os.getpid(), port=H.port, idleS=IDLE_S)
    threading.Thread(target=H.idle_watch, daemon=True).start()
    threading.Thread(target=H.data_folder_watch, name="data-folder-watch", daemon=True).start()
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
