"""Plan 4 step 1: the stop sequence, as a table of queue state x app state x real data. No real app: the app, InjectionNext
and the record are fakes; the apply queue is the real one."""
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import stop
from helper.applyqueue import ApplyQueue
from tests.helper.test_queue import FakeEdits, tree, wait_for


class FakeApp:
    """A process that quits `after` seconds after the quit event, or never (`after=None`)."""

    def __init__(self, after: float | None = 0.1, bridge: bool = True):
        self.alive, self.after, self.bridge = True, after, bridge
        self.quit_at = None
        self.signals = []

    def quit(self):
        self.quit_at = time.time()
        if self.after is not None:
            threading.Timer(self.after, lambda: setattr(self, "alive", False)).start()


class FakeHelper:
    def __init__(self, root: Path, app: FakeApp | None, queue: bool = True):
        self.lock = threading.Lock()
        self.paths = SimpleNamespace(run_dir=root / "run")
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        self.fake = app
        self.app = {"conn": object() if app and app.bridge else None}
        self.app_rec = {"appName": "StandIn", "watch": SimpleNamespace(stop=lambda: self.order.append("watch"))} if app else None
        self.setup = {"running": False}
        self.worktree = None
        self.order: list[str] = []
        self.logs: list[tuple] = []
        self.stopping = False
        self.exited = False
        self.edits = None
        if queue:
            fe = FakeEdits(tree(root / "wt"), apply_s=0.01)
            fe.h = SimpleNamespace(log=lambda *a, **k: None)
            self.edits = SimpleNamespace(queue=ApplyQueue(fe), names=None)

    def log(self, event, **kw):
        self.logs.append((event, kw))

    def quit_app(self):
        self.order.append("quit event")
        self.fake.quit()

    def shutdown(self):
        self.exited = True


class StopTable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.real_cleared = []
        self.inj = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_stop(self, h, **kw):
        app = h.fake
        rec = {"pid": 4242, "executable": "/x/StandIn"}
        with mock.patch("helper.appctl.running", lambda paths: rec if app and app.alive else None), \
                mock.patch("helper.datacheck.process_alive", lambda pid: bool(app and app.alive)), \
                mock.patch("helper.injection.stop", lambda paths, app_running: (h.order.append("injection"), {"was": 7})[1]), \
                mock.patch.object(stop, "end_real_data", lambda hh, why: (h.order.append("real data"), self.real_cleared.append(why), True)[2]), \
                mock.patch.object(stop, "stop_lsp", lambda hh: (h.order.append("lsp"), {"was": 9})[1]), \
                mock.patch.object(stop, "BRIDGE_WAIT_S", 0.3), mock.patch.object(stop, "DRAIN_S", 1.0), \
                mock.patch("os.kill", lambda *a: app.signals.append(a) if app else None):
            out = stop.run(h, **kw)
        time.sleep(0.4)
        if out.get("ok") and kw.get("exit_helper", True):  # the helper exits from a timer; a loaded machine is late
            wait_for(lambda: h.exited)
        return out

    # queue empty x app states

    def test_nothing_running_stops_without_a_question(self):
        h = FakeHelper(self.root, None)
        out = self.run_stop(h)
        self.assertTrue(out["ok"])
        self.assertEqual(out["line"], "Stopped.")
        self.assertNotIn("ask", out)
        self.assertEqual(h.order, ["real data", "injection", "lsp"])
        self.assertTrue(h.exited)

    def test_app_quits_by_its_event_then_injection_lsp_helper_in_order(self):
        h = FakeHelper(self.root, FakeApp(after=0.2))
        out = self.run_stop(h)
        self.assertTrue(out["ok"], out)
        self.assertEqual(h.order, ["quit event", "watch", "real data", "injection", "lsp"])
        self.assertEqual([s["step"] for s in out["steps"]], ["copies", "queue", "app", "real data", "injection", "lsp", "helper"])
        self.assertEqual(out["steps"][2]["how"], "quit event")
        self.assertEqual(h.fake.signals, [])
        self.assertTrue(h.exited)

    def test_app_that_refuses_the_quit_stops_nothing_else_asks_and_is_never_signalled(self):
        h = FakeHelper(self.root, FakeApp(after=None))
        t = time.time()
        out = self.run_stop(h, app_wait=1.0)
        self.assertGreaterEqual(time.time() - t, 1.0)
        self.assertFalse(out["ok"])
        self.assertTrue(out["ask"] and out["force"])
        self.assertEqual(out["question"], "StandIn didn't close within 30 s. Force it closed? Anything it hasn't saved is lost. "
                                          "Nothing else was stopped yet.")
        self.assertEqual(out["line"], "StandIn didn't close within 30 s, so nothing else was stopped. Close it yourself, "
                                      "then run `/swift-live-edit:stop` again.")
        self.assertEqual(h.order, ["quit event"])  # no watch stop, no InjectionNext, no LSP
        self.assertEqual(h.fake.signals, [])
        self.assertFalse(h.exited)
        self.assertFalse(h.stopping)

    def test_with_no_one_to_ask_the_refusal_is_final(self):
        h = FakeHelper(self.root, FakeApp(after=None))
        out = self.run_stop(h, app_wait=0.3, can_ask_force=False)
        self.assertTrue(out["refused"])
        self.assertNotIn("ask", out)
        self.assertEqual(h.fake.signals, [])

    def test_after_the_yes_force_is_one_term_and_never_sigkill(self):
        import signal
        h = FakeHelper(self.root, FakeApp(after=None))
        stop.QUIT_SENT.clear()
        first = self.run_stop(h, app_wait=0.3)
        self.assertTrue(first["ask"])
        h.fake.after = 0.1  # the app takes TERM
        app = h.fake

        def kill(pid, sig):
            app.signals.append(sig)
            if sig == signal.SIGTERM:
                threading.Timer(0.1, lambda: setattr(app, "alive", False)).start()
        rec = {"pid": 4242, "executable": "/x/StandIn"}
        with mock.patch("helper.appctl.running", lambda paths: rec if app.alive else None), \
                mock.patch("helper.datacheck.process_alive", lambda pid: app.alive), \
                mock.patch("helper.injection.stop", lambda paths, app_running: {"was": 7}), \
                mock.patch.object(stop, "end_real_data", lambda hh, why: True), \
                mock.patch.object(stop, "stop_lsp", lambda hh: {"was": 9}), \
                mock.patch("os.kill", kill):
            out = stop.run(h, app_wait=0.3, force=True, exit_helper=False)
        self.assertTrue(out["ok"], out)
        self.assertEqual(app.signals, [signal.SIGTERM])
        self.assertEqual(out["steps"][2]["how"], "TERM, after the user's yes")
        self.assertEqual(h.order.count("quit event"), 1, "the quit event was sent again")

    def test_a_second_stop_after_a_refusal_answers(self):
        # Plan 6 step 8: the carried finding (a second `scripts/stop` hung 20 minutes; the write is in test_send.py).
        h = FakeHelper(self.root, FakeApp(after=None))
        stop.QUIT_SENT.clear()
        self.assertTrue(self.run_stop(h, app_wait=0.3)["ask"])
        t = time.time()
        again = self.run_stop(h, app_wait=0.3)
        self.assertLess(time.time() - t, 3)
        self.assertTrue(again["ask"] and again["force"])
        self.assertEqual(again["steps"][2]["why"], "didn't close")
        self.assertEqual(h.fake.signals, [])

    def test_app_with_no_bridge_gets_the_quit_apple_event_by_pid(self):
        h = FakeHelper(self.root, FakeApp(after=0.1, bridge=False))
        sent = []
        with mock.patch.object(stop, "quit_event_by_pid", lambda pid: (sent.append(pid), h.fake.quit(), "sent")[2]):
            out = self.run_stop(h)
        self.assertTrue(out["ok"], out)
        self.assertEqual(sent, [4242])
        self.assertEqual(out["steps"][2]["how"], "quit event (Apple event)")
        self.assertEqual(h.fake.signals, [])

    def test_app_with_no_bridge_and_no_apple_event_is_not_forced(self):
        h = FakeHelper(self.root, FakeApp(after=0.1, bridge=False))
        with mock.patch.object(stop, "quit_event_by_pid", lambda pid: "none"):
            out = self.run_stop(h)
        self.assertTrue(out["ask"] and out["force"])
        self.assertIn("isn't answering", out["line"])
        self.assertEqual(h.order, [])
        self.assertEqual(h.fake.signals, [])

    # queue states

    def test_a_frozen_batch_is_written_before_the_app_goes(self):
        h = FakeHelper(self.root, FakeApp(after=0.05))
        q = h.edits.queue
        q.apply_delay_s = 0.5
        with q.cv:
            q.held["a.swift"] = {"rel": "a.swift", "old": "1", "new": "2", "at": time.time()}
        q.freeze()
        out = self.run_stop(h)
        self.assertTrue(out["ok"], out)
        self.assertEqual(h.edits.queue.e.applied, [("file", "a.swift", "2")])
        self.assertEqual(out["steps"][1]["unwritten"], 0)

    def _held_panel(self, h, delay=5.0):
        q = h.edits.queue
        q.apply_delay_s = delay
        with q.cv:
            q.held["a.swift"] = {"rel": "a.swift", "old": "1", "new": "2", "at": time.time()}
        q.freeze()
        wait_for(lambda: q.busy is not None)
        threading.Thread(target=lambda: q.run_panel(lambda: None, rel="App/CardView.swift"), daemon=True).start()
        wait_for(lambda: q.panels)

    def test_an_unwritten_edit_asks_and_stops_nothing(self):
        h = FakeHelper(self.root, FakeApp(after=0.05))
        self._held_panel(h)
        out = self.run_stop(h)
        self.assertFalse(out["ok"])
        self.assertTrue(out["ask"])
        self.assertIn("`App/CardView.swift`", out["question"])
        self.assertEqual(h.order, [])
        self.assertTrue(h.fake.alive)
        self.assertFalse(h.stopping)

    def test_after_yes_the_edit_is_given_up_and_everything_stops(self):
        h = FakeHelper(self.root, FakeApp(after=0.05))
        self._held_panel(h)
        out = self.run_stop(h, ask=False)
        self.assertTrue(out["ok"], out)
        self.assertEqual(h.order[0], "quit event")

    def test_the_idle_exit_waits_for_an_unwritten_edit(self):
        h = FakeHelper(self.root, FakeApp(after=0.05))
        self._held_panel(h)
        out = self.run_stop(h, ask=False, on_unwritten="wait")
        self.assertTrue(out["waiting"])
        self.assertEqual(h.order, [])

    def test_a_second_stop_while_one_runs_is_refused(self):
        h = FakeHelper(self.root, None)
        h.stopping = True
        self.assertEqual(stop.run(h)["error"], "already stopping")

    # real data

    def test_stop_ends_a_real_data_run(self):
        h = FakeHelper(self.root, FakeApp(after=0.1))
        out = self.run_stop(h, why="stop")
        self.assertTrue(out["ok"])
        self.assertEqual(self.real_cleared, ["stop"])
        self.assertLess(h.order.index("quit event"), h.order.index("real data"))

    def test_a_refused_quit_keeps_the_real_data_record(self):  # and so does the question
        h = FakeHelper(self.root, FakeApp(after=None))
        self.run_stop(h, app_wait=0.3)
        self.assertEqual(self.real_cleared, [])


class CopyInProgress(unittest.TestCase):
    def test_a_working_copy_child_is_killed_and_a_safety_copy_is_waited_for(self):
        from helper import datacopy
        h = SimpleNamespace(setup={"running": False})
        killed = []
        datacopy.ACTIVE.clear()
        datacopy.ACTIVE.update({101: {"partial": "/x/.partial-a", "standalone": False},
                                102: {"partial": "/y/.partial-b", "standalone": True}})
        def kill(pid, sig):  # the copies end 0.3 s after the kill, so a slow start of the test can't eat the wait
            killed.append(pid)
            threading.Timer(0.3, datacopy.ACTIVE.clear).start()
        with mock.patch("os.kill", kill):
            out = stop.cancel_copies(h)
        self.assertEqual(killed, [101])
        self.assertGreaterEqual(out["setupWaitS"], 0.25)


class Line(unittest.TestCase):
    def test_counts_uncommitted_files_and_names_the_branch(self):
        with tempfile.TemporaryDirectory() as d:
            g = lambda *a: subprocess.run(["/usr/bin/git", "-C", d, *a], check=True, capture_output=True)  # noqa: E731
            g("init", "-q", "-b", "feature/x")
            for name in ("a", "b", "c"):
                (Path(d) / name).write_text("1")
            g("add", "-A")
            g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
            self.assertEqual(stop.stopped_line(*stop.uncommitted(Path(d))), "Stopped.")
            for name in ("a", "b", "c"):
                (Path(d) / name).write_text("2")
            self.assertEqual(stop.stopped_line(*stop.uncommitted(Path(d))),
                             "Stopped. 3 files have uncommitted edits on `feature/x`.")
            self.assertEqual(stop.stopped_line(1, "main"), "Stopped. 1 file has uncommitted edits on `main`.")

    def test_an_untracked_live_edit_json_alone_is_not_counted(self):
        """Slice 9 step 2 (#35 Q6): the plugin's own untracked config is not an edit; anything else still counts."""
        with tempfile.TemporaryDirectory() as d:
            g = lambda *a: subprocess.run(["/usr/bin/git", "-C", d, *a], check=True, capture_output=True)  # noqa: E731
            g("init", "-q", "-b", "main")
            (Path(d) / "a.swift").write_text("1")
            g("add", "-A")
            g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
            (Path(d) / "live-edit.json").write_text("{}")
            self.assertEqual(stop.stopped_line(*stop.uncommitted(Path(d))), "Stopped.")
            (Path(d) / "a.swift").write_text("2")  # a tracked change still counts
            self.assertEqual(stop.stopped_line(*stop.uncommitted(Path(d))),
                             "Stopped. 1 file has uncommitted edits on `main`.")
            (Path(d) / "a.swift").write_text("1")
            (Path(d) / "New.swift").write_text("x")  # an untracked file Claude made still counts
            self.assertEqual(stop.uncommitted(Path(d))[0], 1)
            sub = Path(d) / "Sub"
            sub.mkdir()
            (sub / "live-edit.json").write_text("{}")  # only the root config is left out
            (Path(d) / "New.swift").unlink()
            self.assertEqual(stop.uncommitted(Path(d))[0], 1)

    def test_a_project_in_a_subfolder_leaves_its_own_config_out(self):
        """The code review of 9a: porcelain paths are from the repo's root, so the config is `App/live-edit.json`."""
        with tempfile.TemporaryDirectory() as d:
            g = lambda *a: subprocess.run(["/usr/bin/git", "-C", d, *a], check=True, capture_output=True)  # noqa: E731
            g("init", "-q", "-b", "main")
            app = Path(d) / "App"
            app.mkdir()
            (app / "a.swift").write_text("1")
            g("add", "-A")
            g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x")
            (app / "live-edit.json").write_text("{}")
            self.assertEqual(stop.stopped_line(*stop.uncommitted(app)), "Stopped.")
            (app / "a.swift").write_text("2")
            self.assertEqual(stop.uncommitted(app)[0], 1)


if __name__ == "__main__":
    unittest.main()
