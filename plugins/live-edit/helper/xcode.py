"""Slice 8 step 4 (#21 §3): the Inspect hero's file line opens the file in Xcode at the line.

The page sends the selection's worktree-relative path and line; the helper resolves the path inside the worktree, refuses
anything outside it (a `..`, an absolute path, a link that leads out), and runs `xed --line <n> <file>`. `/usr/bin/xed` is
a shim that is there even without Xcode, so a failed run is what says Xcode isn't there.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

# Final (round 7, S3–S5).
OUTSIDE = "Couldn't open it: that file isn't in this worktree."
NO_FILE = "Couldn't open it: the file isn't there any more."
NO_XCODE = "Couldn't open it in Xcode: Xcode isn't installed, or xed can't find it."


def resolve(worktree: Path, rel: str) -> Path | None:
    """The file `rel` names inside `worktree`, or None when it resolves anywhere outside it."""
    if not rel or "\x00" in rel:
        return None
    root = worktree.resolve()
    target = (root / rel).resolve()
    return target if target.is_relative_to(root) and target != root else None


def open_at(worktree: Path | None, rel: str, line, run=subprocess.run) -> dict:
    """`xed --line <line> <file>` for a file inside the worktree; the answer's `error` is the page's result line."""
    if worktree is None:
        return {"ok": False, "error": OUTSIDE}
    target = resolve(Path(worktree), str(rel or ""))
    if target is None:
        return {"ok": False, "error": OUTSIDE}
    if not target.is_file():
        return {"ok": False, "error": NO_FILE}
    try:
        n = max(1, int(line))
    except (TypeError, ValueError):
        n = 1
    try:
        r = run(["/usr/bin/xed", "--line", str(n), str(target)], capture_output=True, text=True, timeout=15,
                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False, "error": NO_XCODE}
    if r.returncode != 0:
        return {"ok": False, "error": NO_XCODE}
    return {"ok": True, "file": str(target.relative_to(Path(worktree).resolve())), "line": n}


def install(helper, web) -> None:
    web.routes["/api/open-in-xcode"] = lambda data: open_at(helper.worktree, data.get("path"), data.get("line"))
