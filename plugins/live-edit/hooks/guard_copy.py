#!/usr/bin/env python3
"""PreToolUse guard (spec 2.3, 4.7 rule 10): Claude never edits the tagged copy. An Edit or Write whose file resolves inside
a tagged copy is denied, and the reason names the real file to edit instead. Anything else: exit 0, print nothing."""
import json
import os
import sys
from pathlib import Path

ROOT = Path.home() / "Library" / "Application Support" / "swift-live-edit" / "worktrees"  # worktree.json per copy
COPIES = Path.home() / "Library" / "Developer" / "swift-live-edit"  # <wt-id>/copy/…


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    tool_input = data.get("tool_input") or {}
    path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(path, str) or not path:
        return
    if not os.path.isabs(path):
        path = os.path.join(str(data.get("cwd") or os.getcwd()), path)
    resolved = os.path.realpath(path)
    root = os.path.realpath(COPIES)
    if not resolved.startswith(root + os.sep):
        return
    rest = resolved[len(root) + 1:].split(os.sep)
    if len(rest) < 3 or rest[1] != "copy":
        return
    rel = os.sep.join(rest[2:])
    real = None
    try:
        real = os.path.join(json.loads((ROOT / rest[0] / "worktree.json").read_text())["path"], rel)
    except (OSError, ValueError, KeyError):
        pass
    reason = ("That file is Swift Live Edit's tagged copy, which is generated and overwritten; edits there are lost. "
              + (f"Edit the real file instead: {real}" if real else f"Edit the real file `{rel}` in the worktree instead."))
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))


try:
    main()
except Exception:  # noqa: BLE001 - the guard never blocks anything by crashing
    pass
sys.exit(0)
