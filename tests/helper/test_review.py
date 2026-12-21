"""Plan 6 step 2: the review record. Each kind of step with its lines, a restart in the middle, a request's two files under
one step, a held Xcode save under its turn. No app: the real apply queue, turn machine and requests, with a fake apply."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import FakeEdits, tree, wait_for
from helper import review as review_mod
from helper.applyqueue import ApplyQueue
from helper.asks import FIRST_LINE
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.review import Review, diff_lines, hand_line
from helper.turns import Turns

WT = "/tmp/wt-review-test"
APP = "app/App/AppView.swift"
TODAY = "pkgs/kit/Sources/FeatureInbox/InboxView.swift"
SPACE = "pkgs/ds/Sources/DesignSystem/Space.swift"


class LineTests(unittest.TestCase):
    def test_hand_line_is_the_spec_example(self):
        line = hand_line("Padding top", "Space.s4", "Space.s1", "InboxView.swift", 81)
        self.assertEqual(line["text"], "Padding top `Space.s4` → `Space.s1`, `InboxView.swift:81`, by hand")

    def test_followed_line_names_the_caller_and_the_parameter(self):
        line = hand_line("Title", '"A"', '"B"', "InboxPage.swift", 279, through="title", at_caller=True)
        self.assertEqual(line["text"], 'Title `"A"` → `"B"` at `InboxPage.swift:279`, through `title`, by hand')

    def test_claude_lines_one_per_hunk(self):
        old = "a\nb\nc\nd\ne\nf\n"
        new = "a\nB\nc\nd\nx\ny\ne\n"
        lines = diff_lines("F.swift", old, new)
        self.assertEqual([l["text"] for l in lines], [
            "`b` → `B`, `F.swift:2`, by Claude",
            "`F.swift:5`: 2 lines added by Claude",
            "`F.swift:7`: 1 line removed by Claude",
        ])

    def test_new_file_and_no_change(self):
        self.assertEqual(diff_lines("N.swift", None, "1\n2\n")[0]["text"], "`N.swift`: new file, 2 lines, by Claude")
        self.assertEqual(diff_lines("N.swift", "same", "same"), [])

    def test_a_three_line_change_sends_its_three_and_three_lines(self):
        # Slice 8 step 7 (#22 §5): up to 6 removed and 6 added lines go with the count, as written.
        old = "struct A {\n    let a = 1\n    let b = 2\n    let c = 3\n}\n"
        new = "struct A {\n    let a = 10\n    let b = 20\n    let c = 30\n}\n"
        [line] = diff_lines("A.swift", old, new)
        self.assertEqual(line["text"], "`A.swift:2`: 3 lines changed by Claude")
        self.assertEqual(line["hunk"], {"removed": ["    let a = 1", "    let b = 2", "    let c = 3"],
                                        "added": ["    let a = 10", "    let b = 20", "    let c = 30"]})
        self.assertNotIn("from", line)

    def test_tabs_and_spaces_are_kept(self):
        old = "func f() {\n\tif x {\n\t\ty()\n\t}\n}\n"
        new = "func f() {\n\tif x {\n\t\ty()\n\t\t  z()  \n\t}\n}\n"
        [line] = diff_lines("T.swift", old, new)
        self.assertEqual(line["hunk"], {"removed": [], "added": ["\t\t  z()  "]})
        self.assertEqual(line["text"], "`T.swift:4`: 1 line added by Claude")

    def test_six_and_six_is_the_most_a_change_sends(self):
        six = diff_lines("S.swift", "\n".join(f"a{i}" for i in range(6)) + "\nend\n",
                         "\n".join(f"b{i}" for i in range(6)) + "\nend\n")
        self.assertEqual([len(six[0]["hunk"]["removed"]), len(six[0]["hunk"]["added"])], [6, 6])
        seven = diff_lines("S.swift", "\n".join(f"a{i}" for i in range(7)) + "\nend\n",
                           "\n".join(f"b{i}" for i in range(7)) + "\nend\n")
        self.assertEqual([l["text"] for l in seven], ["`S.swift:1`: 7 lines changed by Claude"])
        self.assertNotIn("hunk", seven[0])  # a bigger change keeps today's count line
        added = diff_lines("S.swift", "end\n", "\n".join(f"b{i}" for i in range(7)) + "\nend\n")
        self.assertNotIn("hunk", added[0])

    def test_a_one_line_change_keeps_from_and_to(self):
        [line] = diff_lines("O.swift", "a\n    old()\nb\n", "a\n    new()\nb\n")
        self.assertEqual((line["from"], line["to"]), ("old()", "new()"))
        self.assertNotIn("hunk", line)

    def test_new_and_deleted_files_keep_their_one_line(self):
        for line in diff_lines("N.swift", None, "1\n2\n") + diff_lines("D.swift", "1\n", None):
            self.assertNotIn("hunk", line)

    def test_a_very_long_line_is_cut_at_its_end(self):
        [line] = diff_lines("L.swift", "a\nc\n", "a\n" + "  " + "x" * 400 + "\nc\n")
        cut = line["hunk"]["added"][0]
        self.assertEqual(len(cut), 300)
        self.assertTrue(cut.startswith("  xxx") and cut.endswith("…"))

    def test_whole_file_rewrite_is_one_coarse_line(self):
        lines = diff_lines("W.swift", "\n".join(map(str, range(40))), "\n".join(f"x{i}" for i in range(40)))
        self.assertEqual(len(lines), 1)
        self.assertIn("40 lines changed by Claude", lines[0]["text"])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctx = tree(root / "wt")
        self.paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(self.paths)
        self.q = ApplyQueue(FakeEdits(self.ctx))
        self.logged = []
        self.h = SimpleNamespace(paths=self.paths, worktree=Path(WT), edits=SimpleNamespace(queue=self.q),
                                 log=lambda e, **k: self.logged.append(e))
        self.t = Turns(self.h)
        self.h.turns = self.t
        self.q.hold_mode = self.t.hold_mode
        self.q.on_batch_done = self.t.batch_done
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "cwd": WT}}, "ticket")
        self.web = SimpleNamespace(routes={})
        self.r = review_mod.install(self.h, self.web)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, event, prompt=None):
        out = io.BytesIO()
        data = {"session_id": "pinned-1", "cwd": WT, "permission_mode": "auto"}
        if prompt is not None:
            data["prompt"] = prompt
        self.t.on_hook({"event": event, "input": data}, out)
        return json.loads(out.getvalue().decode().splitlines()[-1])

    def panel(self, **row):
        data = {"label": row.pop("label", "Padding top"), "through": row.pop("through", None)}
        return self.r.panel_write(data, {"writtenAt": 1.0, **row})


class RecordTests(Base):
    def test_hand_followed_metric(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, field="padding.top", **{"from": "Space.s4", "new": "Space.s1"})
        self.panel(label="Title", through="title", file="Today/InboxPage.swift", lc="279:9", lineAt=279, field="t",
                   **{"from": '"A"', "new": '"B"'})
        self.panel(label="Row height", metric="rowHeight", declaration="Metrics.swift:12", file="Metrics.swift",
                   readers=["A.swift", "B.swift"], **{"from": "44", "new": "48"})
        steps = self.r.steps()
        self.assertEqual([s["kind"] for s in steps], ["hand", "followed", "metric"])
        self.assertEqual(steps[0]["lines"][0]["text"], "Padding top `Space.s4` → `Space.s1`, `InboxView.swift:81`, by hand"
                         .replace("InboxView.swift", TODAY))
        self.assertEqual(steps[1]["files"], ["Today/InboxPage.swift"])
        self.assertIn("through `title`", steps[1]["lines"][0]["text"])
        self.assertEqual(steps[2]["files"], ["Metrics.swift"])
        self.assertEqual(steps[2]["readers"], ["A.swift", "B.swift"])
        self.assertEqual(steps[2]["lines"][0]["file"], "Metrics.swift")
        self.assertEqual(steps[2]["lines"][0]["line"], 12)

    def test_a_metric_step_takes_the_rows_own_text(self):
        # Slice 7 step 10b: a declaration write names the constant and its count (rule 42), as the Landed line does.
        self.panel(label="Width", metric="diameter", declaration="CircleButton.swift:5", file="CircleButton.swift",
                   reviewText="Width `30` → `32`, `CircleButton.swift:5` (`CircleButtonMetrics.diameter`, used 2 times), by hand",
                   **{"from": "30", "new": "32"})
        step = self.r.steps()[-1]
        self.assertEqual(step["kind"], "metric")
        self.assertIn("(`CircleButtonMetrics.diameter`, used 2 times)", step["lines"][0]["text"])
        self.assertEqual(step["lines"][0]["line"], 5)

    def test_a_refused_edit_is_no_step(self):
        self.assertIsNone(self.r.panel_write({}, {"ok": False, "file": TODAY, "lc": "1:1"}))
        self.assertEqual(self.r.steps(), [])

    def test_a_restart_in_the_middle_reads_the_steps_back(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        self.panel(file=APP, lc="5:1", lineAt=5, **{"from": "3", "new": "4"})
        again = Review(self.h)  # a new helper: a new boot
        self.assertEqual([s["files"] for s in again.steps()], [[TODAY], [APP]])
        step = again.panel_write({"label": "x"}, {"writtenAt": 1, "file": SPACE, "lc": "2:1", "from": "a", "new": "b"})
        self.assertEqual(step["id"], 3)

    def test_ids_are_never_reused_after_an_undo(self):
        # Slice 9 step 2 (#36 Q3): undo step n, and the next step is n+1; a late join for n lands nowhere.
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        second = self.panel(file=APP, lc="5:1", lineAt=5, **{"from": "3", "new": "4"})
        self.assertEqual(second["id"], 2)
        self.r.undone(2)
        third = self.panel(file=SPACE, lc="2:1", lineAt=2, **{"from": "a", "new": "b"})
        self.assertEqual(third["id"], 3)
        self.r.join(2, [{"text": "late", "file": TODAY}], [TODAY])
        steps = self.r.steps()
        self.assertEqual([s["id"] for s in steps], [1, 3])
        self.assertEqual(steps[-1]["files"], [SPACE])
        self.assertNotIn("late", [ln.get("text") for ln in steps[-1]["lines"]])
        self.assertEqual(Review(self.h).panel_write({"label": "x"}, {"writtenAt": 1, "file": SPACE, "lc": "2:1", "from": "b",
                                                                     "new": "c"})["id"], 4)  # after a restart too

    def test_a_line_cut_by_a_crash_is_skipped(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        with open(self.r.file(), "a") as f:
            f.write('{"row": "step", "id": 2, "ki')
        self.assertEqual(len(Review(self.h).steps()), 1)

    def test_the_record_is_private_and_in_the_ledger(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        self.assertEqual(self.r.file().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.r.folder().stat().st_mode & 0o777, 0o700)
        ledger = self.paths.ledger.read_text()
        self.assertIn(str(self.r.folder()), ledger)

    def test_close_deletes_it(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        self.r.close()
        self.assertFalse(self.r.file().exists())
        self.assertEqual(self.r.steps(), [])

    def test_the_route_answers(self):
        self.panel(file=TODAY, lc="81:13", lineAt=81, **{"from": "1", "new": "2"})
        self.assertEqual(len(self.web.routes["/api/review"]({})["steps"]), 1)


class TurnTests(Base):
    def test_a_claude_turn_is_one_step_with_a_held_xcode_save(self):
        self.hook("UserPromptSubmit", prompt="make the title bigger")
        self.q.add_files([{"rel": TODAY, "old": "a\nfont(.body)\nc\n", "new": "a\nfont(.title)\nc\n"}])
        self.q.add_files([{"rel": APP, "old": "x\n", "new": "x\ny\n"}])  # a save in Xcode while the turn is open
        self.hook("Stop")
        steps = self.r.steps()
        self.assertEqual(len(steps), 1)
        s = steps[0]
        self.assertEqual(s["kind"], "claude")
        self.assertEqual(s["files"], [APP, TODAY])
        self.assertEqual(sorted(l["text"] for l in s["lines"]), sorted([
            f"`font(.body)` → `font(.title)`, `{TODAY}:2`, by Claude", f"`{APP}:2`: 1 line added by Claude"]))

    def test_reload_now_and_stop_of_one_turn_are_one_step(self):
        self.hook("UserPromptSubmit", prompt="two parts")
        self.q.add_files([{"rel": TODAY, "old": "1\n", "new": "2\n"}])
        self.t.reload_now()
        self.assertTrue(wait_for(lambda: len(self.r.steps()) == 1))
        self.q.add_files([{"rel": SPACE, "old": "3\n", "new": "4\n"}])
        self.hook("Stop")
        steps = self.r.steps()
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["files"], [SPACE, TODAY])

    def test_two_turns_are_two_steps(self):
        for rel in (TODAY, APP):
            self.hook("UserPromptSubmit", prompt="again")
            self.q.add_files([{"rel": rel, "old": "1\n", "new": "2\n"}])
            self.hook("Stop")
        self.assertEqual([s["files"] for s in self.r.steps()], [[TODAY], [APP]])

    def test_changes_outside_a_turn_are_no_step(self):
        self.q.add_files([{"rel": TODAY, "old": "1\n", "new": "2\n"}])
        self.assertTrue(wait_for(lambda: self.q.status()["waiting"] == [] and self.q.busy is None))
        self.assertTrue(wait_for(lambda: len(self.q.e.applied) == 1))
        self.assertEqual(self.r.steps(), [])

    def test_a_request_and_its_two_files_are_one_step(self):
        # No socket handed over: the request is "not sent" (Copy). the user pastes it; the turn still joins the request.
        out = self.t.asks.ask({"text": "Add a parameter `tint` to `Card` …", "kind": "only-this-use"})
        self.assertTrue(out.get("notSent"))
        self.assertEqual([s["kind"] for s in self.r.steps()], ["request"])
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nAdd a parameter `tint` to `Card` …")
        self.q.add_files([{"rel": SPACE, "old": "struct Card {\n}\n", "new": "struct Card {\n  var tint = 1\n}\n"}])
        self.q.add_files([{"rel": TODAY, "old": "Card()\n", "new": "Card(tint: 2)\n"}])
        self.hook("Stop")
        steps = self.r.steps()
        self.assertEqual(len(steps), 1)
        s = steps[0]
        self.assertEqual((s["kind"], s["files"]), ("request", [SPACE, TODAY]))
        self.assertEqual(s["text"], "Add a parameter `tint` to `Card` …")
        self.assertEqual(len(s["lines"]), 2)

    def test_a_later_turn_typed_in_chat_is_its_own_step(self):
        self.t.asks.ask({"text": "do it", "kind": "free"})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\ndo it")
        self.q.add_files([{"rel": TODAY, "old": "1\n", "new": "2\n"}])
        self.hook("Stop")
        self.assertTrue(wait_for(lambda: self.t.asks.request["state"] in ("done", "error")))
        self.t.asks.request["at"] = 0  # long ago: the next prompt is the user's own
        self.hook("UserPromptSubmit", prompt="now the colour")
        self.q.add_files([{"rel": APP, "old": "1\n", "new": "2\n"}])
        self.hook("Stop")
        self.assertEqual([(s["kind"], s["files"]) for s in self.r.steps()], [("request", [TODAY]), ("claude", [APP])])

    def test_a_restart_never_joins_a_new_turn_to_an_old_step(self):
        self.hook("UserPromptSubmit", prompt="one")
        self.q.add_files([{"rel": TODAY, "old": "1\n", "new": "2\n"}])
        self.hook("Stop")
        self.r.boot += 1  # as a new helper would have
        self.t.machine.turns = 0  # and a new turn count
        self.hook("UserPromptSubmit", prompt="two")
        self.q.add_files([{"rel": APP, "old": "1\n", "new": "2\n"}])
        self.hook("Stop")
        self.assertEqual(len(self.r.steps()), 2)


class FilesTests(unittest.TestCase):
    """Step 3: files changed, the drift group and the raw diff, on a scratch git repo."""

    def setUp(self):
        import subprocess
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.run = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True,
                                             text=True).stdout
        self.run("init", "-q", "-b", "main")
        self.run("config", "user.email", "t@example.invalid")
        self.run("config", "user.name", "t")
        for n in ("A", "B", "C"):
            (self.repo / f"{n}.swift").write_text("one\ntwo\nthree\n")
        (self.repo / "Package.resolved").write_text('{"pins": 1}\n')
        self.run("add", "-A")
        self.run("commit", "-q", "-m", "x")
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        self.h = SimpleNamespace(paths=paths, worktree=self.repo, log=lambda *a, **k: None)
        self.r = Review(self.h)

    def tearDown(self):
        self.tmp.cleanup()

    def hand(self, rel, old, new, line):
        p = self.repo / rel
        p.write_text(p.read_text().replace(old, new, 1))
        self.r.panel_write({"label": "x"}, {"writtenAt": 1, "file": rel, "lc": f"{line}:1", "lineAt": line,
                                            "from": old, "new": new})

    def index_state(self):
        idx = self.repo / ".git" / "index"
        return idx.read_bytes(), self.run("rev-parse", "HEAD"), self.run("branch", "--show-current")

    def test_session_files_drift_and_counts(self):
        before = self.index_state()
        self.hand("A.swift", "two", "TWO", 2)
        self.r.claude_batch([{"rel": "B.swift", "old": "one\ntwo\nthree\n", "new": "one\ntwo\nthree\nfour\n"}], 1)
        (self.repo / "B.swift").write_text("one\ntwo\nthree\nfour\n")
        (self.repo / "N.swift").write_text("new\nfile\n")  # a new file Claude made
        self.r.claude_batch([{"rel": "N.swift", "old": None, "new": "new\nfile\n"}], 1)
        (self.repo / "Package.resolved").write_text('{"pins": 2}\n')  # a script: drift
        (self.repo / "Stray.swift").write_text("x\n")  # untracked, no step: not listed (not the session's)
        out = self.r.files()
        self.assertEqual([f["file"] for f in out["files"]], ["A.swift", "B.swift", "N.swift"])
        self.assertEqual([f["file"] for f in out["drift"]], ["Package.resolved"])
        self.assertEqual(out["driftTitle"], "Changed, but not by an edit in this session")
        numstat = {l.split("\t")[2]: (int(l.split("\t")[0]), int(l.split("\t")[1]))
                   for l in self.run("diff", "--numstat", "HEAD").splitlines()}
        for f in out["files"] + out["drift"]:
            if not f["new"]:
                self.assertEqual((f["added"], f["removed"]), numstat[f["file"]])
        n = next(f for f in out["files"] if f["file"] == "N.swift")
        self.assertEqual((n["added"], n["removed"], n["new"]), (2, 0, True))
        a = next(f for f in out["files"] if f["file"] == "A.swift")
        self.assertEqual([l["text"] for l in a["lines"]], ["x `two` → `TWO`, `A.swift:2`, by hand"])
        self.assertEqual(self.index_state(), before)  # read only: index, HEAD and branch as they were

    def test_also_changed_outside(self):
        self.hand("C.swift", "one", "ONE", 1)
        p = self.repo / "C.swift"
        p.write_text(p.read_text().replace("three", "3"))  # saved in Xcode outside a turn
        self.r.outside(["C.swift"])
        c = self.r.files()["files"][0]
        self.assertEqual(c["lines"][-1]["text"], "Also changed outside this session's edits")
        self.assertEqual((c["added"], c["removed"]), (2, 2))

    def test_raw_diff_equals_git_diff(self):
        self.hand("A.swift", "two", "TWO", 2)
        (self.repo / "Package.resolved").write_text('{"pins": 3}\n')
        self.assertEqual(self.r.raw("A.swift")["diff"], self.run("diff", "HEAD", "--", "A.swift"))
        self.assertEqual(self.r.raw("Package.resolved")["diff"], self.run("diff", "HEAD", "--", "Package.resolved"))
        self.assertFalse(self.r.raw("B.swift")["ok"])  # unchanged: not in the review
        self.assertFalse(self.r.raw("../../etc/passwd")["ok"])

    def test_raw_diff_of_a_new_file(self):
        (self.repo / "N.swift").write_text("a\n")
        self.r.claude_batch([{"rel": "N.swift", "old": None, "new": "a\n"}], 1)
        d = self.r.raw("N.swift")
        self.assertTrue(d["ok"])
        self.assertIn("+a", d["diff"])

    def test_a_step_reverted_by_hand_lists_nothing(self):
        self.hand("A.swift", "two", "TWO", 2)
        self.hand("A.swift", "TWO", "two", 2)
        self.assertEqual(self.r.files()["files"], [])


class OtherPlacesTests(unittest.TestCase):
    """Step 4: "N other places use this" under a screen edited through a component; never waited on."""

    def test_the_line(self):
        from helper.review import others_line, COUNTING_OTHERS
        self.assertEqual(others_line({"state": "ready", "n": 4, "previews": 0}), "3 other places use this")
        self.assertEqual(others_line({"state": "ready", "n": 2, "previews": 1}), "1 other place uses this (+ 1 preview)")
        self.assertEqual(others_line({"state": "ready", "n": 1, "previews": 0}), "No other place uses this")
        self.assertEqual(others_line({"state": "warming"}), COUNTING_OTHERS)
        self.assertEqual(others_line({"state": "failed", "reason": "no build server"}), "no build server")

    def test_type_at_the_edited_line(self):
        from helper.review import type_at
        text = "import SwiftUI\nstruct Card: View {\n  var body: some View { Text(\"a\") }\n}\n" \
               "struct Chip: View {\n  var body: some View { Text(\"b\") }\n}\n"
        self.assertEqual(type_at(text, 3), "Card")
        self.assertEqual(type_at(text, 6), "Chip")

    def test_counted_in_the_background_and_shown_when_it_comes(self):
        import threading
        from helper.review import OtherPlaces, COUNTING_OTHERS
        from helper import reach
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            gen = root / "gen"
            gen.mkdir()
            (gen / "components.json").write_text(json.dumps({"DesignSystem/Card.swift": "Component: config `DesignSystem`"}))
            (gen / "options.json").write_text(json.dumps({"appModule": "App"}))
            rel = "pkgs/ds/Sources/DesignSystem/Card.swift"
            (root / rel).parent.mkdir(parents=True)
            (root / rel).write_text("struct Card: View {\n  var body: some View { Text(\"x\") }\n}\n")
            gate = threading.Event()
            ctx = SimpleNamespace(worktree=root, gen_state=gen)
            h = SimpleNamespace(log=lambda *a, **k: None,
                                edits=SimpleNamespace(ctx=lambda: ctx, ensure_names=lambda c: "names"))
            real = reach.places
            reach.places = lambda names, wt, r, name: (gate.wait(5), {"state": "ready", "n": 5, "previews": 0})[1]
            try:
                o = OtherPlaces(h)
                first = o.line_for(rel, 2)
                self.assertEqual((first["type"], first["text"]), ("Card", COUNTING_OTHERS))  # at once, not waited on
                self.assertIsNone(o.line_for("app/App/Screen.swift", 1))  # not a component's file
                gate.set()
                self.assertTrue(wait_for(lambda: o.line_for(rel, 2)["text"] == "4 other places use this"))
            finally:
                reach.places = real


if __name__ == "__main__":
    unittest.main()
