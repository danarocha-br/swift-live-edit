"""Claude turns (spec 2.3, 6.9, 9.3; plan 2 steps 1, 4 to 7).

Every slice 2 hook (`hooks/turn.py <event>`) reaches the helper as one `{"type": "hook", ...}` line on ctl.sock. The helper
answers with one line at once: `{"output": <hook output or null>}`. Only a `Stop` of the pinned, served session may first get
`{"wait": true}` and then its answer on a second line (plan 2 rule 7).

Step 1: every hook is logged (field names, `cwd`, `session_id`, which optional fields and environment names were present).
Step 4: the turn. Only the pinned session's hooks move it. While it is open, every change the watcher sees is held: listed, not
regenerated (rule 10). `StopFailure` releases what is held; "Reload now" releases it and the turn stays open.
Step 5: at the pinned session's `Stop` the held files are frozen into one batch and the turn is `closing`. The hook gets
`{"wait": true}`, then its answer when the batch has been applied, or at STOP_ANSWER_S while the batch carries on; a dropped hook
connection counts the same and closes the turn. Changes seen while closing go to a separate list, applied as their own batch
when the turn closes (or held again if it reopens).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from .asks import Asks
from .ledger import Ledger
from .sessions import Sessions

OPTIONAL_FIELDS = ("permission_mode", "last_assistant_message", "stop_hook_active", "source", "error", "transcript_path")

STOP_ANSWER_S = 170.0  # [guess] spec 6.9; hooks.json gives Stop 180 s

# (state, event) -> (next state, actions). Events: the pinned session's hooks, the page's "Reload now", the frozen batch being
# applied (BatchDone), and the Stop hook's connection closing before its answer (Dropped). A pair that is not here changes
# nothing.
TABLE: dict[tuple[str, str], tuple[str, tuple[str, ...]]] = {
    ("closed", "UserPromptSubmit"): ("open", ("open",)),
    ("open", "UserPromptSubmit"): ("open", ()),  # a prompt on an open turn keeps it open
    ("closing", "UserPromptSubmit"): ("open", ("reopen",)),  # the separate list is held again
    ("closed", "Stop"): ("closed", ()),  # nothing open: answered at once
    ("open", "Stop"): ("closing", ("freeze",)),
    ("closing", "Stop"): ("closing", ()),
    ("closed", "StopFailure"): ("closed", ()),
    ("open", "StopFailure"): ("closed", ("release",)),
    ("closed", "ReloadNow"): ("closed", ("release",)),
    ("open", "ReloadNow"): ("open", ("release",)),  # later changes are held again
    ("closing", "ReloadNow"): ("closing", ("release_after",)),  # only the separate list, behind the batch
    ("closing", "BatchDone"): ("closed", ("release_after",)),
    ("closing", "Blocked"): ("open", ("reopen",)),  # a compile error went back to Claude: its extra attempt runs in this turn
    ("open", "Interrupted"): ("closed", ("release",)),  # step 7: status idle for IDLE_S, or the process gone (no Stop fires)
    ("closing", "Dropped"): ("closed", ("release_after",)),  # the batch carries on
}


ATTEMPTS = 1  # extra attempts per turn after a compile error (spec 2.3)
STATUS_POLL_S = 0.25  # spec 6.9
IDLE_S = 2.0  # [guess] spec 6.9
BLOCK_REASON = ("Swift Live Edit: your change didn't compile, so the app still shows the old version. {where}: {message}. Fix it; "
                "this is the one extra attempt for this turn.")  # final (round 2)
SENT_LINE = "Sent Claude's compile error back to it: {where}: {message}. It gets one more try."  # final (round 2)
REJECTED_LINE = "Claude's change didn't compile and its extra attempt is used, so it isn't in the app: {where}: {message}"  # final (round 2)
UNEXPLAINED_LINE = "Claude's change to {file} didn't reload, and the compiler gave no message that points to a line."  # final (round 2), §8.2
ERROR_LINE = re.compile(r"^(?P<file>[^:]+\.swift):(?P<line>\d+):(?:\d+:)? error: (?P<message>.+)$")


class TurnMachine:
    def __init__(self):
        self.state = "closed"
        self.since = time.time()
        self.opened_at: float | None = None
        self.turns = 0
        self.attempts_left = ATTEMPTS

    def on(self, event: str) -> tuple[str, str, tuple[str, ...]]:
        """Returns (from, to, actions)."""
        before = self.state
        to, actions = TABLE.get((before, event), (before, ()))
        if to != before:
            self.state, self.since = to, time.time()
            if to == "open" and before == "closed":
                self.opened_at = self.since
                self.turns += 1
                self.attempts_left = ATTEMPTS
        return before, to, actions


class Turns:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.Lock()
        self.log_ready = False
        self.sessions = Sessions(helper, self.tlog)
        self.machine = TurnMachine()
        self.mlock = threading.Lock()
        self.status_dir = Path.home() / ".claude" / "sessions"  # tests point it elsewhere
        self.signal = {"state": "not read", "status": None, "since": None}
        self._idle_since: float | None = None
        self._turn_seen: int | None = None
        self._seen_working = False
        self._last_logged = None
        self.asks = Asks(helper, self)
        self.last_record: dict | None = None  # the batch the last Stop froze
        self._stop_data: dict = {}

    # MARK: the turn log (no token, no request text past 80 characters)

    def tlog(self, event: str, **kw) -> None:
        path = self.h.paths.turns_log
        with self.lock:
            if not self.log_ready:
                if not path.exists():
                    Ledger(self.h.paths).record("file", path, "slice 2 turn log")
                self.log_ready = True
            kw.update(event=event, t=round(time.time(), 3))
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, (json.dumps(kw, default=str) + "\n").encode())
            finally:
                os.close(fd)

    # MARK: served?

    def served(self, cwd: str | None) -> bool:
        wt = self.h.worktree
        if not cwd or wt is None:
            return False
        real, root = os.path.realpath(cwd), os.path.realpath(wt)
        return real == root or real.startswith(root + os.sep)

    # MARK: one hook

    def on_hook(self, msg: dict, wfile, conn=None) -> None:
        t0 = time.time()
        event = str(msg.get("event") or "?")
        data = msg.get("input") if isinstance(msg.get("input"), dict) else {}
        served = self.served(data.get("cwd"))
        row = {
            "hook": event, "cwd": data.get("cwd"), "served": served, "session": data.get("session_id"),
            "fields": sorted(data), "present": {k: k in data for k in OPTIONAL_FIELDS},
            "permissionMode": data.get("permission_mode"), "stopHookActive": data.get("stop_hook_active"),
            "envNames": sorted(k for k, v in (msg.get("envNames") or {}).items() if v),
            "handoverNames": sorted(msg.get("handover") or {}), "hookArgs": msg.get("hookArgs"),
            "python": msg.get("python"), "hookPid": msg.get("hookPid"), "hookPpid": msg.get("hookPpid"),
        }
        if "last_assistant_message" in data:
            text = str(data.get("last_assistant_message") or "")
            row["lastMessage"] = {"length": data.get("last_assistant_message_length", len(text)),
                                  "endsWith": text.rstrip()[-1:]}
        if event == "UserPromptSubmit":
            row["promptLength"] = data.get("prompt_length", len(str(data.get("prompt") or "")))
        if served and event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"):
            self.sessions.handover(data.get("session_id"), msg.get("handover"), data.get("cwd"), data.get("permission_mode"),
                                   via=event)
        pinned = served and data.get("session_id") and data.get("session_id") == self.sessions.pinned
        row["pinned"] = bool(pinned)
        record = None
        output = None
        if served and event == "SessionStart":
            output = self.asks.session_start_output()  # the plugin text (spec 6.9)
        if pinned and event == "UserPromptSubmit":
            self.asks.on_prompt(data)
            output = self.asks.prompt_output(data)
        if pinned and event in ("UserPromptSubmit", "Stop", "StopFailure"):
            self._stop_data = data if event == "Stop" else {}
            row["turn"] = self.step(event)
            record = row["turn"].pop("record", None)
        row["output"] = sorted(output["hookSpecificOutput"]) if output else None
        if record is None:
            self.reply(wfile, {"output": output})
            row["answerMs"] = round((time.time() - t0) * 1000, 2)
            self.tlog("hook", **row)
            return
        self.tlog("hook", **row)
        self.stop_wait(record, data, wfile, conn, t0)

    # MARK: the turn

    def step(self, event: str) -> dict:
        q = self.h.edits.queue
        record = None
        if event in ("Stop", "ReloadNow") and self.machine.state in ("open", "closing"):
            look = getattr(self.h.edits, "look_now", None)
            if look is not None:
                look()  # what Claude wrote just before stopping, new files included, is in the batch
        with self.mlock:
            before, to, actions = self.machine.on(event)
            released = []
            if "release" in actions:
                released = q.release(event)
            if "release_after" in actions:
                released = q.release_after(event)
            if "reopen" in actions:
                released = []
                self.tlog("reopened", heldAgain=q.reopen())
            if "freeze" in actions:
                record = q.freeze("Stop")
                self.last_record = record
                self.asks.on_stop(self._stop_data, record["files"] if record else None)
                if record is None:  # nothing held: nothing to wait for
                    before2, to, actions2 = self.machine.on("BatchDone")
                    released = q.release_after("BatchDone")
        if before != to or actions:
            self.tlog("turn", by=event, before=before, to=to, actions=list(actions), released=released,
                      frozen=record["files"] if record else None)
        if to == "closed" and before != "closed":
            self.asks.on_closed(self.last_record if before == "closing" else None, event)
        out = {"from": before, "to": to, "released": released}
        if record is not None:
            out["record"] = record
        return out

    def batch_done(self, record: dict) -> None:
        """The queue's worker applied a frozen batch (it may be answered already, at 170 s, or dropped). Runs before the
        waiting Stop wakes, so a compile error can still become its answer."""
        with record["lock"]:
            failure = failure_of(record.get("row") or {}, self.h)
            record["failure"] = failure
            if self.machine.state != "closing":
                return
            if failure and failure["toClaude"] and not record.get("answered") and self.machine.attempts_left > 0:
                self.machine.attempts_left -= 1
                record["block"] = BLOCK_REASON.format(where=failure["where"], message=failure["message"])
                self.panel_line(SENT_LINE.format(where=failure["where"], message=failure["message"]), ok=False)
                self.step("Blocked")
                return
            if failure:
                text = (REJECTED_LINE.format(where=failure["where"], message=failure["message"]) if failure["toClaude"]
                        else failure["panel"])
                self.panel_line(text, ok=False, notice="rejected")
            self.step("BatchDone")

    def panel_line(self, text: str, ok: bool, notice: str | None = None) -> None:
        self.h.edits.lines.append({"text": text, "ok": ok, "at": time.time()})
        routes = getattr(self.h.edits, "routes", None)
        if notice and routes is not None:
            routes.notices.add(notice, text)

    # MARK: the Stop wait

    def stop_wait(self, record: dict, data: dict, wfile, conn, t0: float) -> None:
        self.before_image(record)
        self.reply(wfile, {"wait": True})
        why = "batch done"
        while not record["event"].wait(0.25):
            gone = time.time() - t0 >= STOP_ANSWER_S or (conn is not None and _closed(conn))
            if gone:
                with record["lock"]:
                    if record["event"].is_set():  # the batch ended just now: answer it normally
                        break
                    record["answered"] = True  # later errors go to the panel only
                    why = "170 s" if time.time() - t0 >= STOP_ANSWER_S else "dropped"
                break
        answer = None  # "let Claude stop"
        if record.get("block"):
            answer = {"decision": "block", "reason": record["block"]}
            why = "blocked"
        if why != "dropped":
            try:
                self.reply(wfile, {"output": answer})
            except OSError:
                why = "dropped"
        if why == "dropped":
            self.step("Dropped")
        row = record.get("row") or {}
        failure = record.get("failure")
        self.tlog("stop_answer", why=why, releaseToAnswerS=round(time.time() - record["at"], 2), files=record["files"],
                  failure={k: failure.get(k) for k in ("where", "message", "toClaude", "kind")} if failure else None,
                  attemptsLeft=self.machine.attempts_left,
                  route=row.get("route"), result=row.get("result"), reset=row.get("reset"),
                  reloads=[{k: r.get(k) for k in ("file", "result", "ms", "nudges", "injectedAt")} for r in row.get("reloads", [])],
                  applyDelayS=record.get("applyDelayS"), stopHookActive=data.get("stop_hook_active"),
                  load=round(os.getloadavg()[0], 1))

    # MARK: the status signal (step 7): an interrupted turn fires no Stop

    def read_status(self) -> dict:
        """The pinned session's own status file, `~/.claude/sessions/<CLAUDE_PID>.json` (never the `.key` beside it), used
        only if its `sessionId` is the pinned id. Internal and undocumented (spec 2.9): every way it can fail is reported."""
        row = self.sessions.pinned_row()
        if row is None or not row.get("pid"):
            return {"state": "no pid", "status": None}
        pid = row["pid"]
        alive = _alive(pid)
        try:
            data = json.loads((self.status_dir / f"{pid}.json").read_text())
        except FileNotFoundError:
            return {"state": "gone" if not alive else "no file", "status": None, "pid": pid, "alive": alive}
        except (OSError, ValueError):
            return {"state": "unreadable", "status": None, "pid": pid, "alive": alive}
        if data.get("sessionId") != row["session"]:
            return {"state": "other session", "status": None, "pid": pid, "alive": alive}
        return {"state": "ok" if alive else "gone", "status": data.get("status"), "waitingFor": data.get("waitingFor"),
                "statusUpdatedAt": data.get("statusUpdatedAt"), "pid": pid, "alive": alive}

    def status_tick(self, now: float | None = None) -> str | None:
        """One read while the turn is open (never while closing). Returns the event it fired, if any."""
        now = time.time() if now is None else now
        if self.machine.state != "open":
            self._idle_since = None
            self._turn_seen = None
            return None
        if self._turn_seen != self.machine.turns:  # a new turn: idle counts only once it has been seen working [mine]
            self._turn_seen, self._seen_working = self.machine.turns, False
        s = self.read_status()
        key = (s["state"], s.get("status"), s.get("waitingFor"))
        if key != self._last_logged:
            self._last_logged = key
            self.tlog("status", **s)
        self.signal = {**s, "since": now}
        if s["state"] == "gone":
            self._idle_since = None
            return self.interrupted("process gone", s)
        if s.get("status") and s.get("status") != "idle":
            self._seen_working = True
        if s.get("status") == "idle" and self._seen_working:  # `waiting` (a question, a permission dialog) counts as open
            if self._idle_since is None:
                self._idle_since = now
            elif now - self._idle_since >= IDLE_S:
                self._idle_since = None
                return self.interrupted(f"idle for {IDLE_S:.0f} s", s)
        else:
            self._idle_since = None
        return None

    def interrupted(self, why: str, s: dict) -> str:
        r = self.step("Interrupted")
        self.tlog("interrupted", why=why, released=r["released"], statusUpdatedAt=s.get("statusUpdatedAt"))
        return "Interrupted"

    def status_loop(self) -> None:
        while True:
            time.sleep(STATUS_POLL_S)
            try:
                self.status_tick()
            except Exception as e:  # noqa: BLE001
                self.h.log("status_read_error", error=f"{type(e).__name__}: {e}")
                time.sleep(2)

    def before_image(self, record: dict) -> None:
        """Step 9 takes the before-image here, just before the batch applies (a stub until then)."""

    def hold_mode(self) -> str | None:
        return {"open": "held", "closing": "after"}.get(self.machine.state)

    def reload_now(self, _data: dict | None = None) -> dict:
        r = self.step("ReloadNow")
        return {"ok": True, "released": r["released"]}

    def status(self) -> dict:
        q = self.h.edits.queue.status()
        return {"state": self.machine.state, "since": self.machine.since, "held": q["held"], "after": q["after"],
                "frozen": q["frozen"], "applying": q["applying"],
                "signal": self.signal.get("state") if self.machine.state == "open" else None}

    @staticmethod
    def reply(wfile, obj: dict) -> None:
        wfile.write((json.dumps(obj) + "\n").encode())
        wfile.flush()


def failure_of(row: dict, helper) -> dict | None:
    """The first reload of a batch that failed, as Claude should hear it (spec 8.6): the real file's own compiler message
    (the re-check on the real file); a copy message mapped to the real path when there is no stored command; or None when the
    failure is not Claude's to fix (a stale module goes to the Rebuild line, a crash or relaunch to the panel)."""
    for r in row.get("reloads", []):
        if r.get("result") == "injected":
            continue
        rel = r.get("file", "?")
        if r.get("result") != "error":
            return {"toClaude": False, "kind": r.get("result"), "where": rel, "message": r.get("result"),
                    "panel": f"Claude's change to {rel} didn't reload: {r.get('result')}"}
        lines = [l for l in (r.get("cleanErrors") or []) if ERROR_LINE.match(l)]
        kind = "real-file"
        if not lines:
            copy_prefix = None
            try:
                copy_prefix = str(helper.edits.ctx().copy) + "/"
            except Exception:  # noqa: BLE001
                pass
            mapped = [l.replace(copy_prefix, "") if copy_prefix else l for l in (r.get("errors") or [])]
            lines = [l for l in mapped if ERROR_LINE.match(l)]
            kind = "copy-mapped"
        if not lines:
            return {"toClaude": False, "kind": "compiler-unexplained", "where": rel, "message": "",
                    "panel": UNEXPLAINED_LINE.format(file=rel)}
        m = ERROR_LINE.match(lines[0])
        return {"toClaude": True, "kind": kind, "where": f"{m['file']}:{m['line']}", "message": m["message"].strip(),
                "file": m["file"]}
    return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _closed(conn) -> bool:
    """The hook's end of the connection is gone (it never sends more after its one line)."""
    import select  # noqa: PLC0415
    import socket  # noqa: PLC0415
    try:
        readable, _, _ = select.select([conn], [], [], 0)
        return bool(readable) and conn.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


def install(helper, web) -> None:
    turns = Turns(helper)
    helper.turns = turns
    helper.ctl_routes["hook"] = turns.on_hook
    helper.carrier = turns.sessions.carry
    threading.Thread(target=turns.status_loop, name="status-read", daemon=True).start()
    helper.edits.queue.hold_mode = turns.hold_mode
    helper.edits.queue.on_batch_done = turns.batch_done
    web.routes["/api/reload-now"] = turns.reload_now
    web.routes["/api/ask"] = turns.asks.ask
    web.routes["/api/selected"] = turns.asks.selected
    original_status = helper.status

    def status():
        s = original_status()
        s["session"] = turns.sessions.line()
        s["turn"] = turns.status()
        s["ask"] = turns.asks.view()
        return s

    helper.status = status
