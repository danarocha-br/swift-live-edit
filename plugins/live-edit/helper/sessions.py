"""Claude sessions: handover, the pin, the permission mode (spec 2.3, 2.9, 6.9, 6.12; plan 2 step 2).

- The table `session_id -> {socket, token, pid, cwd, permissionMode, lastSeen, via}` lives in memory only. The token reaches
  it over the 0600 control socket and is never written to a file, a log, the page or the ledger (plan 2 rule 8): logs say
  that a token was present, never its value.
- Hooks hand over (SessionStart, UserPromptSubmit, PreToolUse, Stop) only from a served `cwd`. `permission_mode` comes from
  the last hook that carried one (SessionStart carries none, measured in step 1).
- **The pin** is the session that opened the inspector: the one whose `swift-live-edit start` or `swift-live-edit ticket` ran, carrying its
  own Bash environment (decision E7). A later ticket from another session moves it. A handover from an unpinned session is
  kept but never posted to.
- Only the pinned session's **id** is kept on disk (`state/pin.json`), so that after a helper restart the pin is not given to
  whichever session speaks first: the table is empty until the pinned session's next hook hands over again.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .ledger import Ledger

HANDOVER_NAMES = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID")
NO_SESSION = "No Claude session yet"  # final (round 2), spec 14.3 row 14
NO_SESSION_AFTER_RESTART = "No Claude session yet. Send any message in chat to connect it."  # final (round 2), spec 2.3


class Sessions:
    def __init__(self, helper, log):
        self.h = helper
        self.log = log  # the turn log; never given a token
        self.lock = threading.Lock()
        self.table: dict[str, dict] = {}
        self.pinned: str | None = self._read_pin()
        self.pin_restored = self.pinned is not None  # a pin remembered from before this helper started

    # MARK: the pin on disk (the id only)

    @property
    def pin_file(self) -> Path:
        return self.h.paths.state / "pin.json"

    def _read_pin(self) -> str | None:
        try:
            return str(json.loads(self.pin_file.read_text())["session"]) or None
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def _write_pin(self, sid: str) -> None:
        if not self.pin_file.exists():
            Ledger(self.h.paths).remember("file", self.pin_file, "slice 2: the pinned session's id (no token)")
        tmp = self.pin_file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"session": sid, "at": round(time.time(), 3)}, f)
        os.replace(tmp, self.pin_file)

    # MARK: handover

    def handover(self, sid: str | None, env: dict | None, cwd: str | None, mode: str | None, via: str) -> dict | None:
        """One hook (or carrier) from a served session. Returns the row, or None when there is no session id."""
        if not sid:
            return None
        env = env or {}
        with self.lock:
            row = self.table.setdefault(sid, {"session": sid, "first": time.time()})
            if env.get("CLAUDE_CODE_MESSAGING_SOCKET"):
                row["socket"] = env["CLAUDE_CODE_MESSAGING_SOCKET"]
            if env.get("CLAUDE_CODE_MESSAGING_TOKEN"):
                row["token"] = env["CLAUDE_CODE_MESSAGING_TOKEN"]
            if env.get("CLAUDE_PID"):
                try:
                    row["pid"] = int(env["CLAUDE_PID"])
                except ValueError:
                    pass
            if cwd:
                row["cwd"] = cwd
            if mode:
                row["permissionMode"] = mode
            row.update(lastSeen=time.time(), via=via)
            pinned = sid == self.pinned
        self.log("handover", session=sid, via=via, pinned=pinned, socket=bool(row.get("socket")), token=bool(row.get("token")),
                 pid=row.get("pid"), mode=row.get("permissionMode"))
        return row

    def carry(self, msg: dict, verb: str) -> None:
        """`swift-live-edit start` / `swift-live-edit ticket` carry their own Bash environment: hand over, and pin (decision E7)."""
        env = msg.get("session") if isinstance(msg.get("session"), dict) else {}
        sid = env.get("CLAUDE_CODE_SESSION_ID")
        if not sid:
            self.log("carrier_without_session", verb=verb)
            return
        turns = getattr(self.h, "turns", None)
        if turns is not None and not turns.served(env.get("cwd")):
            self.log("carrier_not_served", verb=verb, session=sid)  # a ticket from a session in another folder pins nothing
            return
        self.handover(sid, env, env.get("cwd"), None, via=verb)
        with self.lock:
            moved, old = self.pinned != sid, self.pinned
            self.pinned = sid
            self.pin_restored = False
        if moved:
            self._write_pin(sid)
        self.log("pin", session=sid, via=verb, moved=moved, previous=old)

    # MARK: reading

    def pinned_row(self) -> dict | None:
        with self.lock:
            return dict(self.table[self.pinned]) if self.pinned in self.table else None

    def line(self) -> dict:
        """The page's session line (final, spec 14.3 row 14)."""
        row = self.pinned_row()
        if row is None:
            text = NO_SESSION_AFTER_RESTART if self.pin_restored else NO_SESSION
            return {"text": text, "connected": False}
        mode = row.get("permissionMode") or "mode not known yet"
        return {"text": f"Claude: session {row['session'][:8]} · {mode}", "connected": True, "session": row["session"][:8],
                "permissionMode": row.get("permissionMode"), "canPost": bool(row.get("socket") and row.get("token"))}
