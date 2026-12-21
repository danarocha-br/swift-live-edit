"""The ledger (spec 3.8): every item the plugin creates outside its own folder
is recorded here *before* it is created. Uninstall walks it.

Format: one JSON object per line, appended, flushed and fsynced before the
caller creates the item.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Iterator

from .paths import Paths

KINDS = frozenset({
    "dir",            # a folder the plugin created
    "file",           # a file the plugin created
    "defaults-backup",
    "pin",            # an unpacked pinned tool
    "tool",           # a tool built from plugin source
    "copy",           # a tagged copy
    "derived-data",
    "socket-dir",
    "tmp",            # a /tmp file a tool creates for us
    "git-ref",        # a private ref in a user's repo, "<worktree>#<ref>" (slice 6 undo); removed by name, never a folder
    "removed",        # written *before* the plugin deletes an item it recorded earlier (slice 3 step 4)
})


class Ledger:
    def __init__(self, paths: Paths):
        self.paths = paths
        self.file = paths.ledger

    def _ensure_root(self) -> None:
        # The root folder and the ledger file are not recorded: uninstall deletes
        # the ledger last and then removes the root with rmdir (spec 3.8 step 6).
        self.paths.root.mkdir(parents=True, exist_ok=True)

    def record(self, kind: str, path: os.PathLike[str] | str, note: str | None = None) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown ledger kind {kind!r}")
        self._ensure_root()
        entry = {"ts": round(time.time(), 3), "kind": kind, "path": os.fspath(path)}
        if note:
            entry["note"] = note
        new = not self.file.exists()
        fd = os.open(self.file, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        if new:
            dfd = os.open(self.paths.root, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        return entry

    def entries(self) -> Iterator[dict]:
        if not self.file.exists():
            return
        with open(self.file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def has(self, path: os.PathLike[str] | str) -> bool:
        p = os.fspath(path)
        return any(e["path"] == p for e in self.entries())

    def live(self, path: os.PathLike[str] | str) -> bool:
        """True when `path` is recorded and its last line is not a `removed` one (an item made again after a removal
        must be recorded again, or uninstall would skip it: slice 6 step 12 finding)."""
        p = os.fspath(path)
        last = None
        for e in self.entries():
            if e["path"] == p:
                last = e["kind"]
        return last is not None and last != "removed"

    def remember(self, kind: str, path: os.PathLike[str] | str, note: str | None = None) -> bool:
        """The record made before the plugin creates an item, unless the ledger already has `path` live. Pairs with
        `forget`: an item forgotten and made again is recorded again, so uninstall finds it (slice 9 step 1, #40 Q7). True
        when a line was written."""
        if self.live(path):
            return False
        self.record(kind, path, note)
        return True

    def forget(self, path: os.PathLike[str] | str, why: str) -> bool:
        """The `removed` line written before the plugin deletes or renames away an item it recorded. Only while the ledger
        has `path` live: an item it never recorded, or one already marked removed, gets no line. True when a line was
        written."""
        if not self.live(path):
            return False
        self.record("removed", path, why)
        return True

    def make_dir(self, path: Path, mode: int = 0o700, kind: str = "dir", note: str | None = None) -> Path:
        """Record, then create a folder (and any missing parents) at `mode`.

        Each missing folder is recorded before it is created. An existing
        folder is left as it is, except that its mode is set to `mode`.
        """
        if path.is_relative_to(self.paths.root):
            self._ensure_root()
        missing: list[Path] = []
        p = path
        while not p.exists():
            missing.append(p)
            p = p.parent
        for m in reversed(missing):
            self.remember(kind, m, note if m == path else None)
            m.mkdir(mode=mode, exist_ok=True)
        os.chmod(path, mode)
        return path


def ensure_state_folders(paths: Paths, ledger: Ledger | None = None) -> None:
    """state/ and state/run/ at 0700, copies/ at 0700 (plan step 2).

    The plugin data folder itself is left at 0755 (14.4 row 58).
    """
    ledger = ledger or Ledger(paths)
    ledger.make_dir(paths.state, 0o700)
    ledger.make_dir(paths.run_dir, 0o700, kind="socket-dir")
    if not paths.plugin_data.exists():
        paths.plugin_data.mkdir(parents=True, mode=0o755)
    ledger.make_dir(paths.copies, 0o700)
