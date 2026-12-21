"""Done (plan 6 step 6; spec 9.2 "Who commits", 9.12, 14.2 row 5; decisions I2, I3; rules 34, 36, 37).

- **What goes in** (I3): the review's session files, each ticked; the drift group, each unticked and tickable by name; the
  worktree's current branch (no new branch, 9.2). Nothing is committed before the user's click on "Commit" in that view (rule 34).
- **Who commits** (I2): Claude. The click sends a prepared request to the pinned session ("Commit these <n> files as one
  commit on <branch>: … Leave out: … Write the message as this repo does."); with no message socket the page shows it with
  Copy, as for any request (the slice 5 finding). The plugin itself never runs a git command that writes to the user's repo
  here, and never pushes (rule 34).
- **The watch.** From the click, the helper watches HEAD (read only). The commit counts once HEAD has moved on the same branch
  and the files it changed are exactly the ticked ones; then, and only then, the images and the review record are deleted
  (rule 36), the undo history closes and its ref goes with a `removed` ledger line, and the page says "Committed <short hash>
  on <branch>: <n> files". If the commit holds other files, or none comes (Claude declines, a pre-commit hook fails, the user
  cancels), nothing is cleaned: the review stays as it was.
- **The branch watch** (`routes.BranchWatch`) already reads a `commit…` reflog entry on the same branch as no switch, so
  Done's commit leaves editing on (9.2; checked by test).
"""
from __future__ import annotations

import os
import subprocess
import threading
import time

REQUEST = ("Commit these {n} file{s} as one commit on `{branch}`: {files}.{leave} Write the message as this repo does. "
           "Don't push.")  # final (round 1) (I2)
LEAVE_OUT = " Leave out: {files}."  # final (round 1)
COMMITTED = "Committed {short} on `{branch}`: {n} file{s}"  # final (round 1) (plan 6 step 6)
COMMITS = " (in {k} commits)"  # final (round 1) [mine]
MISMATCH = ("A commit landed on `{branch}`, but it holds {got} instead of the {n} files asked for. Nothing was cleaned; the "
            "review stays as it was.")  # final (round 1) [mine] (risk 2)
NO_COMMIT = "No commit was made, so nothing was cleaned. The review stays as it was."  # final (round 1) [mine]
BRANCH_MOVED = "The branch changed while waiting for the commit, so nothing was cleaned."  # final (round 1) [mine]
WAITING = "Waiting for the commit…"  # final (round 1)
NOTHING = "Nothing to commit: none of this session's files differ from the last commit."  # final (round 1)
POLL_S = 0.5
GRACE_S = 15.0  # [mine] after the request's turn ends with no commit, how long before "No commit was made"
LIMIT_S = 30 * 60  # [mine] the longest the watch waits


def names(files: list[str]) -> str:
    return ", ".join(f"`{f}`" for f in files)


class Done:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.RLock()  # public() is read under it too
        self.watch: dict | None = None  # {state, files, leave, branch, head, at, line}

    def git(self, *args: str) -> str:
        env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
        p = subprocess.run(["git", "-C", str(self.h.worktree), *args], capture_output=True, text=True, env=env, timeout=10)
        return p.stdout.strip() if p.returncode == 0 else ""

    def branch(self) -> str:
        return self.git("symbolic-ref", "-q", "--short", "HEAD")

    # MARK: what goes in

    def view(self, _data: dict | None = None) -> dict:
        listed = self.h.review.files()
        out = {"ok": True, "branch": self.branch() or "(detached)",
               "files": [{"file": f["file"], "ticked": True, "added": f["added"], "removed": f["removed"]}
                         for f in listed["files"]],
               "drift": [{"file": f["file"], "ticked": False, "added": f["added"], "removed": f["removed"]}
                         for f in listed["drift"]],
               "driftTitle": listed["driftTitle"]}
        if not out["files"] and not out["drift"]:
            out["empty"] = NOTHING
        return out

    def request_text(self, files: list[str], leave: list[str], branch: str) -> str:
        return REQUEST.format(n=len(files), s="" if len(files) == 1 else "s", branch=branch, files=names(files),
                              leave=LEAVE_OUT.format(files=names(leave)) if leave else "")

    # MARK: the click

    def commit(self, data: dict) -> dict:
        """the user's click on "Commit" (rule 34). `files`: the ticked names, checked against the review again here."""
        view = self.view()
        listed = {f["file"] for f in view["files"]} | {f["file"] for f in view["drift"]}
        files = sorted({str(f) for f in data.get("files") or []})
        if not files:
            return {"ok": False, "error": "Tick at least one file."}  # final (round 1)
        unknown = [f for f in files if f not in listed]
        if unknown:
            return {"ok": False, "error": f"Not in the review: {names(unknown)}"}  # final (round 1)
        leave = sorted(listed - set(files))
        branch = self.branch()
        if not branch:
            return {"ok": False, "error": "This worktree isn't on a branch, so Done can't commit here."}  # final (round 1)
        text = self.request_text(files, leave, branch)
        with self.lock:
            if self.watch and self.watch["state"] == "waiting":
                return {"ok": False, "error": "Already waiting for this commit.", "done": self.public()}  # final (round 1)
            self.watch = {"state": "waiting", "files": files, "leave": leave, "branch": branch,
                          "head": self.git("rev-parse", "HEAD"), "at": time.time(), "line": WAITING, "turnEndedAt": None}
        asks = self.h.turns.asks
        sent = asks.ask({"text": text, "kind": "done"})
        self.h.log("done_click", files=len(files), leave=len(leave), sent=bool(sent.get("ok")),
                   notSent=bool(sent.get("notSent")))
        with self.lock:
            self.watch["requestId"] = (sent.get("request") or {}).get("id")
        threading.Thread(target=self.loop, name="done-watch", daemon=True).start()
        return {"ok": True, "request": sent.get("request"), "notSent": bool(sent.get("notSent")), "done": self.public()}

    def cancel(self, _data: dict | None = None) -> dict:
        with self.lock:
            if self.watch and self.watch["state"] == "waiting":
                self.watch.update(state="cancelled", line=NO_COMMIT)
        return {"ok": True, "done": self.public()}

    # MARK: the watch

    def loop(self) -> None:
        while True:
            time.sleep(POLL_S)
            with self.lock:
                w = self.watch
                if w is None or w["state"] != "waiting":
                    return
            try:
                if self.check(w):
                    return
            except Exception as e:  # noqa: BLE001
                self.h.log("done_error", error=f"{type(e).__name__}: {e}")

    def check(self, w: dict) -> bool:
        """One look. True when the watch has ended."""
        now = time.time()
        branch = self.branch()
        head = self.git("rev-parse", "HEAD")
        if branch != w["branch"]:
            return self.end(w, "branch-moved", BRANCH_MOVED)
        if head and head != w["head"]:
            changed = sorted(f for f in self.git("diff", "--name-only", "--no-renames", "--relative", w["head"], head)
                             .split("\n") if f)
            k = int(self.git("rev-list", "--count", f"{w['head']}..{head}") or 0)
            if changed == w["files"]:
                return self.committed(w, head, k)
            mismatch = MISMATCH.format(branch=w["branch"], got=names(changed) or "no files", n=len(w["files"]))
            if not changed or not set(changed) < set(w["files"]):
                return self.end(w, "mismatch", mismatch, head=head, got=changed)
            # Part of the ticked files so far: Claude may be making more than one commit [mine]. The turn's end (or the
            # limit) decides.
            missing = (lambda: self.end(w, "mismatch", mismatch, head=head, got=changed))
        else:
            missing = (lambda: self.end(w, "no-commit", NO_COMMIT))
        # No (whole) commit yet: the request's turn may have ended without one (declined, a pre-commit hook failed).
        r = self.h.turns.asks.request
        if r is not None and r.get("id") == w.get("requestId") and r.get("state") in ("done", "replied", "error", "gone"):
            if w["turnEndedAt"] is None:
                w["turnEndedAt"] = now
            elif now - w["turnEndedAt"] > GRACE_S:
                return missing()
        if now - w["at"] > LIMIT_S:
            return missing()
        return False

    def end(self, w: dict, state: str, line: str, **extra) -> bool:
        with self.lock:
            w.update(state=state, line=line, endedAt=time.time(), **extra)
        self.h.log("done_end", state=state)
        return True

    def committed(self, w: dict, head: str, k: int) -> bool:
        """The commit holds exactly the ticked files: now the session closes (rule 36)."""
        undo = getattr(self.h, "undo", None)
        if undo is not None:
            undo.close("done")
            try:
                undo.delete_ref()
            except Exception as e:  # noqa: BLE001
                self.h.log("done_error", where="undo ref", error=f"{type(e).__name__}: {e}")
        images = getattr(self.h, "images", None)
        if images is not None:
            images.close(why="done")
        self.h.review.close()
        n = len(w["files"])
        line = COMMITTED.format(short=head[:7], branch=w["branch"], n=n, s="" if n == 1 else "s") + \
            (COMMITS.format(k=k) if k > 1 else "")
        self.h.edits.lines.append({"text": line, "ok": True, "at": time.time()})
        return self.end(w, "committed", line, head=head, commits=k)

    def public(self) -> dict | None:
        with self.lock:
            w = self.watch
            if w is None:
                return None
            return {k: w.get(k) for k in ("state", "line", "files", "leave", "branch", "head", "got", "commits")}


def install(helper, web) -> Done:
    done = Done(helper)
    helper.done = done
    web.routes["/api/done"] = done.view
    web.routes["/api/done/commit"] = done.commit
    web.routes["/api/done/cancel"] = done.cancel
    original_status = helper.status

    def status():
        s = original_status()
        s["done"] = done.public()
        return s

    helper.status = status
    return done
