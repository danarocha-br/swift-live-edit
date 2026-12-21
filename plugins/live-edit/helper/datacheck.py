"""Keeping the run off the real data (spec 3b.3 "three layers"; plan 1.3, step 6; slice 3 step 3).

The app is launched with `LIVE_EDIT_DATA_DIR` pointing at its working copy (or, for a missing source, an empty folder in the
copies folder). The check after launch reads only the *names* of the files the app's own pid has open (`lsof -p <pid> -Fn`);
it never opens, stats or reads anything in the real folder. A real file open → SIGKILL. The pass is the private data file
seen open. (Slice 1's empty-data and `-seed` modes are gone, decision F3.)
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import SIDE_SUFFIXES
from .reasons import real_file_open

FAST = 0.25  # seconds between looks until the private database is seen
SLOW = 5.0  # then, for the rest of the run


def real_folder(home: Path, folder_name: str, base: Path | None = None) -> str:
    """`~/Library/Application Support/<folder>` as a lowercase path, resolving symlinks of the parent only, so nothing in the
    real folder itself is ever touched (not even a stat)."""
    parent = base if base is not None else home / "Library" / "Application Support"
    return os.path.join(os.path.realpath(parent), folder_name).lower().rstrip("/") + "/"


def resolved_real_folder(home: Path, folder_name: str, base: Path | None = None) -> str:
    """The real folder resolved through a symlink (spec 3b.3: "The folder is resolved first, because `lsof` reports resolved
    paths"). Found by E7 in slice 3 step 11: with a symlinked folder, `lsof` printed the target and the check saw nothing.
    `realpath` reads the link only (an `lstat`/`readlink` on the folder's own entry); nothing inside the folder is opened."""
    parent = base if base is not None else home / "Library" / "Application Support"
    return os.path.realpath(os.path.join(parent, folder_name)).lower().rstrip("/") + "/"


def open_names(pid: int) -> list[str] | None:
    """File names the process has open, from lsof's `n` field. None when the process is gone."""
    r = subprocess.run(["/usr/sbin/lsof", "-nP", "-p", str(pid), "-Fn"], capture_output=True, text=True)
    if r.returncode != 0 and not r.stdout:
        return None
    return [line[1:] for line in r.stdout.splitlines() if line.startswith("n")]


def alive(pid: int) -> bool:
    return process_alive(pid)


REAPED: dict[int, int] = {}  # pid → exit code of a child reaped here (negative: the signal), for setup's crash check


def process_alive(pid: int | None) -> bool:
    """Alive and not a zombie. A child this helper launched is reaped here: an exited child the parent never waited for
    still answers kill(pid, 0) (seen in plan step 9: "didn't stop" for an app that had quit at once). Its exit code is
    kept in `REAPED`, since its Popen can no longer read it."""
    if not pid:
        return False
    try:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done == pid:
            REAPED[pid] = os.waitstatus_to_exitcode(status)
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    stat = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


# The names beside an SQLite file that are its data too: the write-ahead log, its index, a rollback journal.
SIDE_NAMES = (*SIDE_SUFFIXES, "-journal")  # a rollback journal too: the app may not use WAL


@dataclass
class Watch:
    pid: int
    real_prefix: str | None  # lowercase, ends with "/"; None with no folder (plan 10 step 7: only `real_names` count)
    private_db: str  # lowercase: the private data file whose open is the pass
    private_prefix: str  # lowercase, ends with "/"
    log: Path
    app_name: str
    on_kill: object = None  # callable(Refusal)
    also_real: tuple = ()  # more lowercase prefixes that count as real: the folder's resolved path (slice 3 step 11, E7)
    real_names: tuple = ()  # lowercase whole paths that count as real: a file with no folder, and its side files
    looks: int = 0
    confirmed_at: float | None = None
    killed: dict | None = None
    started: float = field(default_factory=time.time)
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    fast_until: float = 0.0  # monotonic; slice 2 decision E1: fast looks for a while after each reload
    bursts: int = 0
    _kick: threading.Event = field(default_factory=threading.Event)

    def look(self) -> bool:
        """One look. Returns False when the process is gone or was killed."""
        names = open_names(self.pid)
        if names is None or not alive(self.pid):
            self._write({"event": "gone"})
            return False
        self.looks += 1
        lowered = [(n, n.lower()) for n in names]
        prefixes = tuple(x for x in (self.real_prefix, *self.also_real) if x)
        real = [n for n, low in lowered if any(low.startswith(x) or low == x.rstrip("/") for x in prefixes)
                or low in self.real_names]
        private = [n for n, low in lowered if low.startswith(self.private_prefix)]
        db_open = any(low == self.private_db for _, low in lowered)
        self._write({"event": "look", "n": self.looks, "private": private, "real": real, "dbOpen": db_open})
        if real:
            try:
                os.kill(self.pid, signal.SIGKILL)
            except OSError:
                pass
            refusal = real_file_open(self.app_name, real[0])
            self.killed = {"path": real[0], "afterS": round(time.time() - self.started, 3), **refusal.as_json()}
            self._write({"event": "killed", **self.killed})
            if callable(self.on_kill):
                self.on_kill(refusal)
            return False
        if db_open and self.confirmed_at is None:
            self.confirmed_at = time.time()
            self._write({"event": "confirmed", "afterS": round(self.confirmed_at - self.started, 3)})
        return True

    def _write(self, row: dict) -> None:
        row["t"] = round(time.time(), 3)
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log, "a") as f:
            f.write(json.dumps(row) + "\n")

    def burst(self, seconds: float) -> None:
        """Look every FAST seconds for `seconds`, starting now, then go back to SLOW (decision E1: after each reload)."""
        self.fast_until = max(self.fast_until, time.monotonic() + seconds)
        self.bursts += 1
        self._write({"event": "burst", "seconds": seconds})
        self._kick.set()

    def run(self) -> None:
        # Fixed rate, start to start: a look that takes 50 ms doesn't push the next one to 300 ms.
        next_at = time.monotonic()
        while not self._stop.is_set():
            if not self.look():
                return
            fast = self.confirmed_at is None or time.monotonic() < self.fast_until
            next_at += FAST if fast else SLOW
            if self._kick.wait(max(0.0, next_at - time.monotonic())):
                self._kick.clear()
                next_at = time.monotonic()  # a burst starts with a look now

    def start(self) -> "Watch":
        self._thread = threading.Thread(target=self.run, name=f"datacheck-{self.pid}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()

    def wait_confirmed(self, limit: float) -> bool:
        end = time.time() + limit
        while time.time() < end:
            if self.confirmed_at is not None:
                return True
            if self.killed or (self._thread and not self._thread.is_alive()):
                return False
            time.sleep(0.05)
        return False


def real_files(home: Path, file_name: str, base: Path | None = None) -> set[str]:
    """A file with no folder of its own (plan 10 step 7: SwiftData's `default.store`, directly in Application Support): the
    file and its side files, lowercase, as declared and with the parent's links resolved. Application Support itself is
    shared with every other app, so it is never taken as this app's: only these names count."""
    parent = base if base is not None else home / "Library" / "Application Support"
    out = set()
    for folder in {os.fspath(parent), os.path.realpath(parent)}:
        out |= {os.path.join(folder, file_name + side).lower() for side in ("", *SIDE_NAMES)}
    return out


def watch(pid: int, *, home: Path, folder_name: str | None, private_folder: Path, data_file: str, log: Path, app_name: str,
          real_base: Path | None = None, also_bases: tuple[Path, ...] = (), on_kill=None) -> Watch:
    """`also_bases`: more parents whose `<folder>` counts as real too. A container app (plan 4 step 9) is watched in its
    container and in the plain Application Support folder, because its tagged copy runs unsandboxed. With no folder
    (`folder_name` None), the real file and its side files are watched by name in each of those parents."""
    private = os.path.realpath(private_folder).lower().rstrip("/") + "/"
    common = dict(pid=pid, private_db=private + data_file.lower(), private_prefix=private, log=log, app_name=app_name,
                  on_kill=on_kill)
    if folder_name is None:
        names = set()
        for b in (real_base, *also_bases):
            names |= real_files(home, data_file, b)
        return Watch(real_prefix=None, real_names=tuple(sorted(names)), **common).start()
    declared = real_folder(home, folder_name, real_base)
    others = {resolved_real_folder(home, folder_name, real_base)}
    for b in also_bases:
        others |= {real_folder(home, folder_name, b), resolved_real_folder(home, folder_name, b)}
    others.discard(declared)
    return Watch(real_prefix=declared, also_real=tuple(sorted(others)), **common).start()
