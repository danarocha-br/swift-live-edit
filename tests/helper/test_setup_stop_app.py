"""Slice 10 step 14: setup's step 2 (the running copy closes before the new one starts) never sends TERM without the user's
yes. A Rebuild used to TERM an app still open after 20 s (Tidepool's trial copy, in the gate); now it stops with
`app-didnt-close`, as `stop` asks (G12), and only `force` (the user's yes in chat) sends TERM. A real child process stands
in for the app; the plugin's state is in a scratch home."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import appctl, setup, stop
from helper.paths import Paths
from helper.reasons import Refusal


class StopApp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = Paths(home=root / "home", plugin_data=root / "home" / "pd")
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        self.app = subprocess.Popen(["/bin/sleep", "60"])
        appctl.pid_file(self.paths).write_text(json.dumps({"pid": self.app.pid, "executable": "/bin/sleep"}))
        self.short = mock.patch.object(stop, "APP_WAIT_S", 0.3)
        self.short.start()

    def tearDown(self):
        self.short.stop()
        if self.app.poll() is None:
            self.app.kill()
        self.app.wait()
        self.tmp.cleanup()

    def assert_asked(self, call) -> Refusal:
        with self.assertRaises(Refusal) as caught:
            call()
        r = caught.exception
        self.assertEqual(r.id, "app-didnt-close")
        self.assertEqual(r.sentence,
                         "StandIn didn't close, so Swift Live Edit couldn't start it again. Close it yourself, then try again.")
        self.assertEqual(r.extra["pid"], self.app.pid)
        self.assertIsNone(self.app.poll(), "the app got a signal without the user's yes")
        self.assertTrue(appctl.pid_file(self.paths).is_file(), "the record of an app still open must stay")
        return r

    def test_an_app_that_ignores_the_quit_event_is_asked_about_not_terminated(self):
        sent = []
        r = self.assert_asked(lambda: setup.stop_app(self.paths, lambda: sent.append(1), "StandIn"))
        self.assertEqual(sent, [1])
        self.assertEqual(r.extra["how"], "quit event")
        self.assertEqual(r.extra["question"],
                         "StandIn didn't close. Force it closed? Anything it hasn't saved is lost.")
        self.assertGreaterEqual(r.extra["waitedS"], 0.3)

    def test_with_no_bridge_it_sends_the_apple_event_by_pid_as_stop_does(self):
        pids = []
        with mock.patch.object(stop, "quit_event_by_pid", lambda pid: pids.append(pid) or "sent"):
            r = self.assert_asked(lambda: setup.stop_app(self.paths, None, "StandIn"))
        self.assertEqual(pids, [self.app.pid])
        self.assertEqual(r.extra["how"], "quit event (Apple event)")
        self.assertGreaterEqual(r.extra["waitedS"], 0.3)

    def test_with_no_bridge_and_no_apple_event_it_asks_at_once(self):
        with mock.patch.object(stop, "quit_event_by_pid", lambda pid: "refused"):
            r = self.assert_asked(lambda: setup.stop_app(self.paths, None, "StandIn"))
        self.assertLess(r.extra["waitedS"], 0.3)

    def test_a_quit_event_that_raises_is_still_waited_for(self):
        # An app that quits at once may drop the bridge before it answers (`stop.quit_app` says the same).
        def quits_and_drops_the_bridge():
            self.app.kill()
            raise ConnectionResetError("bridge closed")
        out = setup.stop_app(self.paths, quits_and_drops_the_bridge, "StandIn")
        self.assertEqual(out["how"], "quit event")

    def test_an_app_that_quits_on_the_quit_event_is_not_asked(self):
        out = setup.stop_app(self.paths, lambda: self.app.kill(), "StandIn")  # the app quitting by itself
        self.assertEqual(out["how"], "quit event")
        self.assertFalse(appctl.pid_file(self.paths).exists())

    def test_force_sends_term_after_the_yes(self):
        out = setup.stop_app(self.paths, lambda: None, "StandIn", force=True)
        self.assertEqual(out["how"], "TERM")
        self.app.wait(5)  # gone (the helper's own check may have reaped it, so its exit code isn't read here)

    def test_the_step_fails_the_setup_with_the_question(self):
        run = setup.Run("rebuild", say=lambda line: None)
        with self.assertRaises(setup.SetupFailed) as caught:
            run.step("stop app", setup.stop_app, self.paths, lambda: None, "StandIn", False)
        self.assertEqual(caught.exception.refusal.id, "app-didnt-close")
        entry = run.steps[-1]
        self.assertFalse(entry["ok"])
        self.assertIn("question", entry["refusal"]["extra"])
        self.assertIsNone(self.app.poll())

    def test_appctl_without_ask_still_terms_for_its_other_callers(self):
        # The real-data step-back and the quit on a helper restart keep their TERM: they protect the real data.
        out = appctl.stop(self.paths, None, limit=5)  # `term` defaults to True
        self.assertEqual(out["how"], "TERM")


class ThePageSaysIt(unittest.TestCase):
    def test_the_rebuild_notice_gives_the_sentence_and_nothing_else_does(self):
        from helper import routes
        refused = {"ok": False, "error": "stop app: StandIn didn't close, …",
                   "refusal": {"id": "app-didnt-close", "sentence": "StandIn didn't close, so Swift Live Edit couldn't start it "
                                                                    "again. Close it yourself, then try again."}}
        self.assertEqual(routes.own_sentence(refused), refused["refusal"]["sentence"])
        self.assertIsNone(routes.own_sentence({"ok": False, "error": "build: x", "refusal": {"id": "copy-kept-old"}}))
        self.assertIsNone(routes.own_sentence({"ok": False, "error": "build: x"}))

    def test_both_failed_branches_use_it(self):
        src = (support.PLUGIN_ROOT / "helper" / "routes.py").read_text()
        self.assertEqual(src.count("own_sentence(out)"), 2)  # the real-data launch and every other failed Rebuild


class ForceReachesTheSetup(unittest.TestCase):
    """`swift-live-edit rebuild --force` → the helper's `rebuild` request → `run_setup(force=True)`, and only that."""

    def test_the_request_carries_force_only_when_asked(self):
        from helper import daemon
        seen = []
        h = daemon.Helper.__new__(daemon.Helper)
        h.edits = None
        h.run_setup = lambda worktree, rebuild=False, force=False: seen.append((rebuild, force)) or {"ok": True}
        h.run_setup_holding_copy(Path("/x"), rebuild=True, force=True)
        h.run_setup_holding_copy(Path("/x"), rebuild=True)
        self.assertEqual(seen, [(True, True), (True, False)])

    def test_the_launcher_sends_force_only_with_the_flag(self):
        src = (support.PLUGIN_ROOT / "bin" / "swift-live-edit").read_text()
        self.assertIn('"force": "--force" in argv', src)


if __name__ == "__main__":
    unittest.main()
