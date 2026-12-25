"""The helper never loses track of an app that is running on the user's real data. An app that won't quit keeps
its record until it has closed, and nothing is launched on real data unless the record was written (spec "Real data, until
Stop"). Stand-ins only, on a scratch home: no app, InjectionNext, build or database."""
import errno
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper import test_failed_setup_real_data as failed
from tests.helper.test_failed_setup_real_data import CLONE, NEW_PID, PID
from tests.helper.test_rebuild_branch import FakeEdits
from helper import appctl, daemon, datamode, reasons
from helper.landing import Landing
from helper.routes import Notices, Routes


def disk_full(*a, **k):
    raise OSError(errno.ENOSPC, "No space left on device")


def wont_quit(*a, **k):
    raise RuntimeError(f"the app {PID} didn't stop")


class Routed(failed.Base):
    """A helper with the page's notices and a Rebuild that only records which data it was asked for."""

    def setUp(self):
        super().setUp()
        self.rebuilds: list = []
        self.busy = False
        self.routes = SimpleNamespace(rebuilding=None, notices=Notices(), turn_busy=lambda: self.busy,
                                      rebuild=lambda real=None: self.rebuilds.append(real) or {"ok": True})
        self.h.edits = SimpleNamespace(routes=self.routes)
        self.rd = datamode.RealData(self.h)
        self.h.real_data = self.rd
        self.ctx = SimpleNamespace(config=SimpleNamespace(data=SimpleNamespace(code=["App/Store.swift"], file="x.store")))

    def change(self, rel="App/Store.swift"):
        return self.rd.on_tree_changes(self.ctx, [{"rel": rel, "old": "", "new": "import SwiftData\n" if "Store" in rel
                                                   else "// a view\n"}])

    def notices(self) -> dict:
        return {n["kind"]: n["text"] for n in self.routes.notices.visible()}


class DataCodeChangeAndTheAppWontQuit(Routed):
    def setUp(self):
        super().setUp()
        self.real_data_run()
        self.quit = mock.Mock(side_effect=wont_quit)
        p = mock.patch.object(appctl, "stop", self.quit)
        p.start()
        self.addCleanup(p.stop)

    def test_the_record_stays_and_nothing_reaches_the_app(self):
        self.assertTrue(self.change(), "the change was let through to an app on real data")
        self.assertEqual(self.record()["pid"], PID)
        self.assertEqual(self.h.app_rec["data"]["mode"], "real")
        self.assertEqual(self.rebuilds, [])
        self.assertIn("didn't close, so it's still on your real data", self.notices()["real-data-stuck"])
        self.assertNotIn("step-back", self.notices(), "it says the app is back on the copy")
        self.assertTrue(self.change("App/View.swift"), "a later change went into an app that is to close")
        self.assertEqual(self.quit.call_count, 1)

    def test_the_run_ends_once_the_app_has_closed(self):
        self.change()
        for _ in range(3):
            self.assertIsNone(self.rd.session_tick())
        self.assertEqual((self.quit.call_count, self.record()["pid"]), (1, PID), "the app was sent another quit")
        self.pid = None  # the user closed it
        self.assertEqual(self.rd.session_tick(), "back")
        self.assertIsNone(self.record())
        self.assertEqual((self.rebuilds, self.h.app_rec["data"]["mode"]), ([False], "stepped-back"))
        self.assertNotIn("ending", self.h.app_rec)
        self.assertEqual(list(self.notices()), ["step-back"])
        self.assertIsNone(self.rd.session_tick())
        self.assertEqual(self.rebuilds, [False])

    def test_an_open_turn_holds_the_rebuild(self):
        self.change()
        self.busy, self.pid = True, None
        self.rd.session_tick()
        self.assertEqual((self.record(), self.rebuilds, self.rd.pending), (None, [], True))

    def test_a_setup_that_is_running_is_left_to_close_it(self):
        self.change()
        self.pid = None
        self.h.setup["running"] = True
        self.assertIsNone(self.rd.session_tick())
        self.assertEqual((self.record()["pid"], self.rebuilds), (PID, []))

    def test_the_pages_rebuild_no_longer_keeps_real_data(self):
        self.change()
        asked: list = []
        (self.root / "fake").mkdir()
        edits = FakeEdits(self.root / "fake", {})
        edits.h = self.h
        routes = Routes(edits)
        routes.router.warm = lambda ctx: None
        edits.ctx = lambda: SimpleNamespace(copy=self.root / "copy")
        self.h.run_setup = lambda *a, **k: asked.append(k["real"]) or {"ok": False, "error": "x", "steps": []}
        routes.rebuild({})
        end = time.time() + 5
        while routes.rebuilding and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(asked, [False])

    def test_a_setup_that_closes_it_and_launches_nothing_takes_the_line_down(self):
        self.change()

        def closes_then_fails(*a, **k):
            self.pid = None
            return {"ok": False, "error": "build: x", "steps": []}, None
        with mock.patch.object(daemon.setup_mod, "setup", closes_then_fails):
            self.h.run_setup(self.app, rebuild=True)
        self.assertNotIn("real-data-stuck", self.notices())
        self.assertEqual(self.rd.session_tick(), "back", "a setup that launched nothing lost the run's end")
        self.assertEqual((self.record(), self.rebuilds, list(self.notices())), (None, [False], ["step-back"]))

    def test_nothing_is_applied_from_the_moment_the_quit_is_sent(self):
        seen: list = []

        def slow(*a, **k):
            self.pid = None  # it closes while the quit is being waited for, and the watch looks in just then
            seen.extend([datamode.not_applied(self.h.app_rec), self.rd.session_tick()])
            return {"was": PID, "how": "quit event"}
        self.quit.side_effect = slow
        self.change()
        self.assertIn("still on your real data", seen[0])
        self.assertIsNone(seen[1], "the tick ended the run that the quit's own call ends")
        self.assertEqual((self.rebuilds, datamode.not_applied(self.h.app_rec)), ([False], None))

    def test_no_reload_and_no_live_value_reaches_the_app(self):
        self.change()
        inject = mock.Mock()
        landing = Landing(self.h, None, data_guard=None, classify=None, inject=inject, app=None)
        out = landing._reload(None, "App/View.swift", 1, {}, {}, 0.0)
        self.assertIn("nothing is applied to it until it closes", out["result"])
        inject.regenerate.assert_not_called()  # InjectionNext reloads whatever is saved into the copy
        for cmd in ("live", "liveClear", "reset"):  # a value set before stays as it was, too
            self.assertIn("still on your real data", self.h.ask_app(cmd)["error"], cmd)
        self.assertEqual(self.h.ask_app("insp state")["error"], "app not connected", "a look at the app was refused too")

    def test_a_stop_in_progress_is_left_to_end_it(self):
        self.change()
        self.pid, self.h.stopping = None, True
        self.assertIsNone(self.rd.session_tick())
        self.assertEqual((self.record()["pid"], self.rebuilds), (PID, []))

    def test_an_app_that_was_gone_by_the_signal_ends_the_run_at_once(self):
        def gone(*a, **k):
            self.pid = None
            raise ProcessLookupError(errno.ESRCH, "No such process")
        self.quit.side_effect = gone
        self.change()
        self.assertEqual((self.record(), self.rebuilds), (None, [False]))


class RestartAndTheAppWontQuit(Routed):
    def restart(self, stop=wont_quit):
        self.h.app_rec = None  # a new helper knows nothing but the files
        self.h.app["conn"] = object()
        with mock.patch.object(appctl, "stop", stop):
            daemon.resume_watch(self.h)
            for t in self.quit_threads():
                t.join(15)

    def test_the_record_stays_and_the_helper_knows_the_app_is_on_real_data(self):
        self.real_data_run()
        self.restart()
        self.assertEqual(self.record()["pid"], PID)
        self.assertEqual((self.h.app_rec["pid"], self.h.app_rec["data"]["mode"]), (PID, "real"))
        self.assertEqual(self.h.data_line()["id"], "real-data-banner")
        self.assertIn("didn't close when Swift Live Edit restarted", self.notices()["real-data-stuck"])
        self.assertTrue(self.change("App/View.swift"), "a change went into it")

    def test_it_is_known_as_real_data_while_the_quit_is_still_waiting(self):
        self.real_data_run()
        seen: list = []
        self.restart(lambda *a, **k: seen.append((self.h.app_rec or {}).get("data")) or {"was": PID})
        self.assertEqual([d["mode"] for d in seen], ["real"])
        self.assertIsNone(self.h.app_rec)
        self.assertIsNone(self.record())

    def test_the_record_goes_once_the_app_has_closed_with_no_rebuild(self):
        self.real_data_run()
        self.restart()
        self.assertIsNone(self.rd.session_tick())
        self.pid = None
        self.assertEqual(self.rd.session_tick(), "closed")
        self.assertEqual((self.record(), self.h.app_rec, self.rebuilds, self.notices()), (None, None, [], {}))

    def test_a_launch_that_never_got_its_pid_into_the_record_is_still_quit(self):
        datamode.write_record(self.paths, CLONE, {"mode": "real", "pid": None, "launching": 1.0, "dataCode": []})
        self.restart(self.fake_stop)
        self.assertEqual(self.stops, [PID])
        self.assertIsNone(self.record())

    def test_a_confirmed_run_that_had_not_launched_quits_nothing(self):
        datamode.write_record(self.paths, CLONE, {"mode": "real", "pid": None, "dataCode": []})
        self.restart(self.fake_stop)
        self.assertEqual(self.stops, [])
        self.assertIsNone(self.record())


class RunOnRealDataAndTheRecordCantBeWritten(Routed):
    def test_it_is_refused_and_nothing_is_rebuilt(self):
        self.h.app_rec = {"pid": PID, "data": {"mode": "copy", "dataCode": ["App/Store.swift"]}, "appName": "Demo"}
        ctx = SimpleNamespace(facts=SimpleNamespace(app_name="Demo"), config=self.ctx.config)
        self.ctx.config.data.base = "applicationSupport"
        self.ctx.config.data.folder = "Demo"
        safety = {"file": "/s.sqlite", "madeAt": 0, "size": 1, "integrity": "ok", "removed": []}
        with mock.patch.object(self.rd, "_ctx", lambda: ctx), mock.patch.object(self.rd, "_gate", lambda: None), \
                mock.patch.object(datamode, "holders", lambda *a: {"refusal": None, "lock": "undeclared", "holders": []}), \
                mock.patch.object(datamode, "make_safety_copy", lambda *a: safety), \
                mock.patch.object(datamode, "data_code_set", lambda ctx: []), \
                mock.patch.object(datamode, "fingerprint", lambda *a: {}), \
                mock.patch.object(datamode, "key_for", lambda data: "k"), \
                mock.patch.object(datamode, "write_private", disk_full):
            out = self.rd.start()
        self.assertEqual((out["ok"], out["id"]), (False, "real-data-not-recorded"))
        self.assertEqual(out["sentence"], reasons.real_data_not_recorded("Demo", "").reason.sentence)
        self.assertEqual((self.rebuilds, self.record(), self.h.app_rec["data"]["mode"]), ([], None, "copy"))


class RebuildOnRealDataAndTheRecordCantBeWritten(failed.RealLaunch):
    def writes_that_work(self, n: int):
        """`write_record` working `n` times, then the disk is full for good."""
        write, left = datamode.write_record, [n]

        def fail(*a, **k):
            if not left[0]:
                disk_full()
            left[0] -= 1
            return write(*a, **k)
        return mock.patch.object(datamode, "write_record", fail)

    def setUp(self):
        super().setUp()
        datamode.write_record(self.paths, CLONE, {"mode": "real", "pid": PID, "session": None, "dataCode": []})
        self.h.app_rec = {"pid": PID, "watch": None, "data": {"mode": "real"}, "appName": "Demo"}

    def test_the_app_that_is_up_is_not_touched(self):
        rec = self.h.app_rec
        with self.writes_that_work(0):
            row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertEqual((row["ok"], row["refusal"]["id"]), (False, "real-data-not-recorded"))
        self.assertEqual((self.stops, self.watched), ([], []))
        self.assert_real_app_left(rec)

    def test_a_record_that_fails_after_the_old_app_closed_launches_nothing(self):
        with self.writes_that_work(1):
            row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertEqual(row["refusal"]["id"], "real-data-not-recorded")
        self.assertTrue(row["error"].startswith("launch: "), row["error"])
        self.assertEqual((self.stops, self.pid, self.h.app_rec), ([PID], None, None))

    def test_the_page_says_why_even_when_the_record_cannot_be_cleared_either(self):
        (self.root / "fake").mkdir()
        edits = FakeEdits(self.root / "fake", {})
        edits.h = self.h
        edits.ctx = lambda: SimpleNamespace(copy=self.root / "copy")
        routes = Routes(edits)
        routes.router.warm = lambda ctx: None
        self.h.edits = SimpleNamespace(routes=routes, holding_copy=edits.holding_copy)
        with self.writes_that_work(1), mock.patch.object(datamode, "clear_record", disk_full):
            routes.rebuild(real=True)
            end = time.time() + 5
            while routes.rebuilding and time.time() < end:
                time.sleep(0.02)
        text = {n["kind"]: n["text"] for n in routes.notices.visible()}["rebuild-failed"]
        self.assertEqual(text, "The rebuild failed: " + reasons.real_data_not_recorded("Demo", "").reason.sentence)

    def test_a_helper_restarted_after_the_pid_could_not_be_written_quits_the_app(self):
        with self.writes_that_work(2):
            self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertIsNone(self.record()["pid"])
        self.stops.clear()
        fresh = daemon.Helper(self.paths)
        fresh.app["conn"] = object()
        daemon.resume_watch(fresh)
        for t in self.quit_threads():
            t.join(15)
        self.assertEqual(self.stops, [NEW_PID])
        self.assertIsNone(self.record())


class TheFilesARestartReads(failed.Base):
    def setUp(self):
        self.launch, self.running = appctl.launch, appctl.running  # the real ones, before the base fakes them
        super().setUp()

    def test_a_private_file_written_in_parts_is_whole(self):
        target = self.paths.state / "x.json"
        write = datamode.os.write
        with mock.patch.object(datamode.os, "write", lambda fd, data: write(fd, bytes(data[:3]))):
            datamode.write_private(self.paths, target, '{"pid": 4242}', record=False)
        self.assertEqual(json.loads(target.read_text()), {"pid": 4242})

    def test_a_private_file_cut_off_by_a_full_disk_leaves_the_old_one(self):
        target = self.paths.state / "x.json"
        datamode.write_private(self.paths, target, '{"pid": 1}', record=False)
        write, calls = datamode.os.write, []

        def part_then_full(fd, data):
            calls.append(fd)
            return disk_full() if len(calls) > 1 else write(fd, bytes(data[:3]))
        with mock.patch.object(datamode.os, "write", part_then_full), self.assertRaises(OSError):
            datamode.write_private(self.paths, target, '{"pid": 4242}', record=False)
        self.assertEqual(json.loads(target.read_text()), {"pid": 1})
        self.assertEqual([p.name for p in self.paths.state.glob(".x.json*")], [])

    def test_the_worktree_is_still_known_after_a_setup_on_a_full_disk(self):
        write_text = Path.write_text

        def full(path, *a, **k):
            if path.name.startswith("worktree.json"):
                path.open("w").close()  # the file is opened and emptied before the write fails
                disk_full()
            return write_text(path, *a, **k)
        with mock.patch.object(Path, "write_text", full):
            row = self.h.run_setup(self.app, rebuild=True)
        self.assertFalse(row["ok"])
        self.assertFalse(self.h.setup["running"])
        self.assertEqual(json.loads((self.paths.state / "worktree.json").read_text()), {"path": str(self.app)})

    def test_an_app_whose_pid_file_cannot_be_written_is_not_left_running(self):
        appctl.pid_file(self.paths).mkdir(parents=True)  # `os.replace` onto a folder fails
        child = mock.Mock(pid=NEW_PID)
        with mock.patch.object(appctl.subprocess, "Popen", return_value=child), self.assertRaises(OSError):
            self.launch(self.paths, Path("/nowhere/Demo"), {}, self.root / "app.log")
        child.terminate.assert_called_once_with()

    def test_a_full_disk_doesnt_turn_a_refusal_into_an_error(self):
        for f in (self.h.events_log, self.paths.state / "setup-runs.jsonl"):
            f.unlink(missing_ok=True)
            f.mkdir(parents=True)  # every write to it raises an OSError
        refusal = reasons.real_data_not_recorded("Tidepool", "No space left on device")

        def refused(*a, **k):
            raise refusal
        with mock.patch.object(daemon.setup_mod, "setup", refused):
            row = self.h.run_setup(self.app, rebuild=True)
        self.assertEqual(row["refusal"]["id"], "real-data-not-recorded")

    def test_an_app_that_term_didnt_close_is_still_known(self):
        child = mock.Mock(pid=4242)
        child.wait.side_effect = appctl.subprocess.TimeoutExpired("app", 5)
        child.poll.return_value = None
        self.addCleanup(appctl._unfiled.clear)
        appctl.pid_file(self.paths).unlink(missing_ok=True)
        with mock.patch.object(appctl.subprocess, "Popen", return_value=child), \
                mock.patch.object(appctl.os, "replace", disk_full), self.assertRaises(OSError):
            self.launch(self.paths, Path("/x/App"), {}, self.paths.state / "app.log")
        self.assertEqual(self.running(self.paths)["pid"], 4242, "its record would be cleared under it")
        child.poll.return_value = 0
        self.assertIsNone(self.running(self.paths))


if __name__ == "__main__":
    unittest.main()
