"""Slice 9 step 6 (#36 Q1, Q2): a step clears when its file comes back exactly to how it was before it, and so does every
later step on that file; an earlier run's steps fold into one line per file, and step numbers start again each run. On a
scratch git repo with the real review and undo, no app."""
import json
import shutil
import subprocess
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
