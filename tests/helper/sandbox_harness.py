"""Proof 7's harness, "never even opened" (plan 10 step 7; built as step 7a).

`Guard` starts a process under a `sandbox-exec` profile that kills it the moment it reads or writes a named folder or file,
while still letting it ask whether a file exists (`stat`, `access`: `file-read-metadata` isn't denied). A byte comparison
passes after a read-only open, and the check after launch only looks every 250 ms; this catches the open itself.

Seen on this Mac (17 Dec 2026): `cat` of a file in the folder, `touch` of a new one, `ls` of the folder and
`rm` of a file were each killed with SIGKILL before they did anything; `test -e` and `stat` passed; the file was unchanged.

`sandbox-exec` execs the program in its own process, so the pid a caller gets is the program's, and a kill by the profile
is the program's exit by SIGKILL. Paths are resolved first (`/tmp` → `/private/tmp`): the profile matches real paths.

For 7b: `Guard.for_data(profile, data, home)` names the app's real data the way `DataSection` builds it; `guard.argv([exe])` goes
where `appctl.launch` builds its argv; `killed(returncode)` is true for an end by SIGKILL.

Only SIGKILL works. With `(with send-signal SIGTERM)`, `SIGUSR2`, `SIGABRT`, `SIGSEGV` or `SIGSTOP` the read is still refused
(EPERM), but no signal arrives and the program carries on (tried 17 Dec 2026). So the profile always sends SIGKILL. The check
after launch (`datacheck.Watch.look`) also kills with SIGKILL, and then writes an `{"event": "killed"}` row to its log. In
proof 7, a SIGKILL with no such row is the profile's.
"""
from __future__ import annotations

import os
import signal as signals
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
SIDE_SUFFIXES = ("-wal", "-shm", "-journal")  # SQLite's files beside a database


def available() -> bool:
    return os.access(SANDBOX_EXEC, os.X_OK)


def _quote(path: str) -> str:
    """An SBPL string literal."""
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _real(path: Path | str) -> str:
    """The path as the kernel names it: links resolved, also when the last part doesn't exist yet."""
    return os.path.realpath(os.fspath(path))


def profile_text(folders: list[str], files: list[str]) -> str:
    """Allow everything, except reading the data of, or writing, anything under `folders` or at `files`: the process is
    killed with SIGKILL on the first try."""
    if not folders and not files:
        raise ValueError("a guard needs at least one folder or file to deny")
    filters = [f"(subpath {_quote(f)})" for f in folders] + [f"(literal {_quote(f)})" for f in files]
    lines = "\n".join("    " + x for x in filters)
    return f"(version 1)\n(allow default)\n(deny file-read-data file-write*\n{lines}\n    (with send-signal SIGKILL))\n"


@dataclass
class Guard:
    profile: Path
    folders: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)

    @classmethod
    def write(cls, profile: Path, *, folders=(), files=(), sides: bool = True) -> "Guard":
        """A profile file at `profile` denying `folders` (and all under them) and `files` (with their `-wal`, `-shm` and
        `-journal` unless `sides` is False)."""
        fs = [_real(f) for f in folders]
        names = []
        for f in files:
            real = _real(f)
            names += [real] + ([real + s for s in SIDE_SUFFIXES] if sides else [])
        guard = cls(Path(profile), fs, names)
        Path(profile).write_text(profile_text(fs, names))
        return guard

    @classmethod
    def for_data(cls, profile: Path, data, home: Path, *, strict: bool = False) -> "Guard":
        """The app's real data as `DataSection` builds it. With a folder: the folder. With none (the file directly in
        Application Support, shared with other apps): the file, its side files and its lock. `strict` denies the whole
        base too (Application Support, or the app's container), so a run that reads anything there is killed."""
        folders, files = [], []
        if data.folder:
            folders.append(data.real_folder(home))
        else:
            files.append(data.real_file(home))
        if data.lock:
            files.append(data.real_lock(home))
        if strict:
            folders.append(data.real_base(home))
        if data.base == "container":
            folders.append(home / "Library" / "Containers" / data.bundle_id)
        return cls.write(profile, folders=folders, files=files)

    def argv(self, argv: list[str]) -> list[str]:
        return [SANDBOX_EXEC, "-f", str(self.profile), *argv]

    def run(self, argv: list[str], **kw) -> subprocess.CompletedProcess:
        return subprocess.run(self.argv(argv), **kw)

    def popen(self, argv: list[str], **kw) -> subprocess.Popen:
        return subprocess.Popen(self.argv(argv), **kw)

    def killed(self, returncode: int | None) -> bool:
        """The process ended by SIGKILL, the profile's signal (`Popen` gives a signal as its negative number)."""
        return returncode == -signals.SIGKILL
