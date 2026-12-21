"""Launching and stopping the app (spec 3.2 step 9, 1.7). Only processes this helper started, by pid.

The product passes no launch arguments. Everything the runtime needs reaches it as plugin-owned environment variables.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path

from .paths import Paths

# Only these reach the app from the helper's own environment; everything else is set here.
PASSED = ("PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "SHELL", "__CF_USER_TEXT_ENCODING")


def pid_file(paths: Paths) -> Path:
    return paths.run_dir / "app.json"


# By pid file: an app whose file couldn't be written and that TERM didn't close. This helper still knows it, so its
# real-data record isn't cleared under it.
_unfiled: dict[Path, tuple[subprocess.Popen, dict]] = {}


def running(paths: Paths) -> dict | None:
    """The app this helper launched, if it is still alive and is still that binary."""
    try:
        rec = json.loads(pid_file(paths).read_text())
    except (FileNotFoundError, ValueError):
        child, rec = _unfiled.get(pid_file(paths), (None, None))
        return rec if child is not None and child.poll() is None else None
    if not _alive(rec["pid"]) or rec["executable"] not in _command(rec["pid"]):
        return None
    return rec


def _alive(pid: int) -> bool:
    from .datacheck import process_alive  # noqa: PLC0415
    return process_alive(pid)


def _command(pid: int) -> str:
    return subprocess.run(["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()


def launch(paths: Paths, executable: Path, env_extra: dict[str, str], log: Path, args: list[str] | None = None) -> dict:
    env = {k: os.environ[k] for k in PASSED if k in os.environ}
    env.update(env_extra)
    env["NSUnbufferedIO"] = "YES"
    log.parent.mkdir(parents=True, exist_ok=True)
    out = open(log, "a")
    started = time.time()
    p = subprocess.Popen([str(executable), *(args or [])], stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         env=env, start_new_session=True)
    rec = {"pid": p.pid, "executable": str(executable), "log": str(log), "started": started, "args": args or []}
    tmp = pid_file(paths).with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(rec))
        os.replace(tmp, pid_file(paths))
    except OSError:
        # An app the helper couldn't find again is not left running, on a copy (unwatched) or on real data. It's
        # the helper's own child, started this instant, so TERM loses nothing the user did.
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            _unfiled[pid_file(paths)] = (p, rec)
        raise
    rec["process"] = p
    return rec


def stop(paths: Paths, quit_event=None, limit: float = 20.0, term: bool = True) -> dict:
    """The quit event first (through the bridge, when one is given), then TERM after `limit` seconds. Never another app.
    An app may defer its own termination (a large app stops its capture first; seen over 10 s).

    With `term=False`, never TERM: setup's step 2 hands an app still open after `limit` seconds back as `{"open": True}`, so
    the user decides (slice 10 step 14). It quits as `stop` does: the bridge's quit event, else the quit Apple event to that
    one process, then the wait."""
    rec = running(paths)
    if rec is None:
        return {"was": "not running"}
    pid = rec["pid"]
    if not term:
        return _quit_and_wait(paths, pid, quit_event, limit)
    how = "TERM"
    if quit_event is not None:
        try:
            quit_event()
            how = "quit event"
        except Exception:  # noqa: BLE001 - fall back to TERM below
            pass
    if how == "TERM":
        os.kill(pid, signal.SIGTERM)
    end = time.time() + limit
    while time.time() < end and _alive(pid):
        time.sleep(0.05)
    if _alive(pid) and how == "quit event":
        os.kill(pid, signal.SIGTERM)
        how = f"TERM after {limit:.0f} s"
        end = time.time() + limit
        while time.time() < end and _alive(pid):
            time.sleep(0.05)
    if _alive(pid):
        raise RuntimeError(f"the app {pid} didn't stop")
    pid_file(paths).unlink(missing_ok=True)
    return {"was": pid, "how": how}


def _quit_and_wait(paths: Paths, pid: int, quit_event, limit: float) -> dict:
    t = time.time()
    if quit_event is not None:
        how = "quit event"
        try:
            quit_event()
        except Exception:  # noqa: BLE001 - an app that quits at once may drop the bridge before it answers: wait anyway
            pass
    else:
        from .stop import quit_event_by_pid  # noqa: PLC0415
        how = "quit event (Apple event)"
        sent = quit_event_by_pid(pid)
        if sent != "sent":
            return {"was": pid, "open": True, "how": how, "appleEvent": sent, "waitedS": 0.0}
    end = t + limit
    while time.time() < end and _alive(pid):
        time.sleep(0.05)
    if _alive(pid):
        return {"was": pid, "open": True, "how": how, "waitedS": round(time.time() - t, 2)}
    pid_file(paths).unlink(missing_ok=True)
    return {"was": pid, "how": how}

