"""Slice 9 step 3 (#35 Q5, rule 54): `start` from project B while the helper runs a copy for project A is refused by name
on both paths (stale, where setup would close A; not stale, where the helper answered "already running"). Nothing is
closed: no quit event, no TERM. `start` from A again keeps today's answer."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import daemon
from helper.ledger import ensure_state_folders
from helper.paths import Paths

RUNNING = {"pid": 4242, "executable": "/x/A.app/Contents/MacOS/A"}


class OtherProjectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = Paths(home=root / "home", plugin_data=root / "pdata")
        ensure_state_folders(self.paths)
        self.a = root / "projects" / "ProjectA"
        self.b = root / "projects" / "ProjectB"
        for wt in (self.a, self.b):
            wt.mkdir(parents=True)
            (wt / "live-edit.json").write_text("{}")
        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.a.resolve()
        self.h.quit_app = mock.Mock(side_effect=AssertionError("a quit event was sent"))
        self.h.on_run = mock.Mock()
        self.calls: list[str] = []
        self.patches = [
            mock.patch.object(daemon.appctl, "running", lambda paths: RUNNING),
            mock.patch.object(daemon.appctl, "stop", self.never("appctl.stop")),
            mock.patch.object(daemon.setup_mod, "read_config", lambda paths, wt: self.calls.append(f"context {wt.name}")),
            mock.patch.object(daemon.setup_mod, "setup", self.never("setup.setup")),
            mock.patch.object(daemon.setup_mod, "relaunch", self.never("setup.relaunch")),
            mock.patch("os.kill", self.never("os.kill")),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        daemon.H = self.h

    def tearDown(self):
        self.tmp.cleanup()

    def never(self, name):
        def f(*a, **k):
            self.calls.append(name)
            raise AssertionError(f"{name} was called")
        return f

    def ctl(self, msg: dict) -> dict:
        handler = daemon.CtlHandler.__new__(daemon.CtlHandler)
        handler.rfile = io.BytesIO((json.dumps(msg) + "\n").encode())
        handler.wfile = io.BytesIO()
        handler.request = None
        handler.handle()
        return json.loads(handler.wfile.getvalue().decode().splitlines()[-1])

    def assert_refused(self, reply):
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["id"], "other-project")
        self.assertEqual(reply["sentence"], "Swift Live Edit is already running on `ProjectA`. Run `/swift-live-edit:stop` there first.")
        self.assertEqual(self.calls, [])  # nothing set up, closed or signalled
        self.h.quit_app.assert_not_called()
        self.assertEqual(self.h.worktree, self.a.resolve())
        self.assertFalse(self.h.setup["running"])

    def test_not_stale_path_is_refused(self):
        with mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: []):
            self.assert_refused(self.ctl({"type": "run", "worktree": str(self.b)}))
        self.h.on_run.assert_not_called()  # the running project's run id (and its images) stay

    def test_stale_path_is_refused(self):
        with mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: ["the copy is older than the source"]):
            self.assert_refused(self.ctl({"type": "run", "worktree": str(self.b)}))

    def test_a_rebuild_from_the_other_project_is_refused(self):
        self.assert_refused(self.ctl({"type": "rebuild", "worktree": str(self.b)}))

    def test_run_setup_itself_refuses(self):
        self.assert_refused(self.h.run_setup(self.b.resolve()))

    def test_the_same_project_keeps_todays_answer(self):
        with mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: []):
            reply = self.ctl({"type": "run", "worktree": str(self.a)})
        self.assertEqual((reply["ok"], reply["kind"]), (True, "already running"))

    def test_nothing_running_switches_as_before(self):
        self.h.app["conn"] = None
        with mock.patch.object(daemon.appctl, "running", lambda paths: None), \
                mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: []), \
                mock.patch.object(daemon.setup_mod, "swift_changed", lambda ctx: False), \
                mock.patch.object(daemon.setup_mod, "relaunch", lambda *a, **k: ({"ok": True, "kind": "relaunch"}, None)):
            reply = self.ctl({"type": "run", "worktree": str(self.b)})
        self.assertEqual((reply["ok"], reply["kind"]), (True, "relaunch"))
        self.assertEqual(self.h.worktree, self.b.resolve())


if __name__ == "__main__":
    unittest.main()
