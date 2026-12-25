"""Plan 6 step 5: undo of the last step, on a scratch git repo. Snapshots in the private ref on a temporary index; the user's
index, HEAD and branch never touched; refused after an outside change; one step deep; the ref in the ledger and removed by
uninstall by name. No app."""
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.landing_support import AppRecorder, FakeInjection, FixedRoute, FixedScan
from helper import review as review_mod
from helper import undo as undo_mod
from helper.applyqueue import ApplyQueue
from helper.landing import Landing
from helper.ledger import Ledger, ensure_state_folders
from helper.paths import Paths
from helper.undo import CHANGED_SINCE, NOTHING, REF_PREFIX, TURN_OPEN

A, B = "Sources/A.swift", "Sources/B.swift"


class FakeEdits:
    """`Edits` as far as an Undo reaches it. The Undo itself lands through the real `Landing` (`setUp` makes it), on the
    stand-ins `test_landing` uses: no generator, no app."""
    def __init__(self, repo: Path, copy: Path):
        self.c = SimpleNamespace(worktree=repo, copy=copy, facts=SimpleNamespace(packages=[]))
        self.lock = threading.Lock()
        self.tree_lock = threading.Lock()
        self.known: dict = {}
        self.mtimes: dict = {}
        self.lines: list = []
        self.open = False
        self.h = SimpleNamespace(log=lambda *a, **k: None)
        self.routes = self.live = None
        self.landing = None

    def origin_count(self, ctx, name, rel=None, line=None):
        return None, None

    def rebuild_waiting(self) -> bool:
        return False

    def ctx(self):
        return self.c

    def turn_open(self):
        return self.open


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        (self.repo / "Sources").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        for rel in (A, B):
            (self.repo / rel).write_text("one\ntwo\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        (self.repo / B).write_text("one\ntwo\nstaged\n")
        self.git("add", B)  # something staged by the user: the index must keep it
        self.paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(self.paths)
        self.copy = root / "copy"
        self.copy.mkdir()
        self.edits = FakeEdits(self.repo, self.copy)
        self.q = ApplyQueue(self.edits)
        self.edits.queue = self.q
        self.h = SimpleNamespace(paths=self.paths, worktree=self.repo, edits=self.edits, log=lambda *a, **k: None,
                                 status=lambda: {}, app_rec=None)
        self.edits.h = self.h
        self.inject = FakeInjection(root, self.copy, self.repo)
        self.edits.landing = Landing(self.h, self.edits, data_guard=FixedScan(), classify=FixedRoute(),
                                     inject=self.inject, app=AppRecorder())
        web = SimpleNamespace(routes={})
        self.review = review_mod.install(self.h, web)
        self.undo = undo_mod.install(self.h, web)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        # GIT_OPTIONAL_LOCKS=0: the test's own `git status` must not refresh the index it is checking
        env = {**__import__("os").environ, "GIT_OPTIONAL_LOCKS": "0"}
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True,
                              env=env).stdout

    def users(self):
        """The user's side of git: the index's bytes, HEAD, the branch and `git status`."""
        return ((self.repo / ".git" / "index").read_bytes(), self.git("rev-parse", "HEAD"),
                self.git("branch", "--show-current"), self.git("status", "--porcelain"))

    def hand(self, rel, old, new):
        """A panel write the way `Edits` makes one: snapshot, write, step."""
        p = self.repo / rel
        self.undo.before_write([rel])
        p.write_text(p.read_text().replace(old, new, 1))
        self.edits.known[rel] = p.read_text()
        step = self.review.panel_write({"label": "x"}, {"writtenAt": 1, "file": rel, "lc": "1:1", "lineAt": 1,
                                                         "from": old, "new": new})
        self.undo.panel_step(step)
        return step

    def claude(self, changes: dict, turn=1):
        """A turn's batch: rel → new text (None: deleted); written, then reported as the queue would."""
        entries = []
        for rel, new in changes.items():
            p = self.repo / rel
            old = p.read_text() if p.exists() else None
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(new)
            entries.append({"rel": rel, "old": old, "new": new, "turn": turn})
        self.q.after_files(entries, {"ok": True})


class UndoTests(Base):
    def test_a_hand_edit_is_undone_and_the_users_git_is_untouched(self):
        before = self.users()
        self.hand(A, "two", "TWO")
        mid = self.users()
        self.assertEqual(before[:3], mid[:3])  # the snapshot touched no index, HEAD or branch
        r = self.undo.undo()
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.repo / A).read_text(), "one\ntwo\n")
        self.assertEqual(self.users(), before)
        self.assertEqual((self.inject.reloads, (self.copy / A).read_text()), ([A], "one\ntwo\n"))  # it reloaded
        self.assertEqual(self.review.steps(), [])  # the step left the review
        self.assertEqual(self.review.outside_files(), set())  # an undo is not drift

    def test_one_step_deep(self):
        self.hand(A, "one", "ONE")
        self.hand(A, "two", "TWO")
        self.assertTrue(self.undo.undo()["ok"])
        self.assertEqual((self.repo / A).read_text(), "ONE\ntwo\n")  # only the last step
        r = self.undo.undo()
        self.assertFalse(r["ok"])
        self.assertIn("one step only", r["error"])
        self.hand(A, "ONE", "1")  # the next step opens it again
        self.assertTrue(self.undo.view()["can"])

    def test_refused_after_the_file_changed_since(self):
        self.hand(A, "two", "TWO")
        (self.repo / A).write_text("one\nTWO\nmore\n")  # a save in Xcode the watcher hasn't reported yet
        r = self.undo.undo()
        self.assertEqual(r["error"], CHANGED_SINCE.format(file=A))
        self.assertEqual((self.repo / A).read_text(), "one\nTWO\nmore\n")

    def test_an_outside_change_closes_the_history(self):
        self.hand(A, "two", "TWO")
        self.q.after_files([{"rel": A, "old": "x", "new": "y", "turn": None}], None)
        self.assertFalse(self.undo.view()["can"])
        self.assertFalse(self.undo.undo()["ok"])

    def test_an_outside_change_to_another_file_leaves_it_open(self):
        self.hand(A, "two", "TWO")
        self.q.after_files([{"rel": B, "old": "x", "new": "y", "turn": None}], None)
        self.assertTrue(self.undo.view()["can"])

    def test_a_branch_switch_and_done_close_it(self):
        self.hand(A, "two", "TWO")
        self.undo.close("branch")
        self.assertEqual(self.undo.view(), {"can": False, "why": "Undo is off: the branch changed."})

    def test_refused_while_claude_works(self):
        self.hand(A, "two", "TWO")
        self.edits.open = True
        self.assertEqual(self.undo.undo()["error"], TURN_OPEN.format(file=A))

    def test_a_claude_turn_with_a_new_file_is_one_step(self):
        before = self.users()
        self.claude({A: "one\nclaude\n", "Sources/New.swift": "struct New {}\n"})
        self.claude({B: "one\ntwo\nstaged\nclaude\n"})  # the same turn, released in a second part
        self.assertEqual(self.undo.view()["files"], [A, B, "Sources/New.swift"])
        r = self.undo.undo()
        self.assertTrue(r["ok"], r)
        self.assertEqual((self.repo / A).read_text(), "one\ntwo\n")
        self.assertEqual((self.repo / B).read_text(), "one\ntwo\nstaged\n")
        self.assertFalse((self.repo / "Sources/New.swift").exists())
        self.assertEqual(self.users(), before)

    def test_a_created_file_changed_since_is_not_removed(self):
        self.claude({"Sources/New.swift": "struct New {}\n"})
        (self.repo / "Sources/New.swift").write_text("struct New { var x = 1 }\n")
        self.assertFalse(self.undo.undo()["ok"])
        self.assertTrue((self.repo / "Sources/New.swift").exists())

    def test_the_row_says_how_long_the_undo_waited_in_the_queue(self):
        self.hand(A, "two", "TWO")
        rows = []
        real = self.edits.landing.land
        self.edits.landing.land = lambda change: rows.append(real(change)) or rows[-1]
        with self.edits.lock:  # the worker can't take its turn yet
            t = threading.Thread(target=self.undo.undo)
            t.start()
            threading.Event().wait(0.3)
        t.join(5)
        self.assertGreaterEqual(rows[0]["queued"][A]["waitS"], 0.3)

    def test_a_reload_that_fails_after_the_write_still_answers_the_undo(self):
        self.hand(A, "two", "TWO")
        self.edits.landing._land = lambda *a: (_ for _ in ()).throw(RuntimeError("the reload broke"))
        r = self.undo.undo()
        self.assertEqual((r["ok"], (self.repo / A).read_text()), (True, "one\ntwo\n"), r)

    def test_nothing_to_undo(self):
        self.assertEqual(self.undo.undo()["error"], NOTHING)

    def test_a_refused_write_offers_no_undo(self):
        self.hand(A, "two", "TWO")
        self.undo.before_write([A])  # the next edit's snapshot, then the edit is refused
        self.undo.panel_step(None)
        self.assertEqual(self.undo.view()["files"], [A])
        self.assertTrue(self.undo.undo()["ok"])
        self.assertEqual((self.repo / A).read_text(), "one\ntwo\n")


class RefTests(Base):
    def test_the_ref_is_in_the_ledger_before_it_exists_and_snapshots_chain(self):
        ref = REF_PREFIX + self.undo.wid()
        seen = []
        real = Ledger.record

        def record(ledger, kind, path, note=None):
            if kind == "git-ref":
                exists = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "-q", "--verify", ref],
                                        capture_output=True).returncode == 0
                seen.append(exists)
            return real(ledger, kind, path, note)
        Ledger.record = record
        try:
            self.hand(A, "one", "1")
            self.hand(A, "two", "2")
        finally:
            Ledger.record = real
        self.assertEqual(seen, [False])  # recorded once, before the ref was made
        self.assertEqual(len(self.git("rev-list", ref).split()), 2)
        self.assertNotIn(ref, self.git("for-each-ref", "refs/heads", "refs/tags"))
        self.assertTrue(Ledger(self.paths).has(self.undo.index_file()))

    def test_uninstall_lists_the_ref_in_its_dry_run_and_removes_it_by_name(self):
        from helper.uninstall import Uninstall
        self.hand(A, "one", "1")
        ref = REF_PREFIX + self.undo.wid()
        dry = Uninstall(self.paths, "test.domain", lambda: {"ok": True}, dry_run=True)
        dry.step4()
        self.assertTrue(any(ref in d["path"] for d in dry.done))
        self.assertTrue(self.git("rev-parse", "-q", "--verify", ref).strip())
        real = Uninstall(self.paths, "test.domain", lambda: {"ok": True})
        real.step4()
        r = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "-q", "--verify", ref], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((self.repo / A).exists())  # the repo itself is never touched

    def test_done_deletes_the_ref_with_a_removed_line(self):
        self.hand(A, "one", "1")
        ref = REF_PREFIX + self.undo.wid()
        self.undo.delete_ref()
        r = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "-q", "--verify", ref], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        kinds = [e["kind"] for e in Ledger(self.paths).entries() if ref in e["path"]]
        self.assertEqual(kinds, ["git-ref", "removed"])
        self.assertEqual(self.undo.view()["can"], False)


    def test_a_ref_made_again_after_done_is_recorded_again_and_uninstall_removes_it(self):
        # Step 12 finding: the second ref after Done had no ledger line, so uninstall would have left it.
        from helper.uninstall import Uninstall
        self.hand(A, "one", "1")
        ref = REF_PREFIX + self.undo.wid()
        self.undo.delete_ref()
        self.hand(A, "two", "2")
        self.assertTrue(self.git("rev-parse", "-q", "--verify", ref).strip())
        kinds = [e["kind"] for e in Ledger(self.paths).entries() if ref in e["path"]]
        self.assertEqual(kinds, ["git-ref", "removed", "git-ref"])
        Uninstall(self.paths, "test.domain", lambda: {"ok": True}).step4()
        r = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "-q", "--verify", ref], capture_output=True)
        self.assertNotEqual(r.returncode, 0)

if __name__ == "__main__":
    unittest.main()
