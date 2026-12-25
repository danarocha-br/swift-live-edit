"""Slice 9 step 6 (#36 Q1, Q2): a step clears when its file comes back exactly to how it was before it, and so does every
later step on that file; an earlier run's steps fold into one line per file, and step numbers start again each run. On a
scratch git repo with the real review and undo, no app."""
import json
import shutil
import subprocess
import threading
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper.test_undo import A, B, Base
from helper.review import ALSO_OUTSIDE, FROM_EARLIER

ORIGINAL = "one\ntwo\n"


class Runs(Base):
    def web_steps(self):
        return self.web.routes["/api/review"]()["steps"]

    def setUp(self):
        super().setUp()
        from types import SimpleNamespace
        from helper import review as review_mod
        self.web = SimpleNamespace(routes={})
        review_mod.install(self.h, self.web)  # the route, on the same record
        self.review = self.h.review

    def outside(self, rel, text):
        """A save in Xcode, or `git checkout`: written, then reported by the watcher as no step's."""
        old = (self.repo / rel).read_text()
        (self.repo / rel).write_text(text)
        self.q.after_files([{"rel": rel, "old": old, "new": text, "turn": None}], None)

    def ids(self):
        return [s["id"] for s in self.review.steps()]


class ClearOnRevertTests(Runs):
    def test_a_revert_by_hand_clears_two_steps(self):
        self.hand(A, "two", "TWO")
        self.hand(A, "one", "ONE")
        self.assertEqual(self.ids(), [1, 2])
        self.outside(A, ORIGINAL)
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.review.files()["files"], [])
        self.assertEqual(self.web_steps(), [])  # the badge and the Δ marks read these: nothing left

    def test_a_revert_to_between_two_steps_clears_only_the_later(self):
        self.hand(A, "two", "TWO")
        self.hand(A, "one", "ONE")
        self.outside(A, "one\nTWO\n")  # back to how it was before step 2
        self.assertEqual(self.ids(), [1])
        lines = self.review.files()["files"][0]["lines"]
        self.assertEqual([(l["step"], l["from"], l["to"]) for l in lines], [(1, "two", "TWO")])

    def test_a_later_step_on_the_file_clears_too_even_on_its_other_lines(self):
        self.hand(A, "two", "TWO")
        self.claude({A: "one\nTWO\nthree\n"})
        self.outside(A, ORIGINAL)
        self.assertEqual(self.ids(), [])

    def test_a_panel_edit_back_to_the_start_clears_both_and_hides_undo(self):
        self.hand(A, "two", "TWO")
        self.hand(A, "TWO", "two")
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.undo.view()["can"])
        self.assertIsNone(self.undo.view()["why"])  # no sentence: the step left the review

    def test_a_claude_step_that_puts_one_file_back_keeps_undo_for_the_other(self):
        self.hand(A, "two", "TWO")
        b = (self.repo / B).read_text()
        self.claude({A: ORIGINAL, B: "new\n"})
        self.assertEqual([(s["id"], s["files"]) for s in self.review.steps()], [(2, [B])])
        self.assertEqual(self.undo.view(), {"can": True, "step": 2, "files": [B]})  # what Changes lists, no more
        r = self.undo.undo()
        self.assertEqual((r["ok"], r.get("files")), (True, [B]), r)
        self.assertEqual((self.repo / B).read_text(), b)
        self.assertEqual((self.repo / A).read_text(), ORIGINAL)  # not "TWO": the step that wrote it has left Changes
        self.assertEqual(self.ids(), [])

    def test_a_claude_step_that_puts_every_file_back_hides_undo(self):
        b = (self.repo / B).read_text()
        self.claude({A: "one\nTWO\n", B: "new\n"})
        self.claude({A: ORIGINAL, B: b}, turn=2)
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.undo.view(), {"can": False, "why": None})

    def test_a_turn_that_changes_a_put_back_file_again_undoes_to_the_put_back_text(self):
        self.hand(A, "two", "TWO")
        b = (self.repo / B).read_text()
        self.claude({A: ORIGINAL, B: "new\n"})
        self.claude({A: "one\nthree\n"})  # the same turn, released in a second part
        self.assertEqual(self.undo.view(), {"can": True, "step": 2, "files": [A, B]})
        self.assertTrue(self.undo.undo()["ok"])
        self.assertEqual(((self.repo / A).read_text(), (self.repo / B).read_text()), (ORIGINAL, b))
        self.assertEqual(self.ids(), [])

    def test_an_outside_change_to_a_put_back_file_leaves_undo_open(self):
        self.hand(A, "two", "TWO")
        self.claude({A: ORIGINAL, B: "new\n"})
        self.outside(A, "one\ntwo\nmore\n")
        self.assertTrue(self.undo.view()["can"])  # the last step no longer has that file
        self.outside(B, "newer\n")
        self.assertFalse(self.undo.view()["can"])

    def test_a_partial_hand_change_keeps_the_step_and_the_outside_line(self):
        self.hand(A, "two", "TWO")
        self.outside(A, "one\nTWO\nmore\n")
        self.assertEqual(self.ids(), [1])
        lines = self.review.files()["files"][0]["lines"]
        self.assertEqual(lines[-1]["text"], ALSO_OUTSIDE)
        self.assertFalse(self.undo.view()["can"])  # Undo off, as before

    def test_a_step_of_two_files_keeps_the_one_not_reverted(self):
        self.claude({A: "one\nTWO\n", B: "one\nTWO\n"})
        self.outside(A, ORIGINAL)
        steps = self.review.steps()
        self.assertEqual([(s["id"], s["files"]) for s in steps], [(1, [B])])
        self.assertEqual({l["file"] for l in steps[0]["lines"]}, {B})


class UnseenRevertTests(Runs):
    """A file put back while nothing watched it (`git checkout` with Swift Live Edit stopped). Its steps clear when the tree is
    next read, or at the next panel write if that comes first, so they never take the new step with them."""

    def put_back(self, text=ORIGINAL):
        (self.repo / A).write_text(text)  # not reported

    def two_steps(self):
        self.hand(A, "two", "TWO")
        self.hand(A, "TWO", "THREE")

    def ask(self):
        """A panel request, sent: its step is listed now, and its turn's files join it later."""
        req = {"id": 1, "kind": "ask"}
        self.review.request_sent(req, "do it")
        return req

    def answer(self, req, text):
        entries = [{"rel": A, "old": (self.repo / A).read_text(), "new": text, "turn": 1}]
        (self.repo / A).write_text(text)
        self.undo.claude_step(self.review.claude_batch(entries, 1, req), entries)

    def assert_only_step_3(self):
        self.assertEqual(self.ids(), [3])
        self.assertEqual([s["id"] for s in self.web_steps()], [3])
        lines = self.review.files()["files"][0]["lines"]
        self.assertEqual([(l["step"], l["from"], l["to"]) for l in lines], [(3, "two", "TWO")])
        self.assertEqual(self.undo.view(), {"can": True, "step": 3, "files": [A]})

    def test_a_panel_edit_after_it_keeps_its_step_and_undo(self):
        self.two_steps()
        self.put_back()
        self.hand(A, "two", "TWO")  # leaves the file as it was before step 2
        self.assert_only_step_3()
        self.assertTrue(self.undo.undo()["ok"])
        self.assertEqual((self.repo / A).read_text(), ORIGINAL)
        self.assertEqual(self.ids(), [])

    def test_a_panel_edit_after_it_in_a_new_run_keeps_its_step_and_undo(self):
        self.two_steps()
        self.put_back()
        self.review.new_run(self.repo)
        self.hand(A, "two", "TWO")
        self.assert_only_step_3()

    def test_reading_the_tree_clears_its_steps_and_closes_undo(self):
        self.two_steps()
        self.put_back()
        self.review.new_run(self.repo)
        self.review.reread()
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.undo.view()["can"])
        self.claude({A: "one\nTWO\n"})
        self.assert_only_step_3()

    def test_reading_the_tree_leaves_files_as_the_steps_left_them(self):
        self.two_steps()
        self.review.reread()
        self.assertEqual(self.ids(), [1, 2])
        self.assertTrue(self.undo.view()["can"])

    def test_reading_the_tree_clears_a_file_a_step_made_and_git_took_away(self):
        self.claude({"Sources/N.swift": "a\n"})
        (self.repo / "Sources/N.swift").unlink()
        self.review.reread()
        self.assertEqual(self.ids(), [])

    def test_the_helper_reads_the_tree_at_start(self):
        from types import SimpleNamespace
        from helper.edits import Edits
        self.two_steps()
        self.put_back()
        index = SimpleNamespace(start=lambda: None)
        e = Edits.__new__(Edits)  # the real methods, none of the processes
        e.h, e.tree_lock = self.h, threading.RLock()
        e.scope_files, e.ensure_index = (lambda ctx: [A]), (lambda ctx: index)
        e.reread_tree(SimpleNamespace(worktree=self.repo))
        self.assertEqual((e.known, self.ids()), ({A: ORIGINAL}, []))

    def test_put_back_to_between_two_steps_clears_only_the_later(self):
        self.two_steps()
        self.put_back("one\nTWO\n")  # as it was before step 2
        self.hand(A, "one", "ONE")
        self.assertEqual(self.ids(), [1, 3])
        self.assertTrue(self.undo.view()["can"])

    def test_an_edit_back_to_the_start_after_it_still_clears_and_hides_undo(self):
        self.two_steps()
        self.put_back("one\nTWO\n")
        self.hand(A, "TWO", "two")
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.undo.view()["can"])

    def test_another_files_steps_stay(self):
        self.claude({A: "one\nTWO\n", B: "one\nTWO\n"})
        self.hand(A, "TWO", "THREE")
        self.put_back()
        self.hand(A, "two", "TWO")
        self.assertEqual([(s["id"], s["files"]) for s in self.review.steps()], [(1, [B]), (3, [A])])

    def test_a_refused_write_after_it_leaves_the_clearing_to_the_watcher(self):
        self.two_steps()
        self.put_back()
        self.undo.before_write([A])
        self.undo.panel_step(None)
        self.outside(A, ORIGINAL)  # the watcher's look comes after the refusal
        self.assertEqual(self.ids(), [])
        self.assertFalse(self.undo.view()["can"])
        self.hand(A, "one", "ONE")
        lines = self.review.files()["files"][0]["lines"]
        self.assertNotIn(ALSO_OUTSIDE, [l.get("text") for l in lines])

    def test_a_held_turn_that_started_from_a_steps_text_clears_nothing(self):
        # Claude writes TWO and is held; the panel takes it back (step 1), then writes 16 (step 2). The turn's old side is
        # the text from its start, which is step 2's too, but the file wasn't put back.
        (self.repo / A).write_text("one\nTWO\n")
        self.hand(A, "TWO", "two")
        self.hand(A, "two", "16")
        entries = [{"rel": A, "old": ORIGINAL, "new": "one\n16\n", "turn": 1}]
        self.q.after_files(entries, {"ok": True})
        self.assertEqual(self.ids(), [1, 2, 3])

    def test_a_request_answered_after_a_step_clears_as_the_later_one(self):
        req = self.ask()
        self.hand(A, "two", "TWO")
        self.answer(req, "one\nTHREE\n")
        self.put_back()
        self.hand(A, "two", "TWO")
        self.assert_only_step_3()

    def test_a_step_made_before_a_requests_answer_stays_when_only_the_answer_is_put_back(self):
        req = self.ask()
        self.hand(A, "two", "TWO")
        self.answer(req, "ONE\nTWO\n")
        self.outside(A, "one\nTWO\n")
        self.assertEqual(self.ids(), [2])


class EarlierRunTests(Runs):
    def test_an_earlier_run_folds_and_this_run_is_listed_in_full(self):
        self.hand(A, "two", "TWO")
        self.hand(A, "one", "ONE")
        self.claude({B: "one\ntwo\nthree\n"})
        self.review.new_run(self.repo)  # `/swift-live-edit:run` again
        self.hand(A, "ONE", "1")
        files = {f["file"]: f for f in self.review.files()["files"]}
        a, b = files[A]["lines"], files[B]["lines"]
        self.assertEqual(a[0], {"text": FROM_EARLIER.format(a=2, r=2), "file": A, "line": 0, "by": "earlier"})
        self.assertEqual([(l["step"], l["n"], l["from"], l["to"]) for l in a[1:]], [(4, 1, "ONE", "1")])
        self.assertEqual(b, [{"text": FROM_EARLIER.format(a=1, r=0), "file": B, "line": 0, "by": "earlier"}])
        self.assertEqual([(s["id"], s["n"]) for s in self.web_steps()], [(4, 1)])  # numbers start again, ids never
        self.assertEqual(self.review.files()["steps"], 1)

    def test_a_new_file_from_an_earlier_run_counts_its_lines(self):
        self.claude({"Sources/N.swift": "a\nb\nc\n"})
        self.review.new_run(self.repo)
        n = next(f for f in self.review.files()["files"] if f["file"] == "Sources/N.swift")
        self.assertEqual(n["lines"], [{"text": FROM_EARLIER.format(a=3, r=0), "file": "Sources/N.swift", "line": 0,
                                       "by": "earlier"}])

    def test_numbers_restart_each_run_and_are_never_reused_within_one(self):
        self.hand(A, "two", "TWO")
        self.review.new_run(self.repo)
        self.hand(A, "one", "ONE")
        self.hand(A, "ONE", "Uno")
        self.assertTrue(self.undo.undo()["ok"])  # step 3 (n 2) undone
        self.hand(A, "ONE", "1")
        self.assertEqual([(s["id"], s["n"]) for s in self.web_steps()], [(2, 1), (4, 3)])

    def test_an_earlier_runs_outside_change_stays_with_that_run(self):
        # Step 10's gate: a morning's outside row marked ComposerBar.swift in the afternoon's run, whose diff was one step.
        self.hand(A, "two", "TWO")
        self.outside(A, (self.repo / A).read_text().replace("one", "ONE"))
        self.review.new_run(self.repo)
        self.hand(A, "ONE", "1")
        lines = next(f for f in self.review.files()["files"] if f["file"] == A)["lines"]
        self.assertNotIn(ALSO_OUTSIDE, [l["text"] for l in lines])
        self.assertEqual(lines[0]["by"], "earlier")
        self.outside(A, (self.repo / A).read_text().replace("three", "THREE"))  # one in this run still shows
        lines = next(f for f in self.review.files()["files"] if f["file"] == A)["lines"]
        self.assertEqual(lines[-1]["text"], ALSO_OUTSIDE)

    def test_a_revert_clears_an_earlier_runs_steps_and_its_fold(self):
        self.hand(A, "two", "TWO")
        self.review.new_run(self.repo)
        self.hand(A, "one", "ONE")
        self.outside(A, ORIGINAL)
        self.assertEqual(self.review.steps(), [])
        self.assertEqual(self.review.files()["files"], [])

    def test_a_start_with_no_steps_writes_no_run(self):
        self.review.new_run(self.repo)
        self.hand(A, "two", "TWO")
        self.assertEqual([(s["n"], s["earlier"]) for s in self.review.steps()], [(1, False)])


class ReceiptTests(unittest.TestCase):
    """Step 10's gate: a row keeps the Δ receipt it replaced, so a cleared or undone step gives the row back the step before
    it, not nothing. Run in node on `pushRev` and `dropRev` as they are in page.js."""

    def run_js(self, body):
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        js = (Path(__file__).resolve().parents[2] / "plugins/live-edit/page/page.js").read_text()
        src = js[js.index("function pushRev("):js.index("function saveRev(")]
        prog = f"const rev = new Map();\n{src}\n{body}"
        return json.loads(subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True).stdout)

    def test_a_cleared_step_gives_the_row_back_the_one_before(self):
        out = self.run_js("""
            pushRev('row', {step: 108, n: 5}); pushRev('row', {step: 109, n: 6}); pushRev('other', {step: 109, n: 6});
            const changed = dropRev(s => s === 109);
            console.log(JSON.stringify([changed, rev.get('row').step, rev.has('other')]));""")
        self.assertEqual(out, [True, 108, False])

    def test_nothing_left_drops_the_row_and_nothing_gone_changes_nothing(self):
        out = self.run_js("""
            pushRev('row', {step: 1}); pushRev('row', {step: 2});
            const a = dropRev(s => false); const b = dropRev(s => true);
            console.log(JSON.stringify([a, b, rev.size]));""")
        self.assertEqual(out, [False, True, 0])

    def test_the_chain_stays_short(self):
        out = self.run_js("""
            for (let i = 1; i <= 30; i++) pushRev('row', {step: i});
            let d = 0, c = rev.get('row'); while (c) { d++; c = c.prev; }
            console.log(JSON.stringify(d));""")
        self.assertEqual(out, 20)


if __name__ == "__main__":
    unittest.main()
