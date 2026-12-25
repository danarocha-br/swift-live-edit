"""The review record (plan 6 step 2; spec 9.6 "Files and edit lines", 9.3 item 1).

Every step of the session, in order, kept in `state/review/<wt-id>.jsonl` (0600, the folder 0700 and in the ledger):

- `hand`: a panel write on the selected view ("Padding top `Space.s4` → `Space.s1`, `InboxView.swift:81`, by hand").
- `followed`: a panel write on a followed parameter, which lands at the caller and is named so (step 14 of plan 5).
- `metric`: a metric edited on its declaration; one step with its batch's readers (H10).
- `request`: a request sent from the panel ("+ Add", "Only this use…", free text). The turn that acts on it joins this step,
  so "Only this use" by request shows both files under one step.
- `claude`: a Claude turn typed in chat: the files of the batches its turn released (a held Xcode save in the turn is one of
  them, spec 9.3 item 1). Its edit lines come from the diff of each file before and after the batch, one per hunk (I4); the
  plugin never reads the chat (9.6).

**The session** runs until Done (step 6) deletes the record, across `/swift-live-edit:run`s and helper restarts [mine: the spec's
"session" ends at Done; a new run that dropped the steps would put the earlier edits in the drift group]. One record per
worktree.

**Appended before the answer**: a step is written (and fsynced) before the panel's answer is returned. A later change to a
step (a request's turn joining it, a second batch of the same turn) is a `join` row; `steps()` folds them. A turn is keyed by
the helper's boot time and its turn number, so a restart never joins a new turn to an old step.

**Clear on revert** (slice 9 step 6, #36 Q1): each step's files as they were before it are kept as hashes (a `base` row, from
its undo snapshot). When a file's content equals a step's base for it again, a `cleared` row takes that file out of that step
and of every later step on it; a step left with no file leaves the review. A file put back while nothing watched (git, with
Swift Live Edit stopped) clears the same way when the tree is next read (`reread`), or at the next panel write. **Runs** (#36
Q2): each `/swift-live-edit:run` writes a `run` row with the diff's counts then. Steps before the last one are an earlier run's:
the review folds them into one line per file, and step numbers (`n`) start again at 1 in each run. Ids stay unique across
the whole record (#36 Q3).
"""
from __future__ import annotations

import difflib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

from .ledger import Ledger
from .paths import worktree_id

KINDS = ("hand", "followed", "metric", "request", "claude")
BY_HAND = "by hand"  # spec 9.6, verbatim
BY_CLAUDE = "by Claude"  # final (round 1) (I4)
SNIPPET = 60  # [mine] the longest before/after shown in a Claude line
HUNK_MAX = 6  # slice 8 step 7 (#22 §5): a change of up to 6 removed and 6 added lines sends them; a bigger one, its count
HUNK_LINE = 300  # [mine] a longer line (a minified blob) is cut there, end only, so the review poll stays small
DRIFT = "Changed, but not by an edit in this session"  # final (round 1) (spec 9.6)
ALSO_OUTSIDE = "Also changed outside this session's edits"  # final (round 1) [mine]
COUNTING_OTHERS = "Counting other places…"  # final (round 1) (plan 6 step 4)
GIT_TIMEOUT_S = 10.0
RAW_MAX = 512 * 1024  # [mine] a raw diff past this is cut, and says so
FROM_EARLIER = "From an earlier run: +{a} −{r}"  # final (round 11)


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SNIPPET else text[:SNIPPET - 1] + "…"


def hand_line(label: str, before: str, after: str, file: str, line: int, *, through: str | None = None,
              at_caller: bool = False) -> dict:
    """One panel write. `through`: the followed parameter's name; its line names the caller it landed at."""
    where = f"{file}:{line}"
    if at_caller:
        text = f"{label} `{before}` → `{after}` at `{where}`, through `{through or label}`, {BY_HAND}"  # final (round 1)
    else:
        text = f"{label} `{before}` → `{after}`, `{where}`, {BY_HAND}"  # spec 9.6's example, with code marks
    return {"text": text, "file": file, "line": line, "field": label, "from": before, "to": after, "by": "hand"}


def hunk_line(text: str) -> str:
    return text if len(text) <= HUNK_LINE else text[:HUNK_LINE - 1] + "…"


def diff_lines(file: str, old: str | None, new: str | None) -> list[dict]:
    """A Claude step's lines for one file: one per hunk (I4), numbered in the new file. A one-line change says `from` →
    `to`; any other change of up to HUNK_MAX removed and HUNK_MAX added lines also sends them as `hunk` (slice 8 step 7),
    and a bigger one only its count. New and deleted files keep their one line."""
    if old == new:
        return []
    if new is None:
        return [{"text": f"`{file}` deleted {BY_CLAUDE}", "file": file, "line": 0, "by": "claude"}]  # final (round 1)
    a, b = (old or "").splitlines(), new.splitlines()
    if old is None:
        return [{"text": f"`{file}`: new file, {len(b)} lines, {BY_CLAUDE}", "file": file, "line": 1, "by": "claude"}]  # final (round 1)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        line = j1 + 1 if j2 > j1 else max(j1, 1)
        where = f"{file}:{line}"
        if tag == "replace" and i2 - i1 == 1 and j2 - j1 == 1:
            text = f"`{short(a[i1])}` → `{short(b[j1])}`, `{where}`, {BY_CLAUDE}"
            out.append({"text": text, "file": file, "line": line, "from": a[i1].strip(), "to": b[j1].strip(), "by": "claude"})
            continue
        if tag == "insert":
            text = f"`{where}`: {j2 - j1} line{'s' if j2 - j1 != 1 else ''} added {BY_CLAUDE}"  # final (round 1)
        elif tag == "delete":
            text = f"`{where}`: {i2 - i1} line{'s' if i2 - i1 != 1 else ''} removed {BY_CLAUDE}"  # final (round 1)
        else:
            text = f"`{where}`: {max(i2 - i1, j2 - j1)} lines changed {BY_CLAUDE}"  # final (round 1) (risk 3: coarse is fine)
        row = {"text": text, "file": file, "line": line, "by": "claude"}
        if i2 - i1 <= HUNK_MAX and j2 - j1 <= HUNK_MAX:  # the lines themselves, as written: indentation, tabs and all
            row["hunk"] = {"removed": [hunk_line(x) for x in a[i1:i2]], "added": [hunk_line(x) for x in b[j1:j2]]}
        out.append(row)
    return out


def others_line(out: dict) -> str:
    """ "N other places use this" (14.4 row 48) from a `reach.places` answer: the screen's own call is one of the n."""
    from . import reach  # noqa: PLC0415
    if out.get("state") == "warming":
        return COUNTING_OTHERS
    if out.get("state") != "ready":
        return out.get("reason") or reach.CANT_COUNT
    k = max(int(out["n"]) - 1, 0)
    text = ("No other place uses this" if k == 0 else  # final (round 1)
            f"1 other place uses this" if k == 1 else f"{k} other places use this")  # final (round 1)
    if out.get("previews"):
        text += f" (+ {reach.plural(int(out['previews']), 'preview')})"
    return text


def type_at(text: str, line: int) -> str | None:
    """The view type whose declaration comes last before `line` (the edited line's own type)."""
    from .components import VIEW_DECL  # noqa: PLC0415
    best = None
    for i, l in enumerate(text.split("\n"), start=1):
        if i > max(line, 1):
            break
        m = VIEW_DECL.match(l)
        if m:
            best = m.group(1)
    return best


class OtherPlaces:
    """"N other places use this" under a screen edited through a component (plan 6 step 4, rule 39): counted in the
    background, never waited on; "Counting other places…" until it comes. Kept per (file, type, file's mtime)."""

    def __init__(self, helper):
        self.h = helper
        self.lock = threading.Lock()
        self.done: dict[tuple, dict] = {}
        self.running: set[tuple] = set()

    def component_files(self) -> tuple[dict, str]:
        ctx = self.h.edits.ctx()
        cmap = json.loads((ctx.gen_state / "components.json").read_text())
        app = json.loads((ctx.gen_state / "options.json").read_text()).get("appModule", "App")
        return cmap, app

    def line_for(self, rel: str, line: int) -> dict | None:
        """None: not a component's file. Else {type, text, state}."""
        from .components import key_of  # noqa: PLC0415
        try:
            cmap, app = self.component_files()
        except (OSError, ValueError, AttributeError):
            return None
        if key_of(rel, app) not in cmap:
            return None
        ctx = self.h.edits.ctx()
        real = ctx.worktree / rel
        try:
            name = type_at(real.read_text(encoding="utf-8"), line)
            key = (rel, name, real.stat().st_mtime_ns)
        except OSError:
            return None
        if not name:
            return None
        with self.lock:
            if key in self.done:
                out = self.done[key]
                return {"type": name, "state": out.get("state"), "text": others_line(out)}
            if key not in self.running:
                self.running.add(key)
                threading.Thread(target=self.count, args=(key,), name="other-places", daemon=True).start()
        return {"type": name, "state": "warming", "text": COUNTING_OTHERS}

    def count(self, key: tuple) -> None:
        from . import reach  # noqa: PLC0415
        rel, name, _ = key
        t0 = time.time()
        try:
            ctx = self.h.edits.ctx()
            out = reach.places(self.h.edits.ensure_names(ctx), ctx.worktree, rel, name)
        except Exception as e:  # noqa: BLE001
            out = {"state": "failed", "reason": f"{type(e).__name__}: {e}"}
        with self.lock:
            self.running.discard(key)
            if out.get("state") != "warming":  # warming: asked again at the next read
                self.done[key] = out
        self.h.log("review_places", type=name, state=out.get("state"), n=out.get("n"), ms=round((time.time() - t0) * 1000))


class Review:
    def __init__(self, helper):
        self.h = helper
        self.lock = threading.RLock()
        self.boot = round(time.time(), 3)
        self.ready: set[str] = set()

    # MARK: the file

    def folder(self) -> Path:
        return self.h.paths.state / "review"

    def file(self, worktree: Path | None = None) -> Path | None:
        wt = worktree or getattr(self.h, "worktree", None)
        return None if wt is None else self.folder() / f"{worktree_id(Path(wt))}.jsonl"

    def _append(self, row: dict, worktree: Path | None = None) -> None:
        path = self.file(worktree)
        if path is None:
            return
        if str(path) not in self.ready:
            if not self.folder().is_dir():
                Ledger(self.h.paths).make_dir(self.folder(), 0o700, note="slice 6 review record")
            self.ready.add(str(path))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (json.dumps(row, ensure_ascii=False, default=str) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)

    def _rows(self, worktree: Path | None = None) -> list[dict]:
        path = self.file(worktree)
        if path is None or not path.is_file():
            return []
        rows = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # a line cut by a crash mid-write: the steps before it stand
        return rows

    # MARK: reading

    def steps(self) -> list[dict]:
        """The session's steps in order, joins folded in, cleared files taken out. Each has `n`, its number in its run,
        `earlier` when an earlier run made it, and `since`: file → the record's row where the step first changed it."""
        with self.lock:
            return self._fold(self._rows())

    @staticmethod
    def _fold(rows: list[dict]) -> list[dict]:
        out: list[dict] = []
        by_id: dict[int, dict] = {}
        runs = sum(1 for r in rows if r.get("row") == "run")
        run, n = 0, 0
        for at, r in enumerate(rows):
            kind = r.get("row")
            if kind == "step":
                n += 1
                s = {k: v for k, v in r.items() if k != "row"}
                s.update(n=n, earlier=run < runs, since=dict.fromkeys(s["files"], at))
                by_id[s["id"]] = s
                out.append(s)
            elif kind == "run":
                run, n = run + 1, 0
            elif kind == "undone" and r.get("id") in by_id:
                out.remove(by_id.pop(r["id"]))
            elif kind == "join" and r.get("id") in by_id:
                s = by_id[r["id"]]
                s["files"] = sorted(set(s["files"]) | set(r.get("files") or []))
                s["since"] = {**dict.fromkeys(s["files"], at), **s["since"]}
                s["lines"].extend(r.get("lines") or [])
                for k in ("turn", "state"):
                    if r.get(k) is not None:
                        s[k] = r[k]
            elif kind == "base" and r.get("id") in by_id:
                s = by_id[r["id"]]
                s["base"] = {**(r.get("files") or {}), **s.get("base", {})}  # a turn released in parts: the first stands
            elif kind == "cleared":
                rel = r.get("file")
                for sid in r.get("ids") or []:
                    s = by_id.get(sid)
                    if s is None:
                        continue
                    s["files"] = [f for f in s["files"] if f != rel]
                    s["lines"] = [line for line in s["lines"] if line.get("file") != rel]
                    s["since"].pop(rel, None)  # the turn may change this file again: later then, and from another text
                    s.get("base", {}).pop(rel, None)
                    if not s["files"] and not s["lines"]:
                        out.remove(by_id.pop(sid))
        return out

    def run_counts(self) -> dict[str, list]:
        """The diff's counts at the start of this run, per file, from the last `run` row."""
        with self.lock:
            counts: dict[str, list] = {}
            for r in self._rows():
                if r.get("row") == "run":
                    counts = r.get("counts") or {}
            return counts

    def outside_files(self) -> set[str]:
        """Files the watcher saw change outside every step (a save in Xcode outside a turn, a script, the separate list), in
        this run. An earlier run's outside changes are in its folded line's counts (step 10's gate: a morning's outside row
        still marked a file whose diff was only this run's step)."""
        with self.lock:
            out: set[str] = set()
            for r in self._rows():
                if r.get("row") == "run":
                    out = set()
                elif r.get("row") == "outside":
                    out.update(r.get("files") or [])
            return out

    def last(self) -> dict | None:
        steps = self.steps()
        return steps[-1] if steps else None

    # MARK: writing

    def add(self, kind: str, lines: list[dict], files: list[str], **extra) -> dict:
        if kind not in KINDS:
            raise ValueError(f"unknown step kind {kind!r}")
        with self.lock:
            # Never reused (#36 Q3): the highest id ever given, undone steps included, plus one. A late join for an undone
            # step then finds no step with its id, instead of landing on the new one.
            given = [r["id"] for r in self._rows() if r.get("row") == "step" and isinstance(r.get("id"), int)]
            step = {"id": max(given, default=0) + 1, "kind": kind, "at": round(time.time(), 3),
                    "lines": list(lines), "files": sorted(set(files)), **extra}
            self._append({"row": "step", **step})
            step["n"] = next((s["n"] for s in reversed(self.steps()) if s["id"] == step["id"]), None)
        self.h.log("review_step", id=step["id"], kind=kind, files=len(step["files"]), lines=len(step["lines"]))
        return step

    def join(self, step_id: int, lines: list[dict], files: list[str], **extra) -> None:
        with self.lock:
            self._append({"row": "join", "id": step_id, "at": round(time.time(), 3), "lines": lines, "files": sorted(set(files)),
                          **extra})

    def undone(self, step_id: int) -> None:
        """Undo took the step back (plan 6 step 5): it leaves the review."""
        with self.lock:
            self._append({"row": "undone", "id": step_id, "at": round(time.time(), 3)})

    def outside(self, files: list[str]) -> None:
        """A batch that no step made (the watcher's own, or the separate list)."""
        if not files:
            return
        with self.lock:
            self._append({"row": "outside", "at": round(time.time(), 3), "files": sorted(set(files))})

    def base(self, step_id: int, before: dict[str, str | None]) -> None:
        """A step's files as they were before it, as hashes (None: the file didn't exist), from its undo snapshot."""
        with self.lock:
            self._append({"row": "base", "id": step_id, "files": before})

    def clear_reverted(self, now: dict[str, str | None], keep: int | None = None) -> dict[str, list[int]]:
        """`now`: file → the hash of its content now (None: gone), or just before step `keep`, which then never clears. A
        file back exactly to how it was before a step clears it from that step and every later step on it (#36 Q1). Later is
        by when each step first changed that file: a request's step is listed when it was sent, and its turn may change the
        file after the steps below it. Returns the steps cleared, by file."""
        cleared: dict[str, list[int]] = {}
        with self.lock:
            every = [s for s in self.steps() if s["id"] != keep]
            for rel, digest in sorted(now.items()):
                steps = sorted((s for s in every if rel in s["files"]), key=lambda s: s["since"][rel])
                first = next((i for i, s in enumerate(steps) if rel in s.get("base", {}) and s["base"][rel] == digest), None)
                if first is None:
                    continue
                ids = [s["id"] for s in steps[first:]]
                self._append({"row": "cleared", "file": rel, "ids": ids, "at": round(time.time(), 3)})
                cleared[rel] = ids
        if cleared:
            self.h.log("review_cleared", ids=sorted({i for ids in cleared.values() for i in ids}), files=len(cleared))
        return cleared

    def reread(self) -> None:
        """The tree was read afresh (at start, after a Rebuild): a file put back while nothing watched clears its steps, as
        one put back in front of the watcher does, and closes Undo if it was the last step's."""
        from .undo import sha  # noqa: PLC0415
        now = {}
        for rel in sorted({f for s in self.steps() for f in s["files"] if f in s.get("base", {})}):
            p = Path(self.h.worktree) / rel
            try:
                now[rel] = sha(p.read_text(encoding="utf-8")) if p.is_file() else None
            except (OSError, ValueError):
                continue  # unreadable now: its steps stay
        cleared = self.clear_reverted(now)
        undo = getattr(self.h, "undo", None)
        if undo is not None and cleared:
            undo.outside(list(cleared))

    def new_run(self, worktree: Path) -> None:
        """`/swift-live-edit:run` (#36 Q2): the steps so far become an earlier run's. The diff's counts now are kept for the files
        they touched, for their folded line."""
        with self.lock:
            rows = self._rows(worktree)
            if not any(r.get("row") == "step" for r in rows):
                return
            files = {f for s in self._fold(rows) for f in s["files"]}
            counts: dict[str, list] = {}
            if files:
                stat = self.numstat(worktree)
                new = self.untracked(worktree) & files
                for f in sorted(files):
                    if f in new:
                        try:
                            stat[f] = (len((Path(worktree) / f).read_text(encoding="utf-8", errors="replace").splitlines()), 0)
                        except OSError:
                            continue
                    if f in stat:
                        counts[f] = list(stat[f])
            self._append({"row": "run", "at": round(time.time(), 3), "counts": counts}, worktree)
        self.h.log("review_run", files=len(counts))

    def close(self) -> None:
        """Done (step 6): the record goes."""
        with self.lock:
            path = self.file()
            if path is not None:
                path.unlink(missing_ok=True)

    # MARK: git, read only (plan 6 step 3)

    def git(self, *args: str, ok_codes: tuple[int, ...] = (0,), worktree: Path | None = None) -> str:
        """Every git call of the review goes through here: read-only, no optional locks (so `git diff` never refreshes the
        user's index), logged by its command."""
        wt = worktree or getattr(self.h, "worktree", None)
        if wt is None:
            raise RuntimeError("no worktree")
        cmd = ["git", "-C", str(wt), "-c", "core.quotepath=off", *args]
        env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}
        t0 = time.time()
        p = subprocess.run(cmd, capture_output=True, env=env, timeout=GIT_TIMEOUT_S)
        self.h.log("review_git", args=list(args[:3]), code=p.returncode, ms=round((time.time() - t0) * 1000))
        if p.returncode not in ok_codes:
            raise RuntimeError(p.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
        return p.stdout.decode("utf-8", "replace")

    def numstat(self, worktree: Path | None = None) -> dict[str, tuple[int | None, int | None]]:
        """`git diff --numstat HEAD`: file → (added, removed); None for a binary file's counts."""
        out = {}
        for item in self.git("diff", "--numstat", "--no-renames", "--relative", "-z", "HEAD", worktree=worktree).split("\0"):
            if not item:
                continue
            added, removed, path = item.split("\t", 2)
            out[path] = (None if added == "-" else int(added), None if removed == "-" else int(removed))
        return out

    def untracked(self, worktree: Path | None = None) -> set[str]:
        return {p for p in self.git("ls-files", "--others", "--exclude-standard", "-z", worktree=worktree).split("\0") if p}

    def files(self) -> dict:
        """The review's files (9.6): each file of the diff a step touched, with its +/− counts and its steps' lines in order;
        then the drift group, files in the diff no step touched (counts, no lines). A new file a step made counts as added.
        An earlier run's steps on a file are one line first, with the file's counts at this run's start (#36 Q2)."""
        steps = self.steps()
        touched: dict[str, list[dict]] = {}
        earlier: set[str] = set()
        run_counts = self.run_counts()
        for st in steps:
            if st.get("earlier"):
                earlier.update(f for f in st["files"] if f in run_counts)
                continue
            for f in st["files"]:
                touched.setdefault(f, [])
            for line in st["lines"]:
                touched.setdefault(line["file"], []).append({**line, "step": st["id"], "n": st["n"], "kind": st["kind"]})
        for f in earlier:
            a, r = run_counts[f]
            fold = {"text": FROM_EARLIER.format(a="?" if a is None else a, r="?" if r is None else r), "file": f, "line": 0,
                    "by": "earlier"}
            touched[f] = [fold] + touched.get(f, [])
        counts = self.numstat()
        new = self.untracked() & set(touched)
        wt = Path(self.h.worktree)
        for f in new:
            try:
                n = len((wt / f).read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                n = None
            counts[f] = (n, 0)
        outside = self.outside_files()
        session, drift = [], []
        for f in sorted(counts):
            added, removed = counts[f]
            row = {"file": f, "added": added, "removed": removed, "new": f in new}
            if f in touched:
                lines = [{k: v for k, v in l.items()} for l in touched[f]]
                if f in outside:
                    lines.append({"text": ALSO_OUTSIDE, "file": f, "line": 0, "by": "outside"})
                session.append({**row, "lines": lines})
            else:
                drift.append(row)
        return {"files": session, "drift": drift, "driftTitle": DRIFT, "steps": len([s for s in steps if not s.get("earlier")])}

    def raw(self, file: str) -> dict:
        """One file's raw diff, on request: only a file the review lists, never sent anywhere but the page."""
        listed = self.files()
        names = {r["file"]: r for r in listed["files"] + listed["drift"]}
        if file not in names:
            return {"ok": False, "error": "This file isn't in the review."}  # final (round 1)
        if names[file].get("new"):
            text = self.git("diff", "--no-index", "--", os.devnull, file, ok_codes=(0, 1))
        else:
            text = self.git("diff", "--no-renames", "--relative", "HEAD", "--", file)
        cut = len(text) > RAW_MAX
        return {"ok": True, "file": file, "diff": text[:RAW_MAX], "cut": cut}

    # MARK: the reporters

    def panel_write(self, data: dict, row: dict) -> dict | None:
        """A panel write (`Edits.edit`): recorded when the file was written, whatever the reload did."""
        if not row.get("writtenAt"):
            return None
        label = str(data.get("label") or row.get("field") or "?")
        before, after = str(row.get("from")), str(row.get("new", row.get("to")))
        if row.get("metric"):
            drel, dline = str(row["declaration"]).rsplit(":", 1)
            line = hand_line(label, before, after, drel, int(dline))
            if row.get("reviewText"):  # slice 7 step 10b: a declaration names the constant and its count (rule 42)
                line["text"] = str(row["reviewText"])
            return self.add("metric", [line], [drel], readers=list(row.get("readers") or []))
        file = str(row["file"])
        at = int(row.get("lineAt") or str(row.get("lc", "0:0")).split(":")[0])
        through = data.get("through")
        if through:
            line = hand_line(label, before, after, file, at, through=str(through), at_caller=True)
            return self.add("followed", [line], [file], through=str(through))
        line = hand_line(label, before, after, file, at)
        if row.get("reviewText"):  # slice 7 step 7: an insert or a Reset names what it added or removed
            line["text"] = str(row["reviewText"])
        return self.add("hand", [line], [file])

    def request_sent(self, req: dict, text: str) -> dict:
        step = self.add("request", [], [], text=text, request=req.get("id"), requestKind=req.get("kind"))
        req["stepId"] = step["id"]
        return step

    def turn_key(self, turn: int | None) -> str | None:
        return None if turn is None else f"{self.boot}:{turn}"

    def claude_batch(self, entries: list[dict], turn: int | None, request: dict | None = None) -> dict | None:
        """A batch released by a turn was applied. `entries`: the queue's [{rel, old, new}]. `request`: the panel request
        whose turn this is (its step takes the files)."""
        key = self.turn_key(turn)
        lines, files = [], []
        for e in entries:
            files.append(e["rel"])
            lines.extend(diff_lines(e["rel"], e.get("old"), e.get("new")))
        if not files:
            return None
        with self.lock:
            steps = self.steps()
            target = None
            if request is not None and request.get("stepId"):
                target = next((s for s in steps if s["id"] == request["stepId"]), None)
            if target is None and key is not None:
                target = next((s for s in reversed(steps) if s.get("turn") == key), None)
            if target is not None:
                self.join(target["id"], lines, files, turn=key)
                return target
            return self.add("claude", lines, files, turn=key)


def install(helper, web) -> Review:
    review = Review(helper)
    helper.review = review
    q = helper.edits.queue
    turns = getattr(helper, "turns", None)
    if turns is not None:
        q.turn_of = lambda: turns.machine.turns

    def after_files(entries: list[dict], _row: dict | None) -> None:
        """Only a batch a turn released is Claude's (`turn` set by `_release` from the held list); the separate list and
        the watcher's own batches are changes outside the session's steps (the drift group, step 3)."""
        turn_entries = [e for e in entries if e.get("turn") is not None and not e.get("undo")]
        outside = [e["rel"] for e in entries if e.get("turn") is None and not e.get("undo")]
        reverted: dict = {}
        if outside:  # slice 9 step 6: a file taken back by hand, or by git, clears the steps it undoes, and isn't drift
            from .undo import sha  # noqa: PLC0415
            reverted = review.clear_reverted({e["rel"]: sha(e.get("new")) for e in entries
                                              if e.get("turn") is None and not e.get("undo")})
        review.outside([f for f in outside if f not in reverted])
        undo = getattr(helper, "undo", None)
        if undo is not None and outside:
            undo.outside(outside)  # plan 6 step 5: an outside change to the last step's files closes the history
        if not turn_entries:
            return
        turn = turn_entries[0]["turn"]
        req = None
        if turns is not None:
            r = turns.asks.request
            if r is not None and r.get("turn") == turn and r.get("stepId"):
                req = r
        step = review.claude_batch(turn_entries, turn, req)
        if step is not None and undo is not None:
            undo.claude_step(step, turn_entries)

    q.after_files = after_files
    others = OtherPlaces(helper)

    def screens(listed: dict) -> dict:
        """Plan 6 step 4: each edited screen's pair, and under a screen edited through a component its count."""
        images = getattr(helper, "images", None)
        if images is None:
            return {"screens": [], "notOnView": None}
        session = {f["file"]: f for f in listed["files"]}
        view = images.review_view(set(session))
        for sc in view["screens"]:
            lines = []
            for rel in sc.get("files") or []:
                f = session.get(rel)
                at = next((l["line"] for l in (f or {}).get("lines") or [] if l.get("line")), 1)
                o = others.line_for(rel, at) if f else None
                if o:
                    lines.append({"file": rel, **o})
            sc["others"] = lines
        return view

    def this_run() -> list[dict]:
        """The page's steps: this run's, so its Δ marks and count follow the run's own numbers (#36 Q2)."""
        return [{k: v for k, v in s.items() if k not in ("base", "since")} for s in review.steps()
                if not s.get("earlier")]

    def answer(_data=None):
        try:
            listed = review.files()
            # The steps last: `files()` has a count under the same name, which used to hide the list (slice 9 step 6).
            return {"ok": True, **listed, **screens(listed), "steps": this_run()}
        except Exception as e:  # noqa: BLE001  git missing, not a repo: the review says so, the panel goes on
            return {"ok": False, "steps": this_run(), "error": f"Couldn't read the changes: {e}"}  # final (round 1)

    def raw(data=None):
        try:
            return review.raw(str((data or {}).get("file") or ""))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"Couldn't read the diff: {e}"}  # final (round 1)

    web.routes["/api/review"] = answer
    web.routes["/api/review/diff"] = raw
    return review
