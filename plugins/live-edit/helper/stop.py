"""The stop sequence (spec 1.7; plan 4 step 1). `/swift-live-edit:stop`, uninstall, the idle exit and the data-folder watch all
call `run`.

Order: a working copy being made is cancelled (the real file is only read) and a safety copy is waited for; the apply queue
writes what it holds; a question only if an edit is still unwritten; the app by its quit event, waited for up to 30 s (G6);
if it is still open, a question in chat, and TERM (never SIGKILL) only on the user's yes (G12, 12 Nov 2026: a large app's own
quit hangs in `stopCapture()` after a Rebuild); a real-data run's record cleared (G10); InjectionNext by pid (only the pinned
copy, rule 22); SourceKit-LSP; the helper last, once the caller has its reply. Nothing that runs with no person to ask (the
idle exit, the data-folder watch) ever forces.
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

DRAIN_S = 10.0  # [mine] how long the queue gets to write what it holds before an unwritten edit is asked about
APP_WAIT_S = float(30.0)  # G6: a large app's measured 20 s after a Rebuild, plus room
BRIDGE_WAIT_S = 10.0  # [mine] a bridge that is reconnecting (a helper restart, a relaunch) gets this long to come back
SETUP_WAIT_S = 900.0  # [mine] a build or a safety copy in progress is waited for, never cut


def unwritten(h) -> list[str]:
    """Panel edits not yet written to the real file: waiting in the queue, or being written now."""
    q = getattr(getattr(h, "edits", None), "queue", None)
    if q is None or not hasattr(q, "cv"):
        return []
    with q.cv:
        files = [p.get("rel") or "a file" for p in q.panels]
        if q.busy and q.busy.get("kind") == "panel":
            files.insert(0, q.busy.get("rel") or "a file")
    return files


def queue_empty(h) -> bool:
    q = getattr(getattr(h, "edits", None), "queue", None)
    if q is None or not hasattr(q, "cv"):
        return True
    with q.cv:
        return not (q.files or q.panels or q.tracked or q.busy)


def drain(h, limit: float | None = None) -> list[str]:
    """Wait up to `limit` (DRAIN_S) for the queue to empty (a Return in flight, a panel edit, a frozen batch). Returns what
    is still unwritten after that."""
    end = time.time() + (DRAIN_S if limit is None else limit)
    while time.time() < end and not queue_empty(h):
        time.sleep(0.05)
    return unwritten(h)


def uncommitted(worktree: Path | None) -> tuple[int, str | None]:
    """Files with uncommitted edits (`git status --porcelain` on the worktree, plan 4 §9 item 15) and the branch."""
    if worktree is None:
        return 0, None
    st = subprocess.run(["/usr/bin/git", "-C", str(worktree), "status", "--porcelain"], capture_output=True, text=True)
    br = subprocess.run(["/usr/bin/git", "-C", str(worktree), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True)
    pre = subprocess.run(["/usr/bin/git", "-C", str(worktree), "rev-parse", "--show-prefix"], capture_output=True, text=True)
    # An untracked `live-edit.json` is the plugin's own config, not an edit (#35 Q6). Other untracked files still count:
    # Claude can create real files. Porcelain paths are from the repo's root, so a project in a subfolder has its config at
    # `<prefix>live-edit.json` (the code review of 9a).
    config = f"?? {pre.stdout.strip() if pre.returncode == 0 else ''}live-edit.json"
    n = len([ln for ln in st.stdout.splitlines() if ln.strip() and ln != config]) if st.returncode == 0 else 0
    return n, (br.stdout.strip() or None) if br.returncode == 0 else None


def stopped_line(n: int, branch: str | None) -> str:
    if not n:
        return "Stopped."
    files = "1 file has" if n == 1 else f"{n} files have"
    return f"Stopped. {files} uncommitted edits on `{branch or 'this branch'}`."


def refused_line(app: str, why: str = "didn't close") -> str:
    if why == "no bridge":
        return (f"{app} isn't answering, so nothing else was stopped. Close it yourself, then run `/swift-live-edit:stop` again.")
    return (f"{app} didn't close within {APP_WAIT_S:.0f} s, so nothing else was stopped. Close it yourself, then run "
            f"`/swift-live-edit:stop` again.")


def force_question(app: str) -> str:
    return (f"{app} didn't close within {APP_WAIT_S:.0f} s. Force it closed? Anything it hasn't saved is lost. "
            "Nothing else was stopped yet.")


def question(files: list[str]) -> str:
    names = ", ".join(f"`{f}`" for f in dict.fromkeys(files))
    return f"An edit to {names} isn't written to the file yet. Stop anyway and lose it?"


def app_name(h) -> str:
    rec = h.app_rec or {}
    if rec.get("appName"):
        return rec["appName"]
    try:
        from . import setup as setup_mod  # noqa: PLC0415
        return setup_mod.context(h.paths, h.worktree).facts.app_name
    except Exception:  # noqa: BLE001
        return "The app"


def cancel_copies(h) -> dict:
    """A working copy being made: its child is killed (it only reads the real file); `make_copy` then removes its partial and
    the setup fails without a launch. A safety copy (`standalone`) is waited for: it is short and the app is closed."""
    from . import datacopy  # noqa: PLC0415
    killed = []
    for pid, info in list(datacopy.ACTIVE.items()):
        if not info.get("standalone"):
            try:
                import os  # noqa: PLC0415
                import signal  # noqa: PLC0415
                os.kill(pid, signal.SIGKILL)
                killed.append({"pid": pid, "partial": Path(info["partial"]).name})
            except ProcessLookupError:
                pass
    end = time.time() + SETUP_WAIT_S
    t = time.time()
    while time.time() < end and (h.setup.get("running") or datacopy.ACTIVE):
        time.sleep(0.1)
    waited = time.time() - t
    return {"copyKilled": killed, "setupWaitS": round(waited, 2)}


FORCE_WAIT_S = 30.0  # [mine] after the user's yes, how long TERM gets before `stop` gives up (never SIGKILL)
QUIT_SENT: dict[int, float] = {}  # pid -> when its quit event was sent: a second `stop` doesn't send it again


def quit_app(h, wait: float | None = None, force: bool = False) -> dict:
    """The quit event through the bridge, then up to `wait` seconds. Never SIGKILL. TERM only with `force`, which the caller
    passes only after the user said yes in chat to the force question (decision G12, 12 Nov 2026; stop line 11): the app may
    show its own dialog, and `stop` waits for it first."""
    from . import appctl  # noqa: PLC0415
    from .datacheck import process_alive  # noqa: PLC0415
    rec = appctl.running(h.paths)
    if rec is None:
        appctl.pid_file(h.paths).unlink(missing_ok=True)
        return {"was": "not running"}
    pid = rec["pid"]
    end = time.time() + (0 if force and pid in QUIT_SENT else BRIDGE_WAIT_S)
    while time.time() < end and not h.app["conn"] and process_alive(pid):
        time.sleep(0.1)
    if not process_alive(pid):
        appctl.pid_file(h.paths).unlink(missing_ok=True)
        return {"was": pid, "how": "gone before the quit event"}
    t = time.time()
    sent_at = QUIT_SENT.get(pid)
    if sent_at is not None and force:
        how = "quit event (sent earlier)"
        t = sent_at
    elif h.app["conn"]:
        how = "quit event"
        try:
            h.quit_app()
        except Exception as e:  # noqa: BLE001 - an app that quits at once may drop the bridge before it answers
            if process_alive(pid):
                h.log("stop_quit_event_unanswered", error=str(e))
    else:
        how = "quit event (Apple event)"
        sent = quit_event_by_pid(pid)
        if sent != "sent" and not force:
            return {"was": pid, "open": True, "why": "no bridge", "appleEvent": sent}
    QUIT_SENT[pid] = QUIT_SENT.get(pid, t)
    end = t + (APP_WAIT_S if wait is None else wait)
    while time.time() < end and process_alive(pid):
        time.sleep(0.05)
    if process_alive(pid) and force:
        import os  # noqa: PLC0415
        import signal  # noqa: PLC0415
        h.log("stop_force_term", pid=pid, afterS=round(time.time() - t, 2))
        os.kill(pid, signal.SIGTERM)  # the user's yes in chat; never SIGKILL
        how = "TERM, after the user's yes"
        end = time.time() + FORCE_WAIT_S
        while time.time() < end and process_alive(pid):
            time.sleep(0.05)
    if process_alive(pid):
        return {"was": pid, "open": True, "why": "didn't close", "waitedS": round(time.time() - t, 2), "forced": force}
    QUIT_SENT.pop(pid, None)
    appctl.pid_file(h.paths).unlink(missing_ok=True)
    return {"was": pid, "how": how, "s": round(time.time() - t, 2)}


JXA_QUIT = ("ObjC.import('AppKit'); var a = $.NSRunningApplication.runningApplicationWithProcessIdentifier({pid}); "
            "a.isNil() ? 'none' : (a.terminate ? 'sent' : 'refused')")


def quit_event_by_pid(pid: int) -> str:
    """The app's quit Apple event, to that one process (`NSRunningApplication.terminate`), for an app whose bridge isn't
    connected. Never a signal; never another process with the same bundle id (rule 22). Returns sent, none or refused."""
    r = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", JXA_QUIT.format(pid=int(pid))], capture_output=True,
                       text=True, timeout=15)
    return r.stdout.strip() or f"error: {r.stderr.strip()[:200]}"


def end_real_data(h, why: str) -> bool:
    if h.worktree is None:
        return False
    from . import datamode  # noqa: PLC0415
    from .paths import clone_id  # noqa: PLC0415
    try:
        return datamode.clear_record(h.paths, clone_id(h.worktree), why)
    except ValueError:
        return False


def stop_lsp(h) -> dict:
    lsp = h.edits.names.lsp if getattr(h, "edits", None) is not None and getattr(h.edits, "names", None) is not None else None
    if lsp is None or lsp.proc.poll() is not None:
        return {"was": "not running"}
    lsp.proc.terminate()
    try:
        lsp.proc.wait(5)
    except Exception:  # noqa: BLE001
        lsp.proc.kill()
    return {"was": lsp.proc.pid}


def run(h, ask: bool = True, why: str = "stop", on_unwritten: str | None = None, exit_helper: bool = True,
        app_wait: float | None = None, force: bool = False, can_ask_force: bool = True) -> dict:
    """The whole sequence. `ask=True`: an unwritten edit returns a question and stops nothing. `on_unwritten="wait"` (the
    idle exit): stop nothing, log it, try again later. Otherwise the edit is given up and the sequence goes on.

    Returns {ok, line, steps, ...}. `ok` is False with `ask` set when it asks, and with `refused` set when the app stayed open.
    The caller sends its reply first; the helper then exits (`exit_helper`) after 0.3 s."""
    steps: list[dict] = []
    t0 = time.time()

    def step(name: str, out: dict) -> None:
        steps.append({"step": name, **out})
        h.log("stop_step", stop=why, step=name, **{k: v for k, v in out.items() if k not in ("files",)})

    with h.lock:
        if getattr(h, "stopping", False):
            return {"ok": False, "error": "already stopping"}
        h.stopping = True
    try:
        step("copies", cancel_copies(h))
        left = drain(h)
        step("queue", {"unwritten": len(left), "files": left})
        if left and (ask or on_unwritten == "wait"):
            h.stopping = False
            if on_unwritten == "wait":
                return {"ok": False, "waiting": True, "files": left, "steps": steps}
            return {"ok": False, "ask": True, "question": question(left), "files": left, "steps": steps}
        name = app_name(h)
        out = quit_app(h, wait=app_wait, force=force)
        step("app", out)
        if out.get("open"):
            h.stopping = False  # the check after launch keeps watching the app that stayed open
            h.log("stop_refused", why=why, appPid=out["was"], reason=out["why"], forced=force)
            if can_ask_force and not force:
                # G12: the user decides in chat; only a yes forces it (TERM, never SIGKILL). No answer: nothing more stops.
                return {"ok": False, "ask": True, "force": True, "question": force_question(name),
                        "line": refused_line(name, out["why"]), "steps": steps}
            return {"ok": False, "refused": True, "line": refused_line(name, out["why"]), "steps": steps}
        if h.app_rec and h.app_rec.get("watch"):
            h.app_rec["watch"].stop()
        step("real data", {"ended": end_real_data(h, why)})
        h.app_rec = None
        from . import injection  # noqa: PLC0415
        try:
            step("injection", injection.stop(h.paths, app_running=False))
        except Exception as e:  # noqa: BLE001
            step("injection", {"error": f"{type(e).__name__}: {e}"})
        step("lsp", stop_lsp(h))
        n, branch = uncommitted(h.worktree)
        line = stopped_line(n, branch)
        h.log("stopped", why=why, s=round(time.time() - t0, 2), uncommitted=n)
        if exit_helper:
            step("helper", {"exiting": True})
            threading.Timer(0.3, h.shutdown).start()
        return {"ok": True, "line": line, "steps": steps, "uncommitted": n, "branch": branch, "s": round(time.time() - t0, 2)}
    except BaseException:
        h.stopping = False
        raise
