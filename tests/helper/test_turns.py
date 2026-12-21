"""Plan 2 step 4: the turn state machine, row by row, and the hold through the real apply queue. No app."""
import io
import os
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import FakeEdits, tree, wait_for
from helper.applyqueue import ApplyQueue
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.turns import TABLE, TurnMachine, Turns

WT = "/tmp/wt-turns-test"
STATES = ("closed", "open", "closing")
EVENTS = ("UserPromptSubmit", "Stop", "StopFailure", "ReloadNow", "BatchDone", "Dropped", "Blocked", "Interrupted",
          "SessionStart", "PreToolUse")
EXPECTED = {  # the plan's §6.9 for steps 4 and 5, written out: (state, event) -> (next, actions)
    ("closed", "UserPromptSubmit"): ("open", ("open",)),
    ("open", "UserPromptSubmit"): ("open", ()),
    ("closing", "UserPromptSubmit"): ("open", ("reopen",)),
    ("closed", "Stop"): ("closed", ()),
    ("open", "Stop"): ("closing", ("freeze",)),
    ("closing", "Stop"): ("closing", ()),
    ("closed", "StopFailure"): ("closed", ()),
    ("open", "StopFailure"): ("closed", ("release",)),
    ("closed", "ReloadNow"): ("closed", ("release",)),
    ("open", "ReloadNow"): ("open", ("release",)),
    ("closing", "ReloadNow"): ("closing", ("release_after",)),
    ("closing", "BatchDone"): ("closed", ("release_after",)),
    ("closing", "Dropped"): ("closed", ("release_after",)),
    ("closing", "Blocked"): ("open", ("reopen",)),  # step 6
    ("open", "Interrupted"): ("closed", ("release",)),  # step 7
}


class TableTests(unittest.TestCase):
    def test_every_row(self):
        for state in STATES:
            for event in EVENTS:
                with self.subTest(state=state, event=event):
                    m = TurnMachine()
                    m.state = state
                    before, to, actions = m.on(event)
                    want = EXPECTED.get((state, event), (state, ()))
                    self.assertEqual((to, actions), want)
                    self.assertEqual(m.state, want[0])

    def test_table_has_no_rows_the_plan_does_not(self):
        self.assertEqual(set(TABLE), set(EXPECTED))


class HoldTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ctx = tree(root / "wt")
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        self.fake = FakeEdits(self.ctx)
        self.q = ApplyQueue(self.fake)
        self.h = SimpleNamespace(paths=paths, worktree=Path(WT), edits=SimpleNamespace(queue=self.q))
        self.t = Turns(self.h)
        self.h.turns = self.t
        self.q.hold_mode = self.t.hold_mode
        self.q.on_batch_done = self.t.batch_done
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "cwd": WT}}, "ticket")

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, event, sid="pinned-1"):
        """The hook's answer: its last line (a Stop that waits writes {"wait": true} first)."""
        out = io.BytesIO()
        self.t.on_hook({"event": event, "input": {"session_id": sid, "cwd": WT, "permission_mode": "auto"}}, out)
        return json.loads(out.getvalue().decode().splitlines()[-1])

    def test_changes_during_a_turn_are_held_and_released_at_stop(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.q.add_files([{"rel": "pkgs/ds/Sources/DesignSystem/Space.swift", "old": "a", "new": "b"}])
        time.sleep(0.4)
        self.assertEqual(self.fake.applied, [])
        self.assertEqual(self.t.status()["held"], ["app/App/AppView.swift", "pkgs/ds/Sources/DesignSystem/Space.swift"])
        self.assertEqual(self.hook("Stop"), {"output": None})  # answered after the batch was applied
        self.assertEqual(self.t.machine.state, "closed")
        self.assertEqual(len(self.fake.applied), 2)
        self.assertEqual([a[1] for a in self.fake.applied], ["pkgs/ds/Sources/DesignSystem/Space.swift", "app/App/AppView.swift"])

    def test_an_unpinned_session_neither_opens_nor_closes_the_turn(self):
        self.hook("UserPromptSubmit", sid="other")
        self.assertEqual(self.t.machine.state, "closed")
        self.hook("UserPromptSubmit")
        self.hook("Stop", sid="other")
        self.assertEqual(self.t.machine.state, "open")

    def test_reload_now_releases_and_later_changes_are_held_again(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.assertEqual(self.t.reload_now()["released"], ["app/App/AppView.swift"])
        self.assertTrue(wait_for(lambda: len(self.fake.applied) == 1))
        self.q.add_files([{"rel": "pkgs/kit/Sources/Core/Model.swift", "old": "a", "new": "b"}])
        time.sleep(0.4)
        self.assertEqual(len(self.fake.applied), 1)
        self.assertEqual(self.t.status()["held"], ["pkgs/kit/Sources/Core/Model.swift"])
        self.assertEqual(self.t.machine.state, "open")

    def test_stop_failure_closes_and_releases(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.hook("StopFailure")
        self.assertEqual(self.t.machine.state, "closed")
        self.assertTrue(wait_for(lambda: len(self.fake.applied) == 1))

    def test_held_file_coalesces_keeping_the_first_old_side(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "v0", "new": "v1"}])
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "v1", "new": "v2"}])
        self.q.join_held("app/App/AppView.swift", "v3")  # a panel write to the held file
        self.assertEqual(self.q.held["app/App/AppView.swift"]["old"], "v0")
        self.hook("Stop")
        self.assertTrue(wait_for(lambda: self.fake.applied == [("file", "app/App/AppView.swift", "v3")]))


if __name__ == "__main__":
    unittest.main()


class StopWaitTests(unittest.TestCase):
    """The Stop wait against the real queue with a slow fake apply."""

    def setUp(self):
        HoldTests.setUp(self)
        self.fake.apply_s = 0.4

    def tearDown(self):
        self.tmp.cleanup()

    hook = HoldTests.hook

    def test_stop_waits_for_the_batch_and_changes_while_closing_are_their_own_batch(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        out = io.BytesIO()
        import threading
        t = threading.Thread(target=lambda: self.t.on_hook(
            {"event": "Stop", "input": {"session_id": "pinned-1", "cwd": WT}}, out))
        t.start()
        self.assertTrue(wait_for(lambda: self.t.machine.state == "closing"))
        self.q.add_files([{"rel": "pkgs/kit/Sources/Core/Model.swift", "old": "a", "new": "b"}])  # while closing
        self.assertEqual(self.t.status()["after"], ["pkgs/kit/Sources/Core/Model.swift"])
        t.join(5)
        lines = [json.loads(l) for l in out.getvalue().decode().splitlines()]
        self.assertEqual(lines, [{"wait": True}, {"output": None}])
        self.assertTrue(wait_for(lambda: len(self.fake.applied) == 2))
        self.assertEqual([a[1] for a in self.fake.applied], ["app/App/AppView.swift", "pkgs/kit/Sources/Core/Model.swift"])
        self.assertEqual(self.t.machine.state, "closed")

    def test_a_stop_with_nothing_held_is_answered_at_once(self):
        self.hook("UserPromptSubmit")
        out = io.BytesIO()
        self.t.on_hook({"event": "Stop", "input": {"session_id": "pinned-1", "cwd": WT}}, out)
        self.assertEqual(out.getvalue().decode().splitlines(), ['{"output": null}'])
        self.assertEqual(self.t.machine.state, "closed")

    def test_reopen_while_closing_holds_the_separate_list_again(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        with self.t.mlock:
            self.t.machine.state = "closing"  # as if the Stop had been answered at 170 s
        self.q.add_files([{"rel": "pkgs/kit/Sources/Core/Model.swift", "old": "a", "new": "b"}])
        self.hook("UserPromptSubmit")
        self.assertEqual(self.t.machine.state, "open")
        self.assertIn("pkgs/kit/Sources/Core/Model.swift", self.t.status()["held"])


class CompileErrorTests(unittest.TestCase):
    """Step 6: a batch that doesn't compile is answered with one block per turn, then goes to the panel only."""

    def setUp(self):
        HoldTests.setUp(self)
        self.lines = []
        self.h.edits.lines = self.lines
        self.h.edits.routes = None
        err = "packages/x/InboxView.swift:81:47: error: type 'Space' has no member 's99'"

        def apply_files(items):
            return {"reloads": [{"file": i["rel"], "result": "error", "cleanErrors": [err]} for i in items]}
        self.fake.apply_files = apply_files

    def tearDown(self):
        self.tmp.cleanup()

    hook = HoldTests.hook

    def stop(self, active=False):
        out = io.BytesIO()
        self.t.on_hook({"event": "Stop", "input": {"session_id": "pinned-1", "cwd": WT, "stop_hook_active": active}}, out)
        return json.loads(out.getvalue().decode().splitlines()[-1])

    def test_one_block_then_let_claude_stop_with_a_panel_line(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        first = self.stop()
        self.assertEqual(first["output"]["decision"], "block")
        self.assertIn("packages/x/InboxView.swift:81: type 'Space' has no member 's99'", first["output"]["reason"])
        self.assertEqual(self.t.machine.state, "open")  # the extra attempt runs in the same turn; the hold resumes
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "b", "new": "c"}])
        self.assertEqual(self.t.status()["held"], ["app/App/AppView.swift"])
        second = self.stop(active=True)
        self.assertEqual(second, {"output": None})
        self.assertEqual(self.t.machine.state, "closed")
        self.assertTrue(self.lines[-1]["text"].startswith("Claude's change didn't compile and its extra attempt is used"))

    def test_a_new_turn_gets_its_attempt_back(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.stop()
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "b", "new": "c"}])
        self.stop(active=True)
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "c", "new": "d"}])
        self.assertEqual(self.stop()["output"]["decision"], "block")

    def test_a_stale_module_never_goes_to_claude(self):
        self.fake.apply_files = lambda items: {"reloads": [{"file": i["rel"], "result": "needs rebuild"} for i in items]}
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.assertEqual(self.stop(), {"output": None})
        self.assertEqual(self.t.machine.state, "closed")


class StatusSignalTests(unittest.TestCase):
    """Step 7: idle for 2 s, or the process gone, closes an open turn; waiting does not; a file of another session is ignored."""

    def setUp(self):
        HoldTests.setUp(self)
        self.dir = Path(self.tmp.name) / "sessions"
        self.dir.mkdir()
        self.t.status_dir = self.dir
        self.pid = os.getpid()
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "CLAUDE_PID": str(self.pid), "cwd": WT}},
                              "ticket")

    def tearDown(self):
        self.tmp.cleanup()

    hook = HoldTests.hook

    def write(self, status, sid="pinned-1", pid=None):
        (self.dir / f"{pid or self.pid}.json").write_text(json.dumps({"sessionId": sid, "status": status,
                                                                       "statusUpdatedAt": 1}))

    def open_with_one_held(self):
        self.hook("UserPromptSubmit")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])

    def test_idle_for_two_seconds_closes_and_releases(self):
        self.open_with_one_held()
        self.write("busy")
        self.assertIsNone(self.t.status_tick(100.0))
        self.write("idle")
        self.assertIsNone(self.t.status_tick(101.0))
        self.assertIsNone(self.t.status_tick(102.5))
        self.assertEqual(self.t.status_tick(103.1), "Interrupted")
        self.assertEqual(self.t.machine.state, "closed")
        self.assertTrue(wait_for(lambda: len(self.fake.applied) == 1))

    def test_idle_left_over_from_before_the_prompt_does_not_fire(self):
        self.open_with_one_held()
        self.write("idle")
        for t in (100.0, 103.0, 106.0):
            self.assertIsNone(self.t.status_tick(t))
        self.assertEqual(self.t.machine.state, "open")

    def test_idle_then_busy_again_does_not_fire(self):
        self.open_with_one_held()
        self.write("busy")
        self.t.status_tick(99.0)
        self.write("idle")
        self.t.status_tick(100.0)
        self.write("busy")
        self.t.status_tick(101.5)
        self.write("idle")
        self.assertIsNone(self.t.status_tick(102.5))
        self.assertEqual(self.t.machine.state, "open")

    def test_waiting_counts_as_open(self):
        self.open_with_one_held()
        self.write("waiting")
        for t in (100.0, 103.0, 110.0):
            self.assertIsNone(self.t.status_tick(t))
        self.assertEqual(self.t.machine.state, "open")

    def test_another_sessions_file_is_ignored_and_reported(self):
        self.open_with_one_held()
        self.write("busy")
        self.t.status_tick(99.0)
        self.write("idle", sid="someone-else")
        for t in (100.0, 103.0):
            self.assertIsNone(self.t.status_tick(t))
        self.assertEqual(self.t.status()["signal"], "other session")
        self.assertEqual(self.t.machine.state, "open")

    def test_process_gone_closes(self):
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "CLAUDE_PID": "999999", "cwd": WT}}, "ticket")
        self.open_with_one_held()
        self.assertEqual(self.t.status_tick(100.0), "Interrupted")
        self.assertEqual(self.t.machine.state, "closed")

    def test_not_read_while_closing(self):
        self.open_with_one_held()
        self.write("busy")
        self.t.status_tick(99.0)
        with self.t.mlock:
            self.t.machine.state = "closing"
        self.write("idle")
        self.assertIsNone(self.t.status_tick(100.0))
        self.assertIsNone(self.t.status_tick(105.0))
        self.assertEqual(self.t.machine.state, "closing")
