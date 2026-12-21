"""One-time move of the state folder from the plugin's old id: `~/Library/Application Support/live-edit/` to
`swift-live-edit/`.

The folder is renamed, never copied, so the safety copies in it are the same files before and after. A new folder with no
files in it is removed first; otherwise nothing moves when both folders exist, when the old one is a link, or while the old
plugin's helper or app is running. Recorded paths (the ledger and the JSON state) are then rewritten to the new folder;
nothing under a `safety/` folder is opened. One move at a time: a lock on the folder that holds both.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from . import appctl
from .paths import Paths

OLD_NAME = "live-edit"
SKIP = {"safety", "tools", "InjectionNext"}  # the user's safety copies, and things that are rebuilt or downloaded


class Refused(Exception):
    """Nothing was moved; the message says why and what to do."""


def old_root(paths: Paths) -> Path:
    return paths.root.parent / OLD_NAME


def _spellings(path: Path) -> list[str]:
    """As a record may hold it: as it is, and as `json.dumps` escapes it by default (a home folder with a non-ASCII name)."""
    return [str(path), json.dumps(str(path))[1:-1]]


@contextmanager
def _old_held(paths: Paths, create: bool = False):
    """Yields True when the old plugin's helper or app is running. Otherwise holds the old helper's lock until the block ends,
    so that one can't start in the middle of a move. `create` makes the lock file when only its folder is there."""
    run_dir = old_root(paths) / "state" / "run"
    try:
        app = appctl.running(SimpleNamespace(run_dir=run_dir)) is not None
    except (KeyError, TypeError):  # a process record this code can't read names no app
        app = False
    try:
        fd = os.open(run_dir / "helper.lock", os.O_RDWR | (os.O_CREAT if create else 0), 0o600)
    except FileNotFoundError:
        yield app
        return
    try:
        if not app:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                app = True
        yield app
    finally:
        os.close(fd)


def old_in_use(paths: Paths) -> bool:
    with _old_held(paths) as busy:
        return busy


def _stale(paths: Paths) -> bool:
    """The ledger still names the old folder. It is rewritten last, so this stays true after an interrupted move."""
    try:
        text = paths.ledger.read_text(encoding="utf-8")
    except OSError:
        return False
    return any(f"{old}/" in text for old in _spellings(old_root(paths)))


def _log(paths: Paths, line: str) -> None:
    paths.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(paths.state / "migration.log", "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": round(time.time(), 3), "did": line}) + "\n")


def _records(paths: Paths) -> list[Path]:
    found = []
    for folder, dirs, names in os.walk(paths.root):
        dirs[:] = [d for d in dirs if d not in SKIP]
        found += [Path(folder) / n for n in names if n.endswith((".json", ".jsonl")) and n != "migration.log"]
    return sorted(found, key=lambda p: p == paths.ledger)  # the ledger last


def _rewrite(paths: Paths) -> int:
    pairs = [(f"{old}{end}".encode(), f"{new}{end}".encode())
             for old, new in zip(_spellings(old_root(paths)), _spellings(paths.root)) for end in ("/", '"')]
    changed = 0
    for p in _records(paths):
        if p.is_symlink():
            continue
        raw = out = p.read_bytes()
        for old, new in pairs:
            out = out.replace(old, new)
        if out == raw:
            continue
        tmp = p.with_name(p.name + ".migrating")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, p.stat().st_mode & 0o777)
        try:
            os.write(fd, out)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, p)
        changed += 1
    return changed


def _no_files(folder: Path) -> bool:
    """A real folder holding only folders (and Finder's `.DS_Store`): removing it loses nothing."""
    if folder.is_symlink() or not folder.is_dir():
        return False

    def stop(e):
        raise e

    try:
        return all(n == ".DS_Store" for _, _, names in os.walk(folder, onerror=stop) for n in names) and not any(
            os.path.islink(os.path.join(d, n)) for d, dirs, _ in os.walk(folder, onerror=stop) for n in dirs)
    except OSError:
        return False


def _remove_folders(folder: Path) -> None:
    """`rmdir` from the bottom up, so anything written since `_no_files` looked stops it with an error."""
    for d, _, names in os.walk(folder, topdown=False):
        if ".DS_Store" in names:
            os.unlink(os.path.join(d, ".DS_Store"))
        os.rmdir(d)


def _holds(root: Path) -> str:
    """What is in a folder, for the user to choose between two: its entries and how many safety copies."""
    n = len(list(root.glob("apps/*/safety/*/*.sqlite")))
    inside = ", ".join(sorted(p.name for p in root.iterdir() if p.name != ".DS_Store"))
    return f"`{root.name}` holds {inside or 'nothing'} ({n} safety cop{'y' if n == 1 else 'ies'})."


def run(paths: Paths) -> str | None:
    """Move the old folder if there is one. Returns what was done, or None when there was nothing to do."""
    if not os.path.lexists(old_root(paths)) and not _stale(paths):
        return None
    fd = os.open(paths.root.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # a second session waits here, then looks again
        return _move(paths)
    finally:
        os.close(fd)


def _move(paths: Paths) -> str | None:
    old, new = old_root(paths), paths.root
    if not os.path.lexists(old):
        if not _stale(paths):
            return None
        line = f"finished an interrupted move: rewrote {_rewrite(paths)} record file(s) to {new}"
        _log(paths, line)
        return line
    if old.is_symlink() or not old.is_dir():
        raise Refused(f"`{old}` isn't a plain folder, so I didn't move it.")
    with _old_held(paths, create=True) as busy:
        if busy:
            raise Refused("The old live-edit is still running, so I moved nothing. Run `/live-edit:stop` with the old plugin "
                          "(or quit your app and wait for its helper to exit), then run this again.")
        if os.path.lexists(new):
            if not _no_files(new):
                raise Refused(f"Both `{old}` and `{new}` exist, so I moved nothing. {_holds(old)} {_holds(new)} Delete neither: "
                              f"a safety copy can't be remade. To go on with the old one, rename `{new}` to `{new.name}.kept`; "
                              f"to go on with the new one, rename `{old}` to `{old.name}.kept`. Then run this again. "
                              f"`/swift-live-edit:uninstall` won't list or remove anything in a `.kept` folder.")
            _remove_folders(new)
        os.rename(old, new)
        changed = _rewrite(paths)
    line = f"moved {old} to {new} and rewrote {changed} record file(s)"
    _log(paths, line)
    return line
