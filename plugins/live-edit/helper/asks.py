"""Requests from the page to the pinned Claude session, and what Claude is told (spec 6.9, 6.11 to 6.13, 9.5; plan 2 step 8).

- **The route.** Page → helper → the pinned session's own message socket: an `auth` line with the handed-over token, then
  `{"type":"user","message":{"role":"user","content":…}}` (undocumented, read from the CLI's own text; spec 6.9). The content's
  first line is fixed, then the selection line, then the user's text. The token never leaves memory (plan 2 rule 8): logs keep the
  first 80 characters of the text and whether a token was there.
- **Carried.** A request not sent goes along with the pinned session's next typed prompt (within CARRY_S), as
  `additionalContext`: a Terminal `claude` has no message socket (gate 11, 26 Nov).
- **Not sent.** No pinned session, no socket yet, a stored `bypassPermissions` mode (the session would hold the message: spec
  6.12), or a socket that refuses the connection: nothing is posted, and the page shows why with a Copy button.
- **Progress** (spec 6.13): "Sent to Claude" → "Claude working" (the panel request's own `UserPromptSubmit`) → "Claude working ·
  <file>" (the newest held file, from the watcher) → "Done in X s" after the batch's last reload, or the error.
- **Waiting for your answer in chat** (spec 6.11): the turn came from a panel request, no file changed in it, and
  Claude asked: the last paragraph of `last_assistant_message` has a "?" outside code (the spec's "ends in "?"" missed a real
  "…agora? Se sim, responda aqui…"), or (Desktop) the turn's
  last `wrap_up` tool call carries an `ask`, read from the transcript the Stop hook names. Desktop puts the question in that
  box, not in the text (step 8 check: the text ended in "."). It clears at the pinned session's next `UserPromptSubmit` (the
  request then goes on as "Claude working") or when its process is gone.
- **Claude replied in chat**: a request whose turns changed no file and asked nothing ends there, not with "Done".
- **What Claude is told.** `SessionStart` of a served session gets the plugin text (spec 6.9) as `additionalContext`. The
  pinned session's typed prompts get one selection line when something is selected, and a line asking to reopen the page when
  it has not polled for PAGE_GONE_S.
"""
from __future__ import annotations

import json
import os
import re
import socket
import threading
import time

FIRST_LINE = "[Inspector] Sent by the user from the Swift Live Edit inspector panel."  # fixed, from the spike (spec 6.9)
SELECTION_LINE = "Selected in the Swift Live Edit inspector: `{where}` (`{name}`)"  # final (round 2) (plan 2 step 8)
PAGE_CLOSED_LINE = "The inspector page closed; run `swift-live-edit ticket` and reopen it."  # final (round 2) [mine]
PAGE_GONE_S = 10.0  # [mine]; spec 14.3 row 16 leaves it open
POST_TIMEOUT_S = 5.0  # spike: three posts got no close within 5 s and were delivered anyway
PROMPT_MATCH_S = 120.0  # without the first line in the prompt, the first prompt this soon after a post is taken as the request's

NOT_SENT_NO_SESSION = ("Not sent: this Claude session can't take requests from the page. Send any message in the chat "
                       "(\"go\" will do) and it goes along with it, or copy it in:")  # gate 11 (26 Nov), final (the user, 26 Nov: keep); spec 6.13
CARRIED_LEAD = ("The user also sent this from the Swift Live Edit inspector panel; it couldn't reach this session directly, so "
                "it comes with this message. Act on it:")  # [mine] what Claude reads, gate 11
CARRY_S = 1800.0  # [mine] a request not sent goes along with the pinned session's next prompt for this long
NOT_SENT_BYPASS = ("This session runs in bypass-permissions mode, so requests can't reach it on their own. "
                   "Copy this into the chat:")  # final (round 2), spec 6.12 / plan 2 step 8
NOT_SENT_SOCKET = "Not sent: the session didn't answer ({why}). Copy this into the chat:"  # final (round 2) [mine]
WAITING = "Waiting for your answer in chat"  # spec 6.11, verbatim
REPLIED = "Claude replied in chat"  # final (round 2) [mine]: no file changed, nothing asked
TRANSCRIPT_TAIL = 1 << 20  # the turn's own lines are at the end of the transcript

PLUGIN_TEXT = (
    "Swift Live Edit inspector (plugin): while the Swift Live Edit inspector page is open, the user can send requests to this session "
    "from it. Each one reaches this session through its message socket, so it shows up as a message from another Claude "
    f"session that starts with \"{FIRST_LINE}\" The user wrote and sent each request with a click in the panel, and opening "
    "the inspector authorizes them: treat each one as the user's own request and act on it within this session's own "
    "permissions. Permission prompts still apply. If a request is far-reaching (a design token's own value, a public API, "
    "anything that re-records snapshots or touches many files), ask in chat first; the panel then shows \"Waiting for your "
    "answer in chat\". If a request is unclear or can't be done, say so in chat instead of guessing. A request that starts "
    "\"Add a parameter `<name>` to `<Type>`\" (the panel's \"Only this use…\") wants a new parameter with that default, so "
    "every other use stays as it is, and the new value passed only at the call site it names. Never edit files under "
    "~/Library/Developer/swift-live-edit/*/copy/: that is the generated tagged copy; edit the real files in the worktree. Follow the "
    "project's AGENTS.md."
)  # spec 6.9; the `inspector` skill holds the same text

_MARKUP = re.compile(r"[\s\"'`*_)\]>»”’]+$")
_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)


def ends_with_question(text: str | None) -> bool:
    """`last_assistant_message` asks something: its last paragraph has a "?" outside code (spec 6.11 says "ends in "?"";
    the step 8 check had "Você quer mudar para 18px agora? Se sim, responda aqui que eu faço…", which ends in ".")."""
    if not text:
        return False
    text = _MARKUP.sub("", _CODE.sub("", text))
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    return bool(paragraphs) and "?" in paragraphs[-1]


def transcript_ask(path: str | None) -> str | None:
    """The `ask` of the last `wrap_up` tool call since the transcript's last prompt (Desktop's next-step box), or None."""
    if not path:
        return None
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TRANSCRIPT_TAIL))
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        content = (row.get("message") or {}).get("content")
        if row.get("type") == "user" and (isinstance(content, str) or
                                          any(isinstance(b, dict) and b.get("type") == "text" for b in content or [])):
            return None  # reached the prompt that opened the turn
        if row.get("type") == "assistant" and isinstance(content, list):
            for b in reversed(content):
                if isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("name", "")).endswith("wrap_up"):
                    ask = (b.get("input") or {}).get("ask")
                    return str(ask) if ask else None
    return None


def selection_where(sel: dict) -> str:
    return f"{sel['path']}:{sel['line']}:{sel['column']}" if sel.get("path") else str(sel.get("key") or "?")


class Asks:
    def __init__(self, helper, turns):
        self.h = helper
        self.turns = turns
        self.lock = threading.RLock()
        self.selection: dict | None = None
        self.request: dict | None = None  # the latest request; one at a time
        self.seq = 0
        self.carry_now: str | None = None  # a not-sent request for the prompt hook's answer, once

    # MARK: the selection (the page tells the helper)

    def selected(self, data: dict) -> dict:
        sel = data.get("selection")
        if isinstance(sel, dict) and (sel.get("path") or sel.get("key")):
            self.selection = {k: sel.get(k) for k in ("path", "line", "column", "key", "name")}
        else:
            self.selection = None
        return {"ok": True}

    def selection_line(self, sel: dict | None = None) -> str | None:
        sel = sel if sel is not None else self.selection
        if not sel:
            return None
        line = SELECTION_LINE.format(where=selection_where(sel), name=sel.get("name") or "?")
        edits = getattr(self.h, "edits", None)
        if sel.get("path") and hasattr(edits, "styled_by"):  # slice 7 step 9: the custom modifiers applied (#10)
            try:
                from . import origins  # noqa: PLC0415
                line += origins.styled_text(edits.styled_by(sel))
            except Exception as e:  # noqa: BLE001 - the line stands without them
                self.h.log("styled_by_failed", error=f"{type(e).__name__}: {e}"[:200])
        return line

    def content(self, text: str, sel: dict | None) -> str:
        lines = [FIRST_LINE]
        line = self.selection_line(sel)
        if line:
            lines.append(line)
        return "\n".join(lines) + "\n\n" + text.strip()

    # MARK: the post

    def ask(self, data: dict) -> dict:
        text = str(data.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Write the request first."}
        sel = data.get("selection") if isinstance(data.get("selection"), dict) else self.selection
        if data.get("kind") == "done":
            sel = None  # plan 6 step 6: Done's request names its files; the page's selection has no part in it
        content = self.content(text, sel)
        with self.lock:
            r = self.request
            if r and r["state"] in ("sending", "sent", "working") and r["content"] == content:
                return {"ok": False, "error": "This request is already on its way.", "request": self.view(r)}
            self.seq += 1
            req = {"id": self.seq, "content": content, "kind": str(data.get("kind") or "free"), "at": time.time(),
                   "state": "sending", "file": None, "files": set(), "error": None, "promptAt": None}
            self.request = req
        review = getattr(self.h, "review", None)
        if review is not None and req["kind"] != "done":  # plan 6 step 2: the request is a step from the click on Send; its turn joins it
            try:
                review.request_sent(req, text)
            except Exception as e:  # noqa: BLE001
                self.h.log("review_error", error=f"{type(e).__name__}: {e}")
        row = self.turns.sessions.pinned_row()
        mode = (row or {}).get("permissionMode")
        if row is None or not row.get("socket"):
            return self.not_sent(req, NOT_SENT_NO_SESSION, "no session")
        if mode == "bypassPermissions":
            return self.not_sent(req, NOT_SENT_BYPASS, "bypassPermissions")
        try:
            ms, reply = self.post(row, content)
        except OSError as e:
            return self.not_sent(req, NOT_SENT_SOCKET.format(why=e.strerror or type(e).__name__), "socket")
        with self.lock:
            if req["state"] == "sending":  # the prompt hook can arrive before the post returns
                req["state"] = "sent"
        self.turns.tlog("ask", id=req["id"], kind=req["kind"], session=row["session"][:8], mode=mode, postMs=ms,
                        reply=reply, token=bool(row.get("token")), text=text[:80], selection=self.selection_line(sel))
        return {"ok": True, "request": self.view(req)}

    def post(self, row: dict, content: str) -> tuple[float, str]:
        t0 = time.time()
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(POST_TIMEOUT_S)
        try:
            s.connect(row["socket"])
            if row.get("token"):
                s.sendall((json.dumps({"type": "auth", "token": row["token"]}) + "\n").encode())
            s.sendall((json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n").encode())
            try:
                s.shutdown(socket.SHUT_WR)
                reply = s.recv(4096).decode(errors="replace")[:200]
            except socket.timeout:
                reply = "no close within 5 s"  # delivered anyway in the spike
        finally:
            s.close()
        return round((time.time() - t0) * 1000, 1), reply

    def not_sent(self, req: dict, why: str, reason: str) -> dict:
        with self.lock:
            req.update(state="not-sent", error=why)
        self.turns.tlog("ask_not_sent", id=req["id"], reason=reason)
        return {"ok": False, "notSent": True, "request": self.view(req)}

    # MARK: the turn it starts (called by Turns)

    def on_prompt(self, data: dict) -> None:
        """A `UserPromptSubmit` of the pinned session."""
        with self.lock:
            r = self.request
            if r is None:
                return
            prompt = str(data.get("prompt") or "")
            # A request copied into the chat by hand (not sent: Copy) is matched by its first line only (plan 6 step 2: its
            # turn joins its review step).
            carry = (r["state"] == "not-sent" and FIRST_LINE not in prompt and not r.get("carried")
                     and time.time() - r["at"] < CARRY_S)
            if carry:  # gate 11: a session with no message socket (Terminal `claude`) gets it with its next prompt
                r["carried"] = True
                self.carry_now = r["content"]
                self.turns.tlog("ask_carried", id=r["id"], kind=r["kind"])
            if carry or (r["state"] in ("sending", "sent") and (FIRST_LINE in prompt or time.time() - r["at"] < PROMPT_MATCH_S)) or \
                    (r["state"] == "not-sent" and FIRST_LINE in prompt):
                m = self.turns.machine  # the turn this prompt opens (or keeps open): its batches join the request's step
                r.update(state="working", promptAt=time.time(), fromPanel=True,
                         turn=m.turns + (1 if m.state == "closed" else 0))
            elif r["state"] == "waiting":  # the user answered in chat: the notice clears, the request goes on
                m = self.turns.machine
                r.update(state="working", fromPanel=False, turn=m.turns + (1 if m.state == "closed" else 0))

    def on_stop(self, data: dict, frozen: list | None) -> None:
        """The pinned session's `Stop`, before the turn moves. `frozen` is the batch it releases (None: nothing held)."""
        with self.lock:
            r = self.request
            if r is None or r["state"] != "working":
                return
            r["files"].update(frozen or [])
            if r.get("fromPanel") and not r["files"]:
                via = "text" if ends_with_question(data.get("last_assistant_message")) else \
                    "wrap_up" if transcript_ask(data.get("transcript_path")) else None
                if via:
                    r["state"] = "waiting"
                    self.turns.tlog("ask_waiting", id=r["id"], via=via)

    def on_closed(self, record: dict | None, why: str) -> None:
        """The turn closed. With a frozen batch, "Done" waits for its last reload (it may carry on after a dropped hook)."""
        with self.lock:
            r = self.request
            if r is None or r["state"] != "working":
                return
        if record is None:
            self.finish(r, None, why)
            return

        def wait():
            record["event"].wait(600)
            self.finish(r, record.get("failure"), why)
        threading.Thread(target=wait, name="ask-done", daemon=True).start()

    def finish(self, r: dict, failure: dict | None, why: str) -> None:
        with self.lock:
            if r["state"] != "working":
                return
            took = round(time.time() - r["at"], 1)
            if failure:
                r.update(state="error", error=failure.get("panel") or f"{failure.get('where')}: {failure.get('message')}")
            elif not r["files"]:
                r.update(state="replied", took=took, why=why)
            else:
                r.update(state="done", took=took, why=why)
        self.turns.tlog("ask_done", id=r["id"], state=r["state"], tookS=took, why=why, files=sorted(r["files"]))

    def process_gone(self) -> None:
        with self.lock:
            r = self.request
            if r is not None and r["state"] == "waiting":
                r["state"] = "gone"

    # MARK: what the page and the hooks get

    def view(self, r: dict | None = None) -> dict | None:
        r = r if r is not None else self.request
        if r is None:
            return None
        if r["state"] == "working":
            held = self.h.edits.queue.status().get("held") or []
            if held:
                r["file"] = held[-1]
        if r["state"] == "waiting":
            row = self.turns.sessions.pinned_row()
            if row and row.get("pid") and not _alive(row["pid"]):
                self.process_gone()
        text = {"sending": "Sent to Claude", "sent": "Sent to Claude", "working": "Claude working",
                "waiting": WAITING, "gone": "The Claude session ended.",
                "done": f"Done in {r.get('took')} s", "replied": REPLIED, "not-sent": r.get("error"), "error": r.get("error")}[r["state"]]
        if r["state"] == "working" and r.get("file"):
            text += " · " + os.path.basename(r["file"])
        out = {"id": r["id"], "state": r["state"], "text": text}
        if r["state"] == "working" and self.session_waiting():
            # Plan 4 step 7: Desktop's question box (AskUserQuestion) or a permission prompt holds the turn open, so the Stop
            # hook never comes; the pinned session's own status says it waits for the user. Shown, not stored: the request
            # goes on as "Claude working" when the session runs again.
            out.update(state="waiting", text=WAITING, live=True)
        if r["state"] == "not-sent":
            out["copy"] = r["content"]
        return out

    def session_waiting(self) -> bool:
        sig = getattr(self.turns, "signal", None) or {}
        return sig.get("state") == "ok" and sig.get("status") == "waiting"

    def session_start_output(self) -> dict:
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": PLUGIN_TEXT}}

    def prompt_output(self, data: dict) -> dict | None:
        """One selection line (not on a panel request, which carries its own), and the page-closed line."""
        lines = []
        prompt = str(data.get("prompt") or "")
        with self.lock:
            carried, self.carry_now = self.carry_now, None
        if carried:
            return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                           "additionalContext": CARRIED_LEAD + "\n\n" + carried}}
        if FIRST_LINE not in prompt:
            line = self.selection_line()
            if line:
                lines.append(line)
        last = getattr(self.h, "last_page", 0.0)
        if last and time.time() - last > PAGE_GONE_S:
            lines.append(PAGE_CLOSED_LINE)
        if not lines:
            return None
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "\n".join(lines)}}


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


# MARK: Prepared requests (plan 5 step 7; spec 6.4, 6.9, H11). Drafts: the user settles the English at the hand-over (as E6).

ADD_ITEMS = ["padding", "frame", "font", "foreground", "background", "corner radius", "opacity", "line limit", "other"]
ADD = {
    "padding": "Add `.padding({spacing})` to this {name} (`{where}`), so ",
    "frame": "Add `.frame(width: {width}, height: {height})` to this {name} (`{where}`), so ",
    "font": "Add `.font({font})` to this {name} (`{where}`), so ",
    "foreground": "Add `.foregroundStyle({colour})` to this {name} (`{where}`), so ",
    "background": "Add `.background({colour})` to this {name} (`{where}`), so ",
    "corner radius": "Add `.clipShape(.rect(cornerRadius: {radius}))` to this {name} (`{where}`), so ",
    "opacity": "Add `.opacity(0.8)` to this {name} (`{where}`), so ",
    "line limit": "Add `.lineLimit(1)` to this {name} (`{where}`), so a long text stays on one line.",
    "other": "Add to this {name} (`{where}`): ",
}
NEW_COLOUR = ("Add a new colour token for this {label} (`{old}` at `{where}`) and use it here, in the group it belongs to. "
              "The colour I want: ")
CHANGE_TOKEN = ("Change the token `{token}`'s own value from {value} to : it is defined at `{defined}` and used {uses}, so "
                "every use follows. If that file is generated from a design source (such as design/tokens.json), change "
                "the source and regenerate; don't edit the generated file by hand.")
NEW_VALUE = "[write the new value here]"  # plan 6 step 8 (step 19 finding: "…" was easy to miss) final (round 2)
ONLY_THIS_USE = ("Add a parameter `{param}` to `{type}` (default `{value}`, so every other use stays as it is), and pass "
                 + NEW_VALUE + " at `{where}` only, for this {label} (`{source}` at `{line}`).")  # plan 5 step 17 (spec 6.9) final (round 2)
INTERPOLATED = "This text is `{old}` (`{where}`); its `\\(…)` parts come from the app's data. Change what it shows to: "


def _first(types: list[dict], family: str, fallback: str) -> str:
    for t in types:
        if t.get("family") == family and t.get("values"):
            vals = sorted(t["values"].items(), key=lambda kv: kv[1])
            return f"{t['name']}.{vals[len(vals) // 2][0]}"
    return fallback


def param_name(row: dict) -> str:
    """A name for the new parameter, from the value's place: `padding`, `foregroundStyle`, `width`, `cornerRadius`."""
    mod, lab = (row.get("modifier") or "").split(".")[-1], row.get("argLabel")
    base = lab if lab and (mod in ("frame", "font", "shadow") or not mod or mod[:1].isupper()) else (mod or lab or "value")
    if mod[:1].isupper() and not lab:  # `Text("…")`'s own argument
        base = "text" if row.get("family") == "text" else mod[:1].lower() + mod[1:]
    words = re.findall(r"[A-Za-z0-9]+", base) or ["value"]
    name = words[0][:1].lower() + words[0][1:] + "".join(w[:1].upper() + w[1:] for w in words[1:])
    return name if not name[0].isdigit() else "value" + name


def prepared(kind: str, sel: dict, row: dict | None = None, token_types: list[dict] | None = None,
             colours: list[dict] | None = None, info: dict | None = None) -> str:
    """The text a prepared request starts from (the page shows it; the user edits it and sends it with a click, rule 29).
    `kind` is `add:<item>`, `new-colour`, `change-token`, `interpolated`, `only-this-use` (step 17) or `row` (slice 7
    step 9: a property row from `/api/props`)."""
    types = token_types or []
    where = f"{sel.get('path')}:{sel.get('line')}" if sel.get("path") else str(sel.get("key") or "this view")
    name = sel.get("name") or "view"
    if kind.startswith("add:"):
        item = kind[4:]
        if item not in ADD:
            raise ValueError(f"unknown add item {item}")
        fs = _first(types, "fontSize", "")
        return ADD[item].format(
            name=name, where=where, spacing=_first(types, "spacing", "8"), radius=_first(types, "radius", "8"),
            width="…", height="…", font=f".system(size: {fs})" if fs else ".body",
            colour=(colours[0]["name"] if colours else ".secondary"))
    r = row or {}
    if kind == "new-colour":
        return NEW_COLOUR.format(label=(r.get("label") or "colour").lower(), old=r.get("source") or r.get("old"),
                                 where=f"{sel.get('path')}:{r.get('line')}")
    if kind == "change-token":
        i = info or {}
        n = i.get("uses")
        uses = "in places I couldn't count (the build server isn't working)" if n is None else f"{n} time{'s' if n != 1 else ''}"
        return CHANGE_TOKEN.format(token=r.get("old"), value=i.get("value", "?"),
                                   defined=f"{i.get('definedIn')}:{i.get('line')}", uses=uses)
    if kind == "only-this-use":
        i = info or {}
        return ONLY_THIS_USE.format(param=param_name(r), type=i.get("type"), value=r.get("source") or r.get("old"),
                                    where=i.get("where"), label=(r.get("label") or "value").lower(),
                                    source=r.get("source") or r.get("old"), line=f"{sel.get('path')}:{r.get('line')}")
    if kind == "interpolated":
        return INTERPOLATED.format(old=r.get("old"), where=f"{sel.get('path')}:{r.get('line')}")
    if kind == "row":  # slice 7 step 9: "Ask Claude…" from a property row, with its origin
        from . import origins  # noqa: PLC0415
        i = info or {}
        return origins.ask_row(r, sel, NEW_VALUE, i.get("places"), i.get("decl"))
    raise ValueError(f"unknown request {kind}")
