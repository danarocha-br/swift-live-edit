"""Undo of the last step (plan 6 step 5; spec 9.2 "Undo", 3.7–3.8; decision I1; rule 35).

- **Snapshots** live in one private ref, `refs/live-edit/undo/<wt-id>`: each is a commit object whose tree holds the step's
  files as they were before it, and whose parent is the previous snapshot. They are written with plumbing only
  (`hash-object -w`, `update-index` and `write-tree` on a temporary index in the helper's state folder, `commit-tree`,
  `update-ref` of that one ref): the user's index, HEAD and branch are never touched. The ref and the temporary index are
  recorded in the ledger before they are first made; uninstall removes the ref by name (`git update-ref -d`).
- **When.** A panel step's files are snapshotted just before its write (`before_write`, under the tree lock); a Claude step's
  from the batch's old side (the watcher's last known text: Claude has already written), merged into the same step when one
  turn is released in parts. A snapshot whose write is then refused is left in the chain and never offered.
- **Undo** takes back the last step only: each file is compared with what the step left (refused with its name if it changed
  since), written back with a compare and swap, and handed to the apply queue as a change of its own, so the app reloads it.
  A file the step created is removed, only if its content is still the step's. The step leaves the review.
- **One step deep** (9.2): after an undo nothing more can be undone until the next step. The history closes on a branch switch,
  at Done, and when anything other than a step changes one of the last step's files (`/rewind` included).
- Every git command goes through `git()`, which logs it (risk 1).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from .ledger import Ledger
from .paths import worktree_id

REF_PREFIX = "refs/live-edit/undo/"
NOTHING = "Nothing to undo."  # final (round 1)
CHANGED_SINCE = "Can't undo: `{file}` changed after this edit"  # final (round 1) (plan 6 step 5)
TURN_OPEN = "Can't undo while Claude is working on `{file}`. Try again when it finishes."  # final (round 1) [mine] (risk 4)
UNDONE = "Undid the last step: {files}"  # final (round 1) [mine]
CLOSED = {  # why the history closed, for the log and the page (final, the user round 1)
    "branch": "Undo is off: the branch changed.",
    "done": "Undo is off: the session was committed.",
    "outside": "Undo is off: a file of the last step changed outside the panel.",
    "undone": "Nothing more to undo: Undo goes back one step only.",
    # "cleared" (slice 9 step 6) has no sentence: the step left the review, and Undo hides with nothing to say.
}
GIT_TIMEOUT_S = 15.0
IDENTITY = {"GIT_AUTHOR_NAME": "live-edit", "GIT_AUTHOR_EMAIL": "live-edit@localhost",
            "GIT_COMMITTER_NAME": "live-edit", "GIT_COMMITTER_EMAIL": "live-edit@localhost"}


def sha(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def git_ref_entry(worktree: Path, ref: str) -> str:
    """How the ledger names a ref: the worktree it lives in, then the ref."""
    return f"{worktree}#{ref}"


class Undo:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.RLock()
        self.pending: dict | None = None  # a panel step's snapshot, taken before its write, until its step id is known

    # MARK: where things are

    def wt(self) -> Path:
        return Path(self.h.worktree)

    def wid(self) -> str:
        return worktree_id(self.wt())

    def ref(self) -> str:
        return REF_PREFIX + self.wid()

    def folder(self) -> Path:
        return self.h.paths.state / "undo"

    def index_file(self) -> Path:
        return self.folder() / f"{self.wid()}.index"

    def state_file(self) -> Path:
        return self.folder() / f"{self.wid()}.json"

    # MARK: git, through one door

    def git(self, *args: str, stdin: bytes | None = None, temp_index: bool = False, ok: tuple[int, ...] = (0,),
            raw: bool = False) -> str:
        env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", **IDENTITY}
        if temp_index:
            env["GIT_INDEX_FILE"] = str(self.index_file())
        cmd = ["git", "-C", str(self.wt()), *args]
        t0 = time.time()
        p = subprocess.run(cmd, input=stdin, capture_output=True, env=env, timeout=GIT_TIMEOUT_S)
        self.h.log("undo_git", cmd=list(args[:2]), tempIndex=temp_index, code=p.returncode,
                   ms=round((time.time() - t0) * 1000))
        if p.returncode not in ok:
            raise RuntimeError(p.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
        out = p.stdout.decode("utf-8", "replace")
        return out if raw else out.strip()

    def ensure_recorded(self) -> None:
        """The ref and the temporary index go in the ledger before they first exist (3.8; slice 4 hand-over §3)."""
        ledger = Ledger(self.h.paths)
        if not self.folder().is_dir():
            ledger.make_dir(self.folder(), 0o700, note="slice 6 undo state")
        entry = git_ref_entry(self.wt(), self.ref())
        ledger.remember("git-ref", entry, "slice 6 undo snapshots")
        ledger.remember("file", self.index_file(), "slice 6 undo: the temporary index")

    # MARK: the state (one step deep)

    def state(self) -> dict | None:
        try:
            return json.loads(self.state_file().read_text())
        except (OSError, ValueError):
            return None

    def save(self, st: dict | None) -> None:
        self.folder().mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.state_file()
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(st, f)
        os.replace(tmp, path)

    def view(self) -> dict:
        st = self.state() or {}
        if st.get("step") and not st.get("closed"):
            return {"can": True, "step": st["step"], "files": sorted(st["files"])}
        return {"can": False, "why": CLOSED.get(st.get("closed")) if st.get("closed") else None}

    # MARK: snapshots

    def snapshot(self, before: dict[str, str | None], label: str) -> str:
        """A commit in the private ref holding `before` (rel → text, None: the file didn't exist; absent files are left out
        of the tree). Returns the commit's id."""
        with self.lock:
            self.ensure_recorded()
            self.git("read-tree", "--empty", temp_index=True)
            for rel, text in sorted(before.items()):
                if text is None:
                    continue
                blob = self.git("hash-object", "-w", "--stdin", stdin=text.encode("utf-8"))
                self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}", temp_index=True)
            tree = self.git("write-tree", temp_index=True)
            parent = self.git("rev-parse", "-q", "--verify", self.ref() + "^{commit}", ok=(0, 1))
            args = ["commit-tree", tree, "-m", label] + (["-p", parent] if parent else [])
            commit = self.git(*args)
            self.git("update-ref", self.ref(), commit, *( [parent] if parent else []))
            return commit

    def blob_text(self, commit: str, rel: str) -> str:
        return self.git("cat-file", "blob", f"{commit}:{rel}", raw=True)

    # MARK: the reporters

    def before_write(self, rels: list[str]) -> None:
        """Just before a panel write, under the tree lock: the files as they are now."""
        try:
            before = {}
            for rel in rels:
                p = self.wt() / rel
                before[rel] = p.read_text(encoding="utf-8") if p.is_file() else None
            self.pending = {"before": before, "commit": self.snapshot(before, "Swift Live Edit undo: before a panel edit")}
        except Exception as e:  # noqa: BLE001  a snapshot that fails leaves the step without undo, never stops the edit
            self.pending = None
            self.h.log("undo_error", where="before_write", error=f"{type(e).__name__}: {e}")

    def panel_step(self, step: dict | None) -> None:
        """The panel's write landed and became `step` (or was refused: `step` None)."""
        pending, self.pending = self.pending, None
        if step is None or pending is None:
            return
        after = {}
        for rel in pending["before"]:
            p = self.wt() / rel
            after[rel] = sha(p.read_text(encoding="utf-8")) if p.is_file() else None
        self.took(step["id"], pending["commit"], pending["before"], after)

    def claude_step(self, step: dict, entries: list[dict]) -> None:
        """A turn's batch became (or joined) `step`: the old side is the snapshot, the new side what the step left."""
        try:
            st = self.state() or {}
            before = {e["rel"]: e.get("old") for e in entries}
            after = {e["rel"]: sha(e.get("new")) for e in entries}
            if st.get("step") == step["id"] and not st.get("closed"):
                # The same step again (a turn released in parts): files it already had keep their first old side.
                prev_before = {rel: (None if not st["present"][rel] else self.blob_text(st["commit"], rel))
                               for rel in st["files"]}
                before = {**before, **prev_before}
                after = {**{rel: st["after"][rel] for rel in st["files"]}, **after}
            commit = self.snapshot(before, f"Swift Live Edit undo: before step {step['id']}")
            self.took(step["id"], commit, before, after)
        except Exception as e:  # noqa: BLE001
            self.h.log("undo_error", where="claude_step", error=f"{type(e).__name__}: {e}")

    def took(self, step_id: int, commit: str, before: dict, after: dict) -> None:
        with self.lock:
            self.save({"step": step_id, "commit": commit, "files": sorted(before),
                       "present": {r: before[r] is not None for r in before}, "after": after, "at": time.time()})
        review = getattr(self.h, "review", None)
        if review is None:
            return
        # Slice 9 step 6 (#36 Q1): the review keeps the step's files as they were, to clear it when they come back so.
        try:
            review.base(step_id, {rel: sha(text) for rel, text in before.items()})
            if any(step_id in ids for ids in review.clear_reverted(after).values()):
                self.close("cleared")  # its change is gone from the review, so there is nothing to undo
        except Exception as e:  # noqa: BLE001  the review never stops an edit
            self.h.log("undo_error", where="took", error=f"{type(e).__name__}: {e}")

    def outside(self, files: list[str]) -> None:
        """A change no step made: the history closes if it touches the last step's files (9.2)."""
        st = self.state()
        if st and not st.get("closed") and set(files) & set(st.get("files") or []):
            self.close("outside")

    def close(self, why: str) -> None:
        with self.lock:
            st = self.state()
            if st is None or st.get("closed"):
                return
            st["closed"] = why
            self.save(st)
        self.h.log("undo_closed", why=why)

    def delete_ref(self) -> None:
        """Done (step 6): the history goes, with a `removed` ledger line first."""
        with self.lock:
            if self.git("rev-parse", "-q", "--verify", self.ref(), ok=(0, 1)):
                Ledger(self.h.paths).record("removed", git_ref_entry(self.wt(), self.ref()), "Done: undo history closed")
                self.git("update-ref", "-d", self.ref())
            if self.index_file().exists():
                Ledger(self.h.paths).forget(self.index_file(), "Done: undo history closed")
            self.index_file().unlink(missing_ok=True)
            self.state_file().unlink(missing_ok=True)

    # MARK: undo

    def undo(self, _data: dict | None = None) -> dict:
        edits = self.h.edits
        with self.lock:
            st = self.state()
            if not st or not st.get("step") or st.get("closed"):
                why = CLOSED.get((st or {}).get("closed")) if st else None
                return {"ok": False, "error": why or NOTHING}
            q = edits.queue
            turn_open = edits.turn_open() if hasattr(edits, "turn_open") else False
            for rel in st["files"]:
                if turn_open or (q is not None and q.is_held(rel)):
                    return {"ok": False, "error": TURN_OPEN.format(file=rel)}
            wt = self.wt()
            with edits.tree_lock:
                now = {}
                for rel in st["files"]:
                    p = wt / rel
                    now[rel] = p.read_text(encoding="utf-8") if p.is_file() else None
                    if sha(now[rel]) != st["after"].get(rel):
                        return {"ok": False, "error": CHANGED_SINCE.format(file=rel)}
                back = {rel: (self.blob_text(st["commit"], rel) if st["present"][rel] else None) for rel in st["files"]}
                batch = []
                for rel in st["files"]:
                    p = wt / rel
                    if sha(p.read_text(encoding="utf-8") if p.is_file() else None) != sha(now[rel]):  # compare and swap
                        return {"ok": False, "error": CHANGED_SINCE.format(file=rel)}
                    if back[rel] is None:
                        p.unlink(missing_ok=True)
                    else:
                        tmp = p.with_name(f".{p.name}.live-edit-undo")
                        tmp.write_text(back[rel], encoding="utf-8")
                        os.replace(tmp, p)
                    edits.known[rel] = back[rel]
                    if back[rel] is None:
                        edits.mtimes.pop(rel, None)
                    else:
                        edits.mtimes[rel] = os.stat(p).st_mtime_ns
                    batch.append({"rel": rel, "old": now[rel], "new": back[rel], "undo": True})
            st["closed"] = "undone"
            self.save(st)
        review = getattr(self.h, "review", None)
        if review is not None:
            review.undone(st["step"])
        if q is not None:
            q.add_files(batch)  # reloaded like any change; the review knows it's an undo, not drift
        text = UNDONE.format(files=", ".join(f"`{r}`" for r in st["files"]))
        edits.lines.append({"text": text, "ok": True, "at": time.time()})
        self.h.log("undo", step=st["step"], files=st["files"])
        return {"ok": True, "line": text, "step": st["step"], "files": st["files"]}


def remove_ref(entry: str, dry_run: bool = False) -> dict:
    """Uninstall: a recorded ref, removed by name. Returns {path, exists}."""
    wt, _, ref = entry.partition("#")
    if not ref.startswith(REF_PREFIX) or not Path(wt).is_dir():
        return {"path": entry, "exists": False}
    p = subprocess.run(["git", "-C", wt, "rev-parse", "-q", "--verify", ref], capture_output=True, text=True)
    if p.returncode != 0:
        return {"path": entry, "exists": False}
    if not dry_run:
        subprocess.run(["git", "-C", wt, "update-ref", "-d", ref], check=True, capture_output=True)
    return {"path": entry, "exists": True}


def install(helper, web) -> Undo:
    undo = Undo(helper)
    helper.undo = undo
    web.routes["/api/undo"] = undo.undo
    original_status = helper.status

    def status():
        s = original_status()
        try:
            s["undo"] = undo.view() if helper.worktree is not None else {"can": False}
        except Exception:  # noqa: BLE001
            s["undo"] = {"can": False}
        return s

    helper.status = status
    return undo
