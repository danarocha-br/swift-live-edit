"""A setup that fails leaves an app running on real data alone, its record in place; only a helper restart quits it (spec 8.5,
F9). Stand-ins only, on a scratch home: no app, InjectionNext, build or database."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.test_data_none import Watch
from tests.helper.test_rebuild_branch import FakeEdits
from helper import daemon, datamode, setup as setup_mod
from helper import paths as paths_mod
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.routes import Routes

CLONE = "0123456789ab"
PID = 4242
CONFIG = {
    "schema": 1,
    "entryPoints": [{"template": "reload-start", "file": "App/Panel.swift", "anchor": "let host = NSHostingView("}],
    "data": "none",
}


class Base(unittest.TestCase):
    def setUp(self):
        self.launch_as_written = setup_mod.launch
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / "app-clone"
        (self.app / "App").mkdir(parents=True)
        (self.app / "live-edit.json").write_text(json.dumps(CONFIG))
        (self.app / "App/Panel.swift").write_text("import SwiftUI\n")
        self.paths = Paths(home=self.root / "home", plugin_data=self.root / "pdata")
        ensure_state_folders(self.paths)
        self.stops: list = []
        self.cloud: list[str] = []  # iCloud stores not yet answered: any one holds a start
        self.pid = PID
        facts = SimpleNamespace(app_module="Demo", app_name="Demo", product_name=None, bundle_id="org.example.Demo")
        for obj, name, value in (
            (setup_mod.config, "project_facts", lambda cfg, **kw: facts),
            (setup_mod.config, "scan_scope", lambda facts: ["App/**"]),
            (setup_mod.pins, "status", lambda paths: {"state": "ok"}),
            (setup_mod, "stale_reasons", lambda ctx: ["source changed"]),
            (setup_mod, "ensure_folders", lambda ctx, ledger: None),
            (setup_mod, "current_branch", lambda wt: "main"),
            (setup_mod, "generate", lambda ctx, ledger, before_copy=None: {}),
            (setup_mod, "launch", mock.Mock(side_effect=AssertionError("an app was launched"))),
            (datamode, "cloud_stores", lambda ctx: list(self.cloud)),
            (daemon.appctl, "running", lambda paths: {"pid": self.pid} if self.pid else None),
            (daemon.appctl, "stop", self.fake_stop),
            (paths_mod, "clone_id", lambda wt: CLONE),
        ):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.app
        (self.paths.state / "worktree.json").write_text(json.dumps({"path": str(self.app)}))

    def fake_stop(self, paths, quit_event=None, **kw):
        self.stops.append(self.pid)
        return {"was": self.pid, "how": "quit event"}

    def real_data_run(self, pid: int | None = PID) -> None:
        datamode.write_record(self.paths, CLONE, {"mode": "real", "pid": pid, "session": None, "dataCode": []})
        self.h.app_rec = {"pid": PID, "watch": None, "data": {"mode": "real"}, "appName": "Demo"}

    def record(self) -> dict | None:
        return datamode.read_record(self.paths, CLONE)

    def quit_threads(self) -> list:
        return [t for t in threading.enumerate() if t.name == "real-data-quit"]

    def assert_real_app_left(self, rec: dict) -> None:
        for t in self.quit_threads():
            t.join(15)
        self.assertEqual(self.stops, [], "the real-data app was quit")
        self.assertEqual((self.record() or {}).get("pid"), PID, "the real-data record was cleared")
        self.assertIs(self.h.app_rec, rec)


class FailedSetupOnRealData(Base):
    """`swift-live-edit start`, `swift-live-edit rebuild` and the page's Rebuild all end in `Helper.run_setup`."""

    def setUp(self):
        super().setUp()
        self.h.app["conn"] = object()  # so a quit that does happen doesn't wait 10 s for the bridge
        self.real_data_run()
        self.rec = self.h.app_rec

    def test_a_held_icloud_start_leaves_the_app(self):
        self.cloud = ["CloudKit"]
        row = self.h.run_setup(self.app)
        self.assertEqual((row["ok"], row["refusal"]["id"]), (False, "cloud-store"))
        self.assert_real_app_left(self.rec)

    def test_a_refused_config_leaves_the_app(self):
        (self.app / "live-edit.json").unlink()
        row = self.h.run_setup(self.app, rebuild=True)
        self.assertEqual((row["ok"], row["refusal"]["id"]), (False, "config-missing"))
        self.assert_real_app_left(self.rec)

    def test_a_copy_that_fails_after_a_branch_step_back_keeps_the_record(self):
        """The Rebuild compared the data code, found a change, and then couldn't make the copy: the run has not ended, since
        the app was never stopped."""
        with mock.patch.object(datamode, "fingerprint_changes", lambda ctx, rec: ["App/Store.swift"]), \
                mock.patch.object(datamode, "ensure_copy", mock.Mock(side_effect=OSError("disk full"))):
            row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertFalse(row["ok"])
        self.assert_real_app_left(self.rec)

    def test_the_pages_rebuild_that_fails_keeps_the_record(self):
        self.cloud = ["CloudKit"]
        (self.root / "fake").mkdir()
        edits = FakeEdits(self.root / "fake", {})
        edits.h = self.h
        routes = Routes(edits)
        routes.router.warm = lambda ctx: None
        self.h.edits = SimpleNamespace(routes=routes, holding_copy=edits.holding_copy)
        self.h.real_data = datamode.RealData(self.h)
        routes.notices.add("step-back", "Back on the copy.")
        edits.ctx = lambda: SimpleNamespace(copy=self.root / "copy")
        self.assertTrue(routes.rebuild({})["ok"])
        end = time.time() + 5
        while routes.rebuilding and time.time() < end:
            time.sleep(0.02)
        self.assertFalse(routes.last_rebuild["ok"])
        self.assert_real_app_left(self.rec)
        self.assertNotIn("step-back", [n["kind"] for n in routes.notices.visible()])

    def test_a_real_data_launch_that_fails_after_the_launch_keeps_the_app_and_its_record(self):
        new = {"pid": PID, "watch": None, "data": {"mode": "real"}, "appName": "Demo"}
        failed = {"ok": False, "error": "prime: no", "steps": [{"step": "launch", "ok": True}]}
        with mock.patch.object(daemon.setup_mod, "setup", lambda *a, **k: (failed, new)):
            self.h.run_setup(self.app, rebuild=True, real=True)
        self.assert_real_app_left(new)


class FailedRealDataStart(Base):
    def test_the_copy_app_is_watched_again(self):
        """`Run on real data` writes its record, with no pid yet, then rebuilds. When that fails before the app is stopped,
        the app still running is the one on the copy: it gets its check back."""
        self.real_data_run(pid=None)
        watch = Watch()
        self.h.app_rec = {"pid": PID, "watch": watch, "data": {"mode": "copy"}, "appName": "Demo"}
        (self.paths.run_dir / "data.json").write_text(json.dumps({"pid": PID, "mode": "copy", "folder": "f", "dataCode": []}))
        self.cloud = ["CloudKit"]
        with mock.patch.object(setup_mod, "watch_plan", lambda *a, **k: "the watch"):
            row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertEqual(row["refusal"]["id"], "cloud-store")
        self.assertTrue(watch._stop.is_set())
        self.assertEqual(self.stops, [])
        self.assertEqual(self.h.app_rec["watch"], "the watch")
        self.assertEqual(self.h.app_rec["data"]["mode"], "copy")


NEW_PID = 5000


class RealLaunch(Base):
    """A Rebuild on real data: the setup and the launch are the real ones; the build, InjectionNext and the app are
    stand-ins."""

    def setUp(self):
        super().setUp()
        self.real_data_run(pid=None)  # `Run on real data`: the record, then the Rebuild
        self.h.app_rec = {"pid": PID, "watch": Watch(), "data": {"mode": "copy"}, "appName": "Demo"}
        self.watched: list = []
        plan = {"mode": "real", "realFolder": str(self.root / "real"), "file": "default.store"}
        real_launch = self.launch_as_written
        for obj, name, value in (
            (setup_mod, "launch", real_launch),
            (setup_mod, "check_guard", lambda ctx: {}),
            (setup_mod, "component_map", lambda ctx: "components"),
            (setup_mod, "modifier_map", lambda ctx: "modifiers"),
            (setup_mod, "do_build", lambda ctx, label, clean: {"log": "log"}),
            (setup_mod.Context, "commands", property(lambda ctx: SimpleNamespace(logs=None, merge=lambda *a: {}))),
            (setup_mod.build, "product", lambda *a: SimpleNamespace(executable="Demo")),
            (setup_mod.build, "unhide", lambda derived: None),
            (setup_mod.injection, "stop", lambda *a: None),
            (setup_mod.injection, "clear_stale", lambda *a: None),
            (setup_mod.injection, "start", lambda *a: None),
            (setup_mod.injection, "launch_env", lambda *a: {}),
            (setup_mod.datacheck, "watch", lambda pid, **kw: self.watched.append(pid)),
            (setup_mod.appctl, "launch", self.fake_launch),
            (datamode, "fingerprint_changes", lambda ctx, rec: []),
            (datamode, "real_plan", lambda paths, ctx, clone: dict(plan)),
        ):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)

    def fake_stop(self, paths, quit_event=None, **kw):
        out = super().fake_stop(paths, quit_event)
        self.pid = None
        return out

    def fake_launch(self, paths, executable, env, log):
        self.pid = NEW_PID
        return {"pid": NEW_PID, "executable": "Demo", "log": str(log)}

    def failing_record(self, times: int | None):
        """`write_record` failing that many times, or for good, once the app has a pid to add: the writes before the
        launch are tested elsewhere."""
        write, left = datamode.write_record, [times]

        def fail(*a, **k):
            if left[0] == 0 or a[2].get("pid") is None:
                return write(*a, **k)
            left[0] = None if left[0] is None else left[0] - 1
            raise OSError("disk full")
        return mock.patch.object(datamode, "write_record", fail)

    def assert_new_app_known_as_real(self):
        self.assertEqual(self.stops, [PID], "only the copy app is quit, by setup's own step")
        self.assertEqual(self.watched, [], "the copy's check, which kills, was started on the real-data app")
        self.assertEqual((self.h.app_rec["pid"], self.h.app_rec["data"]["mode"]), (NEW_PID, "real"))


class LaunchNotRecorded(RealLaunch):
    """The app opens on real data and then its details can't be saved: it stays, known to be on real data."""

    def test_a_record_that_cannot_take_the_pid_is_no_reason_to_watch_it_as_a_copy(self):
        with self.failing_record(1):
            row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertFalse(row["ok"])
        self.assert_new_app_known_as_real()
        self.assertEqual(self.record()["pid"], NEW_PID, "a helper restart must find it")

    def test_launch_details_that_cannot_be_saved_leave_the_panel_on_real_data(self):
        (self.paths.run_dir / "data.json").mkdir(parents=True)  # `os.replace` onto a folder fails
        row = self.h.run_setup(self.app, rebuild=True, real=True)
        self.assertFalse(row["ok"])
        self.assert_new_app_known_as_real()
        self.assertEqual(self.record()["pid"], NEW_PID)

    def test_the_pages_rebuild_keeps_a_record_it_could_not_update(self):
        (self.root / "fake").mkdir()
        edits = FakeEdits(self.root / "fake", {})
        edits.h = self.h
        edits.ctx = lambda: SimpleNamespace(copy=self.root / "copy")
        routes = Routes(edits)
        routes.router.warm = lambda ctx: None
        self.h.edits = SimpleNamespace(routes=routes, holding_copy=edits.holding_copy)
        with self.failing_record(None):
            self.assertTrue(routes.rebuild(real=True)["ok"])
            end = time.time() + 5
            while routes.rebuilding and time.time() < end:
                time.sleep(0.02)
        self.assertFalse(routes.last_rebuild["ok"])
        self.assertIsNotNone(self.record(), "the record was cleared under a real-data app")
        self.assert_new_app_known_as_real()


class SessionEnds(Base):
    """The run ends when its Claude session does (spec "Real data, until Stop"), even if the Rebuild on the copy fails."""

    def setUp(self):
        super().setUp()
        self.real_data_run()
        datamode.write_record(self.paths, CLONE, {"mode": "real", "pid": PID, "session": {"pid": 99}, "dataCode": []})
        self.rebuilds: list = []
        self.busy = False
        routes = SimpleNamespace(rebuilding=None, turn_busy=lambda: self.busy,
                                 rebuild=lambda real=None: self.rebuilds.append(real) or {"ok": True})
        self.h.edits = SimpleNamespace(routes=routes)
        self.rd = datamode.RealData(self.h)
        p = mock.patch("helper.datacheck.process_alive", lambda pid: False)
        p.start()
        self.addCleanup(p.stop)

    def test_the_app_is_quit_before_the_rebuild_and_only_once(self):
        self.assertEqual(self.rd.session_tick(), "back")
        self.assertEqual((self.stops, self.record(), self.rebuilds), ([PID], None, [False]))
        self.assertIsNone(self.rd.session_tick())
        self.assertEqual(self.rebuilds, [False])

    def test_an_app_that_will_not_quit_keeps_its_record(self):
        with mock.patch.object(daemon.appctl, "stop", mock.Mock(side_effect=RuntimeError("didn't stop"))):
            self.assertIsNone(self.rd.session_tick())
        self.assertEqual((self.record()["pid"], self.rebuilds), (PID, []))

    def test_an_open_turn_holds_the_rebuild_not_the_quit(self):
        self.busy = True
        self.assertEqual(self.rd.session_tick(), "back")
        self.assertEqual((self.stops, self.rebuilds, self.rd.pending), ([PID], [], True))


class HelperRestart(Base):
    def test_it_quits_the_real_data_app_and_clears_the_record(self):
        self.real_data_run()
        self.h.app_rec = None  # a new helper knows nothing but the files
        self.h.app["conn"] = object()
        daemon.resume_watch(self.h)
        threads = self.quit_threads()
        for t in threads:
            t.join(15)
        self.assertEqual(self.stops, [PID])
        self.assertIsNone(self.record())
        self.assertIsNone(self.h.app_rec)


if __name__ == "__main__":
    unittest.main()
