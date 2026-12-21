#!/usr/bin/env python3
"""Every slice 2 hook: `turn.py <event>` (spec 2.3, 6.9; plan 2 step 1).

Hooks are plugin-level, so this runs in every one of the user's sessions. It must never slow a session the helper does not
serve (plan 2 rule 7):
- It reads the hook input, dials the helper's control socket and hands the input over. The helper, not this script, decides
  whether the input's `cwd` is served; for anything it does not serve it answers "nothing" at once.
- Dialling and that first answer share one short deadline (DEADLINE_S). Any failure (no helper, no socket, a slow or broken
  answer) ends the script with no output and exit 0.
- Only `Stop`, and only after the helper's first answer says to wait (the session is pinned and served), reads a second line
  with a long deadline. The hook's own timeout in hooks.json is longer still.
Stdlib only, and written for Python 3.9 too: which `python3` a hook gets depends on the session's PATH.
"""
import json
import os
import socket
import sys
import time

CTL = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "swift-live-edit", "state", "run", "ctl.sock")
DEADLINE_S = 0.9  # [mine] dial plus first answer; the plan's stop line 2 is 1 s of delay for an unserved session
STOP_WAIT_S = 175.0  # the helper answers by 170 s; hooks.json gives Stop 180 s
ENV_NAMES = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID",
             "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR")
HANDOVER = ("CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID")


def read_line(sock, deadline):
    buf = b""
    while not buf.endswith(b"\n"):
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        sock.settimeout(left)
        chunk = sock.recv(65536)
        if not chunk:
            return None
        buf += chunk
    return json.loads(buf)


def main():
    t0 = time.monotonic()
    event = sys.argv[1] if len(sys.argv) > 1 else "?"
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    # Long texts are cut before they leave: the helper needs only a prompt's start and a reply's end (does it ask?).
    for key, keep_end in (("prompt", False), ("last_assistant_message", True)):
        text = data.get(key)
        if isinstance(text, str) and len(text) > 2000:
            data[key + "_length"] = len(text)
            data[key] = text[-2000:] if keep_end else text[:2000]
    env = {name: name in os.environ for name in ENV_NAMES}
    msg = {"type": "hook", "event": event, "input": data, "envNames": env,
           "hookArgs": sys.argv[2:], "python": sys.version.split()[0], "hookPid": os.getpid(), "hookPpid": os.getppid()}
    # The session's message socket and token go to the helper's memory over its 0600 socket, never to a file (rule 8).
    msg["handover"] = {name: os.environ.get(name) for name in HANDOVER if os.environ.get(name)}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(DEADLINE_S)
        sock.connect(CTL)
        sock.sendall((json.dumps(msg) + "\n").encode())
        first = read_line(sock, t0 + DEADLINE_S)
        if not isinstance(first, dict):
            return
        reply = first
        if first.get("wait") and event == "Stop":
            reply = read_line(sock, time.monotonic() + STOP_WAIT_S)
            if not isinstance(reply, dict):
                return
        output = reply.get("output")
        if output is not None:
            sys.stdout.write(json.dumps(output))
    finally:
        sock.close()


try:
    main()
except Exception:  # noqa: BLE001 - a hook never blocks or breaks a session by crashing
    pass
sys.exit(0)
