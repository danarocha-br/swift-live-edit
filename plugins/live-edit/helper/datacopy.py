"""The copy engine (spec 3b.3 "How the plugin makes the copy"; plan 3 step 2).

One copy of one SQLite source into a partial folder the caller built. The caller (`datamode`) installs a finished partial.

- **Open source** (`O_RDONLY | O_NOFOLLOW | O_NONBLOCK` on the resolved path the plugin built): a regular file, the first 16
  bytes `SQLite format 3\\0`, its device and inode kept for the end of the copy.
- **Lock probe** (lock declared): the lock file opened read-only, never created, `flock(LOCK_SH | LOCK_NB)`. Held → closed
  path under the shared lock; refused → the app is open → online path. No lock file → closed, nothing created.
  Never `LOCK_EX`, never a write to the lock file.
- **Online path** (app open): `sqlite3` read-only URI connection on the real file, `backup(pages=-1)` in one step into the
  partial. It runs in a child process the caller kills at the cap (30 s across tries and pauses).
- **Closed path**: the main file (read from the fd opened above), and the `-wal` and `-journal` if present (each `lstat`ed and
  opened `O_NOFOLLOW`), copied into the partial. Never the `-shm`. The lock is released, then the copy (only) is opened, which
  recovers a leftover `-wal` or `-journal`, and checkpointed so it is one file.
- **No lock declared**: a `-wal`, `-shm` or `-journal` beside the file → online path; none → the closed path without a lock.
- **After either path**: source device and inode unchanged; `PRAGMA integrity_check` on the copy is `ok`; files 0600.

Nothing in this module writes, creates or locks exclusively anything beside the source. Every path comes from the caller.
The one write outside the partial: on a failed copy, the caller's ledger (when passed) gets a `removed` line for the
partial before it is deleted (ledger rule).
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from .ledger import Ledger
from .reasons import (
    Refusal,
    copy_busy,
    copy_check_failed,
    copy_large,
    copy_no_space,
    copy_too_slow,
    copy_unreadable,
    data_not_a_file,
    data_not_sqlite,
)

HEADER = b"SQLite format 3\x00"  # 16 bytes [mine, unmeasured: the 16]
TRIES = 3  # [mine, unmeasured]
PAUSE = 1.0  # seconds between tries [mine, unmeasured]
CAP = 30.0  # seconds, online path, across tries and pauses [mine, unmeasured]
LARGE = 1 << 30  # 1 GB: above it the person confirms first [mine, unmeasured]
SPACE_FACTOR = 2  # free space of at least 2 times the database plus its -wal [mine, unmeasured]
RATE_ESTIMATE = 230e6  # bytes per second for the copy-large estimate: the online path, 261 MB in 1.1 s median [measured: n=3, load 12, one machine, step 2]
BUSY_TIMEOUT = 1.0  # seconds SQLite waits on a lock inside one try [mine]
CHUNK = 1 << 20
SIDES = ("-wal", "-journal")  # copied on the closed path; `-shm` never


class Missing(Exception):
    """No file at the built path (3b.2): the caller launches on an empty folder with `no-data-file`."""


@dataclass
class Source:
    """What the caller built: never a path from the config, only names joined to the plugin-built folder."""
    file: Path  # <real folder>/<data.file>
    app: str  # the app's name for sentences
    lock: Path | None = None  # <real folder>/<data.lock> when declared

    def resolved(self) -> Path:
        return Path(os.path.realpath(self.file))


@dataclass
class Opened:
    fd: int
    path: Path  # resolved
    dev: int
    ino: int
    size: int
    mtime_ns: int


@dataclass
class Result:
    ok: bool
    method: str  # "online", "file", "file-no-lock"
    tries: int
    size: int
    integrity: str
    ms: float
    lock_declared: bool
    partial: str
    file: str  # the copy's file name
    resolved: str  # the source's resolved path
    log: list = field(default_factory=list)

    def as_json(self) -> dict:
        return {"ok": self.ok, "method": self.method, "tries": self.tries, "size": self.size, "integrity": self.integrity,
                "ms": round(self.ms, 1), "lockDeclared": self.lock_declared, "file": self.file, "resolved": self.resolved,
                "log": self.log}


# MARK: Opening and probing


def unreadable(path, e: PermissionError):
    """EPERM ("operation not permitted") is macOS's privacy protection, EACCES the file's own permissions (S10-39)."""
    return copy_unreadable(str(path), blocked_by_macos=e.errno == errno.EPERM)


def open_source(src: Source) -> Opened:
    path = src.resolved()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise Missing(str(path))
    except PermissionError as e:
        raise unreadable(path, e)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise data_not_a_file(str(path))
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise data_not_a_file(str(path))
        fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)
        if os.pread(fd, 16, 0) != HEADER:
            raise data_not_sqlite(str(path))
        return Opened(fd, path, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
    except BaseException:
        os.close(fd)
        raise


def side_files(path: Path) -> dict[str, os.stat_result]:
    """`lstat` of the side files that exist. A `-wal` or `-journal` that is not a regular file is refused (D1)."""
    out: dict[str, os.stat_result] = {}
    for suffix in ("-wal", "-journal", "-shm"):
        p = Path(str(path) + suffix)
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            continue
        if suffix in SIDES and not stat.S_ISREG(st.st_mode):
            raise data_not_a_file(str(p))
        out[suffix] = st
    return out


def probe_lock(lock: Path | None) -> tuple[str, int | None]:
    """("open", None) when the app holds the lock; ("closed", fd) with the shared lock held; ("closed", None) when the lock
    file does not exist; ("undeclared", None) when no lock is declared. Never creates the lock file, never `LOCK_EX`."""
    if lock is None:
        return "undeclared", None
    path = os.path.join(os.path.realpath(lock.parent), lock.name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "closed", None
    except PermissionError as e:
        raise unreadable(path, e)
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return "open", None
    return "closed", fd


def release(fd: int | None) -> None:
    if fd is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def same_source(op: Opened) -> bool:
    """Device and inode of the source path unchanged since the open (D2)."""
    try:
        st = os.stat(op.path, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return (st.st_dev, st.st_ino) == (op.dev, op.ino)


# MARK: Size and space


def free_bytes(folder: Path) -> int:
    v = os.statvfs(folder)
    return v.f_bavail * v.f_frsize


def human(n: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def check_size_and_space(src: Source, op: Opened, partial_parent: Path, *, confirmed_large: bool,
                         free: Callable[[Path], int] = free_bytes) -> dict:
    wal = 0
    try:
        wal = os.lstat(str(op.path) + "-wal").st_size
    except FileNotFoundError:
        pass
    if op.size > LARGE and not confirmed_large:
        raise copy_large(human(op.size), f"{max(1, round(op.size / RATE_ESTIMATE))} s", op.size)
    need = SPACE_FACTOR * (op.size + wal)
    have = free(partial_parent)
    if have < need:
        raise copy_no_space(human(need), human(have), need, have)
    return {"size": op.size, "wal": wal, "need": need, "free": have}


# MARK: The two paths


def _connect_copy(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(db), timeout=BUSY_TIMEOUT, isolation_level=None)


def check_copy(db: Path, standalone: bool) -> str:
    """On the copy only: open (which recovers a `-wal` or hot `-journal`), fold the WAL into the main file, and run
    `integrity_check`. With `standalone`, the copy also leaves WAL mode, so it is one file (a safety copy)."""
    con = _connect_copy(db)
    try:
        mode = con.execute("PRAGMA journal_mode").fetchone()[0]
        if mode == "wal":
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            if standalone:
                con.execute("PRAGMA journal_mode=DELETE")
        rows = con.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.DatabaseError as e:
        # A copy too damaged to open or check (found by copy test 8): a failed check, never a crash.
        return f"unreadable copy: {e}"[:300]
    finally:
        con.close()
    for suffix in ("-wal", "-shm", "-journal"):
        p = Path(str(db) + suffix)
        if p.exists() and (suffix != "-wal" or p.stat().st_size == 0):
            p.unlink()
    return "ok" if rows == [("ok",)] else "; ".join(str(r[0]) for r in rows[:5])


def _copy_fd(fd: int, dst: Path) -> int:
    out = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    n, off = 0, 0
    try:
        while True:
            b = os.pread(fd, CHUNK, off)
            if not b:
                break
            os.write(out, b)
            off += len(b)
            n += len(b)
        os.fsync(out)
    finally:
        os.close(out)
    return n


def _copy_side(path: Path, dst: Path) -> bool:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except PermissionError as e:  # a side file macOS or its permissions won't let us read: as the database itself
        raise unreadable(path, e)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise data_not_a_file(str(path))
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise data_not_a_file(str(path))
        _copy_fd(fd, dst)
        return True
    finally:
        os.close(fd)


def _clear(partial: Path) -> None:
    for p in partial.iterdir():
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p)
        else:
            p.unlink()


def closed_copy(src: Source, op: Opened, partial: Path, lock_fd: int | None, *, standalone: bool,
                hooks: dict | None = None) -> tuple[str, list]:
    """The file copy under the shared lock (or with no lock), then the check on the copy. Returns (integrity, log)."""
    hooks = hooks or {}
    log: list = []
    dst = partial / op.path.name
    before = os.fstat(op.fd)
    try:
        _copy_fd(op.fd, dst)
        copied = [s for s in SIDES if _copy_side(Path(str(op.path) + s), Path(str(dst) + s))]
        log.append({"copied": ["main", *copied]})
        if "during" in hooks:
            hooks["during"]()
        after = os.fstat(op.fd)
    finally:
        release(lock_fd)
    if "released" in hooks:
        hooks["released"]()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        log.append({"torn": "the source changed during the copy"})
        return "source changed during the copy", log
    if lock_fd is None and src.lock is None:
        sides = side_files(op.path)
        if sides:
            log.append({"torn": f"side files appeared: {sorted(sides)}"})
            return "side files appeared during the copy", log
    if not same_source(op):
        return "source swapped", log
    return check_copy(dst, standalone), log


def online_copy_once(path: Path, dev: int, ino: int, dst: Path, standalone: bool, dev_delay: float = 0.0) -> str:
    """One try of the online backup. Returns the integrity result or raises sqlite3.OperationalError on busy."""
    uri = f"file:{quote(str(path))}?mode=ro"
    s = sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT, isolation_level=None)
    try:
        if dev_delay:
            time.sleep(dev_delay)
        # Take the read transaction first: a busy source raises here after BUSY_TIMEOUT. Python's `backup()` itself retries
        # SQLITE_BUSY forever (measured in step 2), so it must start inside a read transaction it already holds; that also
        # pins one snapshot for the whole one-step copy.
        s.execute("BEGIN")
        s.execute("SELECT count(*) FROM sqlite_master").fetchone()
        d = sqlite3.connect(str(dst), isolation_level=None)
        try:
            s.backup(d, pages=-1)
        finally:
            d.close()
            s.execute("COMMIT")
    finally:
        s.close()
    st = os.stat(path, follow_symlinks=False)
    if (st.st_dev, st.st_ino) != (dev, ino):
        return "source swapped"
    os.chmod(dst, 0o600)
    return check_copy(dst, standalone)


def online_tries(path: Path, dev: int, ino: int, partial: Path, standalone: bool, tries: int = TRIES, pause: float = PAUSE,
                 dev_delay: float = 0.0) -> dict:
    """The online path's loop, run in the child. Returns {"integrity", "tries", "busy", "log"}."""
    log = []
    last = None
    for n in range(1, tries + 1):
        _clear(partial)
        dst = partial / path.name
        t = time.monotonic()
        try:
            res = online_copy_once(path, dev, ino, dst, standalone, dev_delay)
        except sqlite3.OperationalError as e:
            msg = str(e).lower()
            busy = "locked" in msg or "busy" in msg
            log.append({"try": n, "busy": busy, "error": str(e)[:200], "ms": round((time.monotonic() - t) * 1000, 1)})
            last = "busy" if busy else str(e)[:200]
        else:
            log.append({"try": n, "integrity": res, "ms": round((time.monotonic() - t) * 1000, 1)})
            if res == "ok":
                return {"integrity": "ok", "tries": n, "log": log}
            last = res
        if n < tries:
            time.sleep(pause)
    _clear(partial)
    return {"integrity": last or "failed", "tries": tries, "busy": last == "busy", "log": log}


# MARK: The child process (the cap)

BOOT = "import sys; sys.path.insert(0, sys.argv[1]); from helper import datacopy; datacopy.child_main(sys.argv[2])"

# The copy children running now: pid -> {"partial", "standalone"}. `stop` kills a working copy's child and waits for a
# safety copy's (plan 4 step 1).
ACTIVE: dict[int, dict] = {}


def _die_with_parent() -> None:
    """The child stops when the helper that started it is gone (a killed helper must not leave a copy running)."""
    import threading
    parent = os.getppid()

    def watch():
        while True:
            time.sleep(0.2)
            if os.getppid() != parent:
                os._exit(3)
    threading.Thread(target=watch, daemon=True).start()


def child_main(arg: str) -> None:
    _die_with_parent()
    a = json.loads(arg)
    out = online_tries(Path(a["path"]), a["dev"], a["ino"], Path(a["partial"]), a["standalone"], a.get("tries", TRIES),
                       a.get("pause", PAUSE), float(a.get("devDelay", 0.0)))
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def run_capped(op: Opened, partial: Path, *, standalone: bool, cap: float, dev_delay: float = 0.0,
               on_child: Callable[[int], None] | None = None) -> dict:
    """The online path in a child process, killed at `cap` seconds. `python3 -I -c` with the plugin folder passed in:
    `-I` drops the current folder and the script's folder from `sys.path`, so `-m helper.datacopy` alone can't import."""
    plugin_root = str(Path(__file__).resolve().parent.parent)
    arg = json.dumps({"path": str(op.path), "dev": op.dev, "ino": op.ino, "partial": str(partial),
                      "standalone": standalone, "devDelay": dev_delay})
    t = time.monotonic()
    proc = subprocess.Popen([sys.executable, "-I", "-c", BOOT, plugin_root, arg], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, start_new_session=True)
    ACTIVE[proc.pid] = {"partial": str(partial), "standalone": standalone}
    if on_child:
        on_child(proc.pid)
    try:
        try:
            out, err = proc.communicate(timeout=cap)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return {"capped": True, "afterS": round(time.monotonic() - t, 3), "pid": proc.pid}
    finally:
        ACTIVE.pop(proc.pid, None)
    if proc.returncode != 0:
        return {"integrity": f"child exited {proc.returncode}: {err.strip()[-300:]}", "tries": 0, "log": []}
    return json.loads(out.strip().splitlines()[-1])


# MARK: One copy


def make_copy(src: Source, partial: Path, *, standalone: bool = False, confirmed_large: bool = False, cap: float = CAP,
              tries: int = TRIES, pause: float = PAUSE, free: Callable[[Path], int] = free_bytes, dev_delay: float = 0.0,
              hooks: dict | None = None, on_child: Callable[[int], None] | None = None,
              ledger: Ledger | None = None) -> Result:
    """Copy `src` into the (existing, empty) folder `partial`. Raises `Missing` or a `Refusal`; on any refusal the partial
    folder is removed, after a `removed` line in `ledger` (the caller's `Ledger`) when it holds the partial live. On success
    the partial holds one checked file at 0600, ready to install."""
    t0 = time.monotonic()

    def remove_partial() -> None:
        if ledger is not None:
            try:
                ledger.forget(partial, "copy failed")
            except (OSError, ValueError):
                pass  # an unreadable or unwritable ledger must not hide the copy's own error
        shutil.rmtree(partial, ignore_errors=True)

    try:
        op = open_source(src)
    except BaseException:
        remove_partial()
        raise
    try:
        try:
            space = check_size_and_space(src, op, partial.parent, confirmed_large=confirmed_large, free=free)
            side_files(op.path)  # D1 before anything is copied
            log: list = [{"space": space}]
            state, lock_fd = probe_lock(src.lock)
            if state == "undeclared":
                state = "open" if side_files(op.path) else "closed-no-lock"
            log.append({"lock": state})
            if state == "open":
                method = "online"
                if lock_fd is not None:
                    release(lock_fd)
                out = run_capped(op, partial, standalone=standalone, cap=cap, dev_delay=dev_delay, on_child=on_child)
                if out.get("capped"):
                    log.append(out)
                    raise copy_too_slow(src.app, out["afterS"])
                log.extend(out.get("log", []))
                n, integrity = out["tries"], out["integrity"]
                if integrity == "busy":
                    raise copy_busy(src.app, n)
            else:
                method = "file" if state == "closed" else "file-no-lock"
                integrity, n = "not run", 0
                for n in range(1, tries + 1):
                    if n > 1:
                        state2, lock_fd = probe_lock(src.lock)
                        if state2 == "open":
                            log.append({"try": n, "lock": "open now: stopping the closed path"})
                            integrity = "the app opened its data during the copy"
                            break
                    _clear(partial)
                    integrity, tlog = closed_copy(src, op, partial, lock_fd, standalone=standalone, hooks=hooks)
                    lock_fd = None
                    log.append({"try": n, "integrity": integrity, **({"detail": tlog} if tlog else {})})
                    if integrity == "ok":
                        break
                    if integrity == "source swapped":
                        break
                    time.sleep(pause)
            if integrity != "ok":
                raise copy_check_failed(src.app, integrity, n)
            for p in partial.iterdir():
                os.chmod(p, 0o600)
            return Result(True, method, n, op.size, integrity, (time.monotonic() - t0) * 1000, src.lock is not None,
                          str(partial), op.path.name, str(op.path), log)
        finally:
            os.close(op.fd)
    except BaseException:
        remove_partial()
        raise


__all__ = ["Source", "Result", "Missing", "Refusal", "make_copy", "open_source", "probe_lock", "check_copy", "human"]
