"""Plan 6 step 6: Done, on a scratch git repo. The view ticks the session's files and not the drift; the click sends one request
and writes nothing; a commit of exactly the ticked files cleans the session (images, review record, undo ref); a commit with
other files, a branch switch, or no commit cleans nothing. The branch watch reads a commit as no switch. No app."""
import subprocess
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import wait_for
from tests.helper.test_undo import A, B, Base
from helper import done as done_mod
from helper.undo import REF_PREFIX


class FakeAsks:
    def __init__(self):
        self.sent: list[dict] = []
        self.request: dict | None = None
        self.socket = True

    def ask(self, data):
        self.sent.append(data)
        self.request = {"id": len(self.sent), "kind": data.get("kind"), "state": "sent" if self.socket else "not-sent"}
        if not self.socket:
            return {"ok": False, "notSent": True, "request": dict(self.request, copy=data["text"])}
        return {"ok": True, "request": dict(self.request)}


class FakeImages:
    def __init__(self):
        self.closed: list[str] = []

    def close(self, why="done"):
        self.closed.append(why)


class DoneBase(Base):
    def setUp(self):
        super().setUp()
        self.asks = FakeAsks()
        self.images = FakeImages()
        self.h.turns = SimpleNamespace(asks=self.asks)
        self.h.images = self.images
        self.h.undo = self.undo
        self.saved = (done_mod.POLL_S, done_mod.GRACE_S)
        done_mod.POLL_S, done_mod.GRACE_S = 0.05, 0.3
        self.done = done_mod.install(self.h, SimpleNamespace(routes={}))

    def tearDown(self):
        self.done.cancel()  # ends any watch thread
        done_mod.POLL_S, done_mod.GRACE_S = self.saved
        super().tearDown()

    def ended(self):
        return wait_for(lambda: (self.done.public() or {}).get("state") not in (None, "waiting"), 5)


class DoneTests(DoneBase):
    def test_the_view_ticks_session_files_and_not_the_drift(self):
        self.hand(A, "two", "TWO")
        v = self.done.view()
        self.assertEqual(v["branch"], "main")
        self.assertEqual([(f["file"], f["ticked"]) for f in v["files"]], [(A, True)])
        self.assertEqual([(f["file"], f["ticked"]) for f in v["drift"]], [(B, False)])

    def test_nothing_to_commit(self):
        self.git("reset", "-q", "--hard")
        self.assertIn("empty", self.done.view())

    def test_the_click_sends_one_request_and_writes_nothing(self):
        self.hand(A, "two", "TWO")
        before = self.users()
        r = self.done.commit({"files": [A]})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(self.asks.sent), 1)
        text = self.asks.sent[0]["text"]
        self.assertEqual(self.asks.sent[0]["kind"], "done")
        self.assertIn(f"`{A}`", text)
        self.assertIn(f"Leave out: `{B}`", text)
        self.assertIn("`main`", text)
        self.assertIn("Don't push", text)
        time.sleep(0.2)
        self.assertEqual(self.users(), before)  # the plugin itself commits nothing
        self.assertEqual(r["done"]["state"], "waiting")

    def test_refusals(self):
        self.hand(A, "two", "TWO")
        self.assertFalse(self.done.commit({"files": []})["ok"])
        self.assertIn("Not in the review", self.done.commit({"files": ["Sources/Other.swift"]})["error"])
        self.git("checkout", "-q", "--detach")
        self.assertIn("isn't on a branch", self.done.commit({"files": [A]})["error"])
        self.assertEqual(self.asks.sent, [])

    def test_a_commit_of_exactly_the_ticked_files_cleans_the_session(self):
        self.hand(A, "two", "TWO")
        ref = REF_PREFIX + self.undo.wid()
        self.assertTrue(self.git("rev-parse", "-q", "--verify", ref).strip())
        self.done.commit({"files": [A]})
        self.git("commit", "-q", "-m", "Tweak A", "--", A)  # what Claude does
        self.assertTrue(self.ended())
        d = self.done.public()
        self.assertEqual(d["state"], "committed", d)
        head = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(d["line"], f"Committed {head[:7]} on `main`: 1 file")
        self.assertEqual(self.images.closed, ["done"])
        self.assertEqual(self.review.steps(), [])
        self.assertFalse(self.review.file().exists())
        r = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "-q", "--verify", ref], capture_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.undo.view()["can"])
        self.assertIn(d["line"], [ln["text"] for ln in self.edits.lines])
        self.assertIn(f"M  {B}", self.git("status", "--porcelain"))  # the drift stays as it was (staged by the user)

    def test_two_commits_count_together(self):
        self.hand(A, "two", "TWO")
        self.hand(B, "two", "TWO")
        self.done.commit({"files": [A, B]})
        self.git("commit", "-q", "-m", "a", "--", A)
        time.sleep(0.3)  # several looks see A only: still waiting
        self.assertEqual(self.done.public()["state"], "waiting")
        self.git("commit", "-q", "-m", "b", "--", B)
        self.assertTrue(self.ended())
        d = self.done.public()
        self.assertEqual(d["state"], "committed", d)
        self.assertTrue(d["line"].endswith("on `main`: 2 files (in 2 commits)"), d["line"])

    def test_part_of_the_files_then_the_turn_ends_is_a_mismatch(self):
        self.hand(A, "two", "TWO")
        self.hand(B, "two", "TWO")
        self.done.commit({"files": [A, B]})
        self.git("commit", "-q", "-m", "a", "--", A)
        self.asks.request["state"] = "done"
        self.assertTrue(self.ended())
        self.assertEqual(self.done.public()["state"], "mismatch")
        self.assertEqual(self.images.closed, [])

    def test_a_commit_with_other_files_cleans_nothing(self):
        self.hand(A, "two", "TWO")
        self.done.commit({"files": [A]})
        self.git("commit", "-q", "-m", "both", "--", A, B)
        self.assertTrue(self.ended())
        d = self.done.public()
        self.assertEqual(d["state"], "mismatch")
        self.assertEqual(d["got"], [A, B])
        self.assertEqual(self.images.closed, [])
        self.assertEqual(len(self.review.steps()), 1)
        self.assertTrue(self.undo.view()["can"])

    def test_no_commit_cleans_nothing(self):
        self.hand(A, "two", "TWO")
        self.done.commit({"files": [A]})
        self.asks.request["state"] = "replied"  # Claude declined, or a pre-commit hook failed
        self.assertTrue(self.ended())
        self.assertEqual(self.done.public()["state"], "no-commit")
        self.assertEqual(self.images.closed, [])
        self.assertEqual(len(self.review.steps()), 1)

    def test_another_requests_end_is_not_dones(self):
        self.hand(A, "two", "TWO")
        self.done.commit({"files": [A]})
        self.asks.request = {"id": 99, "kind": "free", "state": "replied"}
        time.sleep(0.6)
        self.assertEqual(self.done.public()["state"], "waiting")

    def test_a_branch_switch_cleans_nothing(self):
        self.hand(A, "two", "TWO")
        self.done.commit({"files": [A]})
        self.git("checkout", "-q", "-b", "other")
        self.assertTrue(self.ended())
        self.assertEqual(self.done.public()["state"], "branch-moved")
        self.assertEqual(len(self.review.steps()), 1)

    def test_not_sent_still_watches(self):
        self.asks.socket = False
        self.hand(A, "two", "TWO")
        r = self.done.commit({"files": [A]})
        self.assertTrue(r["notSent"])
        self.assertIn("Commit these 1 file", r["request"]["copy"])
        self.git("commit", "-q", "-m", "Tweak A", "--", A)  # pasted into the chat by hand
        self.assertTrue(self.ended())
        self.assertEqual(self.done.public()["state"], "committed")

    def test_one_watch_at_a_time(self):
        self.hand(A, "two", "TWO")
        self.done.commit({"files": [A]})
        self.assertIn("Already waiting", self.done.commit({"files": [A]})["error"])


class BranchWatchTests(DoneBase):
    def test_a_commit_is_no_switch_and_a_checkout_is(self):
        from helper.routes import BranchWatch
        notices = []
        routes = SimpleNamespace(e=SimpleNamespace(h=self.h),
                                 notices=SimpleNamespace(replace=lambda *a, **k: notices.append(a)))
        bw = BranchWatch(routes)
        bw.check_location = lambda: None
        threading.Thread(target=bw.loop, daemon=True).start()
        self.assertTrue(wait_for(lambda: bw.root is not None, 3))
        self.hand(A, "two", "TWO")
        self.git("commit", "-q", "-m", "Tweak A", "--", A)
        self.assertTrue(wait_for(lambda: any(e.get("event") == "reflog" for e in bw.events), 3))
        self.assertIsNone(bw.readonly)
        self.git("checkout", "-q", "-b", "other")
        self.assertTrue(wait_for(lambda: bw.readonly is not None, 3))


if __name__ == "__main__":
    unittest.main()
