"""InjectionNext in setup (spec 3.2 steps 3, 4, 10 to 12; 3.4; plan step 7).

Workarounds kept for the pin's open issues (D4): issue 177, "Bad accept" leaves nothing listening on 8887 → wait for a
listener owned by our pid and start again; issue 176, the first save after a connection is dropped → prime by rewriting
the command log twice. The build is trusted only after one edit reaches the screen (the proof).
"""
from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from . import pins
from .ledger import Ledger
from .paths import Paths

SOCK = Path("/tmp/InjectionNext-control.sock")
FILELISTS = Path("/tmp/InjectionLite_filelists")
PORT = 8887


def cache_plist(app_name: str) -> Path:
    return Path(f"/tmp/InjectionNext_{app_name}_MacOSX_builds.plist")


def pid_file(paths: Paths) -> Path:
    return paths.run_dir / "injection.json"


def _alive(pid: int | None) -> bool:
    from .datacheck import process_alive  # noqa: PLC0415
    return process_alive(pid)


def _text(path: Path, offset: int = 0) -> str:
    try:
        with open(path, errors="ignore") as f:
            f.seek(offset)
            return f.read()
    except FileNotFoundError:
        return ""


def _bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def wait(cond, limit: float, every: float = 0.05):
    """Every wait has a failsafe; returns the seconds it took, or None."""
    t = time.time()
    while time.time() - t < limit:
        if cond():
            return time.time() - t
        time.sleep(every)
    return None


def ours(paths: Paths) -> int | None:
    try:
        rec = json.loads(pid_file(paths).read_text())
    except (FileNotFoundError, ValueError):
        return None
    pid = rec.get("pid")
    if not _alive(pid):
        return None
    cmd = subprocess.run(["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    return pid if str(pins.app_path(paths)) in cmd else None


def started_with(paths: Paths, log: Path) -> bool:
    """Whether the InjectionNext on record was started with this log, which is its worktree's own. One started for another
    worktree can't serve this one: when this worktree's app connects, it replays the saves in the other worktree's copy and
    loads those files into the app."""
    try:
        return json.loads(pid_file(paths).read_text()).get("log") == str(log)
    except (FileNotFoundError, ValueError):
        return False


def stop(paths: Paths, app_running: bool) -> dict:
    """Only ours, by pid, and only with the app stopped (it loops on "Bad accept" otherwise)."""
    if app_running:
        raise RuntimeError("InjectionNext is only stopped with the app stopped")
    pid = ours(paths)
    if pid is None:
        pid_file(paths).unlink(missing_ok=True)
        return {"was": "not running"}
    os.kill(pid, signal.SIGTERM)
    if wait(lambda: not _alive(pid), 10) is None:
        raise RuntimeError(f"InjectionNext {pid} didn't stop")
    pid_file(paths).unlink(missing_ok=True)
    return {"was": pid}


def defaults(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/defaults", *args], capture_output=True, text=True)


def clear_stale(paths: Paths, app_name: str, command_logs: Path, ledger: Ledger | None = None) -> dict:
    """Everything InjectionNext keeps between runs that can point at another build, branch or copy."""
    ledger = ledger or Ledger(paths)
    if ours(paths):
        raise RuntimeError("clear stale state with InjectionNext stopped")
    pins.backup_defaults(paths, ledger)  # before the first write to the domain (spec 3.6)
    found = {k: defaults("read", pins.DOMAIN, k).stdout.strip() or None for k in (LOGS_KEY, "appObjectBase")}
    for k in found:
        defaults("delete", pins.DOMAIN, k)
    defaults("write", pins.DOMAIN, "mcpServer", "-bool", "YES")
    # Its log path starts in the helper's own command log (a different file name from the one prime rewrites).
    defaults("write", pins.DOMAIN, LOGS_KEY, str(command_logs / "start.xcactivitylog"))
    removed = []
    for p in (cache_plist(app_name), SOCK):
        if p.exists():
            ledger.forget(p, "stale InjectionNext state cleared before its start")
            p.unlink()
            removed.append(str(p))
    if FILELISTS.exists() or FILELISTS.is_symlink():
        ledger.forget(FILELISTS, "stale InjectionNext state cleared before its start")
    subprocess.run(["/bin/rm", "-rf", str(FILELISTS)])
    # Recorded again before InjectionNext's start makes them again (ledger first, 3.8).
    remember_tmp(app_name, ledger)
    return {"found": found, "removed": removed}


def remember_tmp(app_name: str, ledger: Ledger) -> None:
    """Records InjectionNext's socket, cache plist and file lists in the ledger, each only when it isn't live already."""
    for p in (SOCK, cache_plist(app_name), FILELISTS):
        ledger.remember("tmp", p, "InjectionNext's own /tmp state")


def listening(pid: int) -> bool:
    out = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{PORT}", "-sTCP:LISTEN"],
                         capture_output=True, text=True).stdout
    return "LISTEN" in out


def port_free() -> bool:
    """Whether a new listener could bind 8887 now: tried here, without SO_REUSEADDR, and closed at once."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PORT))
        return True
    except OSError:
        return False
    finally:
        s.close()


def wait_port_free(limit: float = 60.0) -> float | None:
    """Slice 7 step 13: an InjectionNext stopped while an app that crashed still held its connection can leave 8887
    closing, and a new one can't listen there until it clears (every try then fails as issue 177 does). Seconds waited,
    or None after `limit`."""
    got = wait(port_free, limit, every=0.5)
    return None if got is None else round(got, 1)


def start(paths: Paths, log: Path, app_running: bool) -> dict:
    """Wait for the control socket and a listener on 8887 owned by this pid, with no "Bad accept" for a second; else stop
    it (the app is stopped) and start again, three times at most (issue 177)."""
    if app_running:
        raise RuntimeError("InjectionNext is only started with the app stopped")
    if ours(paths):
        return {"already": ours(paths)}
    others = [p for p in pins.running_injection(paths) if not p["ours"]]
    if others:
        raise RuntimeError(f"another InjectionNext is running (pid {others[0]['pid']}); quit it first")
    ledger = Ledger(paths)
    exe = pins.app_path(paths) / "Contents" / "MacOS" / "InjectionNext"
    log.parent.mkdir(parents=True, exist_ok=True)
    tries = []
    for _ in range(3):
        freed = wait_port_free()
        off = _size(log)
        p = subprocess.Popen([str(exe)], stdout=open(log, "a"), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             start_new_session=True)
        pid_file(paths).write_text(json.dumps({"pid": p.pid, "log": str(log)}))
        sock = wait(lambda: SOCK.exists(), 30)
        lis = wait(lambda: listening(p.pid), 10, every=0.1)
        time.sleep(1.0)
        bad = re.findall(r"Bad accept[^\n]*|would not listen[^\n]*", _text(log, off))
        tries.append({"pid": p.pid, "portFreeS": freed, "socketS": None if sock is None else round(sock, 2),
                      "listenS": None if lis is None else round(lis, 2), "badCount": len(bad)})
        if sock is not None and lis is not None and not bad and listening(p.pid):
            return {"pid": p.pid, "attempts": tries}
        os.kill(p.pid, signal.SIGTERM)
        wait(lambda: not _alive(p.pid), 10)
        pid_file(paths).unlink(missing_ok=True)
        if SOCK.exists():
            ledger.forget(SOCK, "InjectionNext came up without a working server; its socket cleared before the next try")
            SOCK.unlink()
            ledger.remember("tmp", SOCK, "InjectionNext's own /tmp state")
        time.sleep(2.0)
    raise RuntimeError("InjectionNext never came up with a working server: " + json.dumps(tries))


def launch_env(paths: Paths, copy: Path, probe: Path) -> dict[str, str]:
    return {
        "LIVE_EDIT_INJECTION_BUNDLE": str(pins.app_path(paths) / "Contents" / "Resources" / "macOSInjection.bundle"),
        "INJECTION_PROJECT_ROOT": str(copy),
        "LIVE_EDIT_PROBE": str(probe),
    }


def wait_connected(app_log: Path, in_log: Path, in_off: int, pid: int) -> dict:
    took = wait(lambda: "Xcode path:" in _text(app_log) or "running standalone" in _text(app_log) or not _alive(pid), 60)
    if took is None or not _alive(pid) or "running standalone" in _text(app_log):
        raise RuntimeError("the app never connected to InjectionNext: " + _text(app_log)[-300:])
    # The server restarts its watcher right after sending the Xcode path.
    w = wait(lambda: re.search(r"Watching directory|Auto-watching project", _text(in_log, in_off)), 15)
    return {"connectS": round(took, 2), "watcherLineS": None if w is None else round(w, 2)}


PRIME_ROUNDS = 4
ROUND_S = 5.0  # each round's wait for the log path
CONTROL_EVERY_S = 0.5  # how often a round asks the control socket, between reads of the file


def control_logs(since: float, timeout: float = 2.0) -> list[str] | None:
    """InjectionNext's own in-memory copy of what it printed since `since` (epoch seconds), from its control socket's
    `get_logs`. The socket is there because setup turns `mcpServer` on (`clear_stale`). None when it doesn't answer.

    Slice 9 step 12: InjectionNext passes its stdout on to its log file through a duplicate of the file's descriptor, and
    sometimes that duplicate is closed during its start and the number taken by another socket. Its `print` lines then
    never reach the file (its NSLog lines still do), but they are still in this copy."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    buf = b""
    try:
        s.connect(str(SOCK))
        s.sendall((json.dumps({"action": "get_logs", "since": since, "limit": 500}) + "\n").encode())
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    except OSError:
        return None
    finally:
        s.close()
    try:
        reply = json.loads(buf or b"{}")
    except ValueError:
        return None
    logs = (reply.get("data") or {}).get("logs") if isinstance(reply, dict) else None
    if not isinstance(logs, list):
        return None
    return [str(e.get("message", "")) for e in logs if isinstance(e, dict)]


DERIVED = re.compile(r"Setting derivedLog: (\S+)")


LOGS_KEY = "HotReloadingBuildLogsDir"  # InjectionNext's FileWatcher keeps its log path here


def saved_log_path() -> str | None:
    """The log path InjectionNext saved last. Its FileWatcher writes `derivedLog` to this key in the same `didSet` that
    prints "Setting derivedLog", and through no descriptor of its own (slice 9 step 16).

    At its start InjectionNext sometimes loses what it prints: not only the copy to its log file (step 12) but the copy
    to its memory too, while its NSLog lines and its watcher still work (3 of the 21 starts of InjectionNext alone where its watch began).
    clear_stale writes `start.xcactivitylog` here before its start; on a relaunch, or a setup that isn't stale, the prime
    writes it back itself, so the command log here is this prime's doing."""
    return defaults("read", pins.DOMAIN, LOGS_KEY).stdout.strip() or None


def save_log_path(path: str) -> None:
    defaults("write", pins.DOMAIN, LOGS_KEY, path)


def prime(commands, in_log: Path) -> dict:
    """InjectionNext's FileWatcher swallows the first event after (re)starting (issue 176). Spend it on our own command log,
    then rewrite it again live, so the log path ends on the command log.

    Its "Setting derivedLog" line is looked for in its log file and in its in-memory log (`control_logs`): the file alone
    misses it whenever InjectionNext's stdout copy to the file was lost at its start (slice 9 step 12). The path it saves
    is read too (`saved_log_path`): when its stdout itself was lost, the line reaches neither (slice 9 step 16)."""
    off = _size(in_log)
    since = time.time()
    target = str(commands.log_file)
    # A relaunch, or a setup that isn't stale, keeps InjectionNext and so the path the last prime saved: put back what
    # clear_stale writes, so only this prime's event can name the command log there (0.13.1's code review).
    reset = saved_log_path() == target
    if reset:
        save_log_path(str(commands.log_file.with_name("start.xcactivitylog")))
    time.sleep(0.4)
    out = commands.write()
    time.sleep(1.0)
    commands.write()
    seen = {"log": None, "memory": None, "saved": None, "asked": 0.0, "where": None}

    def found() -> bool:
        seen["log"] = (DERIVED.findall(_text(in_log, off)) or [seen["log"]])[-1]
        if time.time() - seen["asked"] >= CONTROL_EVERY_S and seen["log"] != target:
            seen["asked"] = time.time()
            got = [m.group(1) for line in (control_logs(since) or []) for m in [DERIVED.search(line)] if m]
            seen["memory"] = got[-1] if got else seen["memory"]
            seen["saved"] = saved_log_path()
        seen["where"] = next((k for k in ("log", "memory", "saved") if seen[k] == target), None)
        return seen["where"] is not None

    t0 = time.time()
    rounds = 1
    took = wait(found, ROUND_S)
    # Plan 4 step 10: under load InjectionNext can start watching several seconds after it connects (Maccy, load 20: 7 s),
    # so both writes land before it watches. Write again and keep waiting, a few rounds [mine].
    while took is None and rounds < PRIME_ROUNDS:
        rounds += 1
        commands.write()
        took = wait(found, ROUND_S)
    if took is None:
        raise RuntimeError(f"InjectionNext's log path isn't the command log after priming: {seen['log']}")
    return {"logPathS": round(time.time() - t0, 2), "rounds": rounds, "seenIn": seen["where"], "savedReset": reset, **out}


# The two lines that say which file InjectionNext failed on, by its whole path. "Injection failed" and "Injection could not
# load" name no file, and "dlopen failed" names the library it made. A compiler's ": error:" line names the file the error is
# in, which needn't be the one being reloaded, so it isn't told apart: an outside file InjectionNext has a command for and
# can't compile still counts.
NO_COMMAND = re.compile(r"Could not locate command for (/.*?)\. Try editing a file")
NO_LOG_LINE = re.compile(r'Log scanning failed: .*" (?:-primary-file|-c) (/.*?) "')
LOCATE, SCAN = b"Could not locate", b"Log scanning failed"  # how those two begin
CUT_LINE_S = 0.1  # how long the end of a line the app is still writing may take


def _outside(path: str, copy: Path) -> bool:
    """`path` is clearly not in the tagged copy: no folder above it is the copy, as written or once its symlinks are
    followed. Folders are compared as the disk knows them (InjectionNext names real paths). When the copy can't be read,
    nothing is outside."""
    try:
        here = os.stat(copy)
    except OSError:
        return False
    for folder in {*Path(path).parents, *Path(os.path.realpath(path)).parents}:
        try:
            if os.path.samestat(os.stat(folder), here):
                return False
        except OSError:
            continue  # gone since: the folders above it still say
    return True


def own_log(app_log: Path, off: int, copy: Path) -> str:
    """What the app's log got after byte `off`, without InjectionNext's failures on files outside the tagged copy.

    It watches all of `~/Library/Developer`, so it also tries the Swift files other programs save there. For one it has no
    compile command for, it writes "Log scanning failed" and "Could not locate command", which name the file, then
    "Injection failed", which names none. It compiles one file at a time, so that last line belongs to the attempt before
    it: it goes with an outside file's lines unless another attempt began in between. Any other line stays, so a failure
    that can't be told to be another file's still counts."""
    data = _bytes(app_log)
    if any(name in data[data.rfind(b"\n") + 1:] for name in (LOCATE, SCAN)):  # its path may not be all there yet
        time.sleep(CUT_LINE_S)
        data = _bytes(app_log)
    # Read from the last named file before `off`: `off` can fall between its line and its "Injection failed".
    line_end = data.find(b"\n", off)
    named = data.rfind(LOCATE, 0, len(data) if line_end < 0 else line_end)
    at = data.rfind(b"\n", 0, off if named < 0 else min(named, off)) + 1
    kept, theirs = [], False  # `theirs`: the next "Injection failed" ends an outside file's attempt
    for raw in data[at:].split(b"\n"):
        line = raw.decode(errors="ignore")
        m = NO_COMMAND.search(line) or NO_LOG_LINE.search(line)
        if m:
            drop = theirs = _outside(re.sub(r"\\+(.)", r"\1", m.group(1)), copy)  # the scan's path is escaped for the shell
        else:
            drop = theirs and "Injection failed" in line
            if drop or "Recompiling" in line or "Could not locate" in line:
                theirs = False
        if not drop and at + len(raw) >= off:
            kept.append(raw[max(0, off - at):].decode(errors="ignore"))
        at += len(raw) + 1
    return "\n".join(kept)


def outcome(app_log: Path, off: int, copy: Path) -> dict:
    t = own_log(app_log, off, copy)
    m = re.findall(r"Rebound (\d+) symbols", t)
    errors = [l.strip()[:200] for l in t.split("\n")
              if re.search(r"error:|Could not locate|symbol not found|No symbols replaced|Logs dir not|failed", l)][:4]
    return {"rebound": int(m[-1]) if m else None, "errors": errors}


NUDGE_AFTER_S = 3.0


def nudge(copy_file: Path, app_log: Path, off: int, tries: int = 2, give_way: Callable[[], bool] | None = None) -> dict:
    """InjectionNext sometimes drops a save outright: no "Recompiling" line follows it (seen in plan step 7 on about every
    second relaunch, for a save made right after the same file's last reload). When no "Recompiling" appears within 3 s, the
    copy file is saved again with a comment line at its end (no line moves) and the wait starts over. Returns what it did.
    `give_way`: when it returns true the waits end, with no further nudge (a Rebuild wants the copy)."""
    nudges = 0
    while True:
        seen = wait(lambda: "Recompiling" in _text(app_log, off) or bool(give_way and give_way()), NUDGE_AFTER_S)
        if give_way and give_way():
            return {"nudges": nudges, "recompiling": "Recompiling" in _text(app_log, off)}
        if seen is not None or nudges >= tries:
            return {"nudges": nudges, "recompiling": seen is not None}
        with open(copy_file, "a") as f:
            f.write(f"\n// live-edit nudge {int(time.time() * 1000)}\n")
        nudges += 1


def _edit(path: Path, old: str, new: str) -> None:
    body = path.read_text()
    if old not in body:
        raise RuntimeError(f"proof anchor not in {path.name}: {old}")
    path.write_text(body.replace(old, new, 1))


def proof(copy: Path, runtime_folder: str, component_rel: str, app_log: Path, probe: Path) -> dict:
    """Trust the build only once a real edit reaches the screen: the probe's body writes its line when it runs. A component
    of a package is reloaded too, to catch hidden symbols."""
    probe_src = copy / runtime_folder / "LiveEditProbe.swift"
    stamp = f"p{int(time.time()) % 100000}"
    first_off = _size(app_log)
    t = time.time()
    _edit(probe_src, "marker=base", f"marker={stamp}")
    seen = wait(lambda: "Recompiling" in _text(app_log, first_off), 5)
    took = wait(lambda: f"marker={stamp}" in _text(probe), 90) if seen is not None else None
    first = {**outcome(app_log, first_off, copy), "recompilingS": None if seen is None else round(seen, 2), "ignored": seen is None}
    retried = False
    if took is None:
        retried = True
        _edit(probe_src, f"marker={stamp}", f"marker={stamp}b")
        stamp += "b"
        if wait(lambda: f"marker={stamp}" in _text(probe), 90) is None:
            _edit(probe_src, f"marker={stamp}", "marker=base")
            raise RuntimeError("no edit reached the screen: " + json.dumps(outcome(app_log, first_off, copy)))
    screen_s = time.time() - t
    restore_off = _size(app_log)
    _edit(probe_src, f"marker={stamp}", "marker=base")
    restore_nudge = nudge(probe_src, app_log, restore_off)
    back = wait(lambda: "marker=base" in _text(probe), 90)
    comp = {}
    path = copy / component_rel
    for change in ("add", "remove"):
        body = path.read_text()
        off = _size(app_log)
        n0 = _text(app_log).count("[live-edit] injected")
        path.write_text(body + "\n// live-edit proof\n" if change == "add" else body.replace("\n// live-edit proof\n", ""))
        nudge(path, app_log, off)
        ok = wait(lambda: _text(app_log).count("[live-edit] injected") > n0
                  or re.search(r"error:|symbol not found|Could not locate", own_log(app_log, off, copy)), 90)
        comp[change] = {"s": None if ok is None else round(ok, 2), **outcome(app_log, off, copy)}
    if any(c["s"] is None or c["errors"] or not c["rebound"] for c in comp.values()):
        raise RuntimeError("the component didn't reload cleanly: " + json.dumps(comp))
    return {"firstSaveReachedScreen": not retried, "screenS": round(screen_s, 2), "firstSave": first,
            "restoreS": None if back is None else round(back, 2), "restoreNudges": restore_nudge["nudges"], "component": component_rel, "componentReloads": comp}
