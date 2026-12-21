"""`"data": "none"` is checked against the app's code before anything is built, stopped or launched (spec 3b.2).

The check itself is in `test_config.py`; these go through `setup` and `relaunch`, the two ways an app is started.
"""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import daemon, setup as setup_mod
from helper.paths import Paths
from helper.reasons import Refusal

CONFIG = {
    "schema": 1,
    "entryPoints": [{"template": "reload-start", "file": "App/Panel.swift", "anchor": "let host = NSHostingView("}],
    "data": "none",
}
SENTENCE = "`data` says none, but `App/Store.swift` imports SwiftData. Say where the data is."


class AppClone(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / "app-clone"
        (self.app / "App").mkdir(parents=True)
        (self.app / "live-edit.json").write_text(json.dumps(CONFIG))
        (self.app / "App/Panel.swift").write_text("import SwiftUI\n")
        self.paths = Paths(home=self.root / "home", plugin_data=self.root / "pdata")
        facts = SimpleNamespace(app_module="Demo", app_name="Demo")
        for name, value in (("project_facts", lambda cfg, **kw: facts), ("scan_scope", lambda facts: ["App/**"])):
            p = mock.patch.object(setup_mod.config, name, value)
            p.start()
            self.addCleanup(p.stop)


class DataNoneTests(AppClone):
    def run_both(self):
        """The rows of a setup and of a relaunch, with every later step replaced by one that says it was reached."""
        reached = []

        def later(name):
            def step(*a, **k):
                reached.append(name)
                raise RuntimeError(f"reached {name}")
            return step
        with mock.patch.object(setup_mod, "ensure_folders", later("folders")), \
                mock.patch.object(setup_mod, "copy_data", later("copy data")), \
                mock.patch.object(setup_mod.appctl, "stop", later("stop app")), \
                mock.patch.object(setup_mod, "launch", later("launch")):
            first, _ = setup_mod._setup(self.paths, self.app, with_injection=False, say=lambda s: None)
            again, _ = setup_mod.relaunch(self.paths, self.app, say=lambda s: None)
        return first, again, reached

    def test_data_code_refuses_both_starts_before_any_other_step(self):
        (self.app / "App/Store.swift").write_text("import SwiftUI\nimport SwiftData\n")
        first, again, reached = self.run_both()
        for row in (first, again):
            self.assertFalse(row["ok"])
            self.assertEqual(row["refusal"]["id"], "data-none-contradicted")
            self.assertEqual(row["error"], f"read config: {SENTENCE}")
            self.assertEqual([s["step"] for s in row["steps"]], ["read config"])
        self.assertEqual(reached, [])

    def test_an_app_without_data_code_goes_on(self):
        _, _, reached = self.run_both()
        self.assertEqual(reached, ["folders", "copy data"])


class Watch:
    def __init__(self):
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()


class RefusedRebuildTests(AppClone):
    """The helper's own way in, with an app running on its copy when the config is changed."""

    def setUp(self):
        super().setUp()
        self.paths.state.mkdir(parents=True, exist_ok=True)
        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.app
        self.watch = Watch()
        self.h.app_rec = {"pid": 7, "watch": self.watch, "data": {"mode": "copy"}}
        self.rec = self.h.app_rec

    def rebuild(self) -> dict:
        with mock.patch.object(daemon.appctl, "running", lambda paths: {"pid": 7}), \
                mock.patch.object(daemon.setup_mod, "setup", side_effect=AssertionError("a setup was started")):
            return self.h.run_setup(self.app, rebuild=True)

    def assert_left_alone(self, row: dict, refusal: str, sentence: str) -> None:
        self.assertFalse(row["ok"])
        self.assertEqual(row["refusal"]["id"], refusal)
        self.assertEqual(row["error"], sentence)
        self.assertIs(self.h.app_rec, self.rec)
        self.assertFalse(self.watch._stop.is_set())
        self.assertFalse(self.h.setup["running"])

    def test_a_contradicted_none_leaves_the_running_app_and_its_watch(self):
        (self.app / "App/Store.swift").write_text("import SwiftData\n")
        self.assert_left_alone(self.rebuild(), "data-none-contradicted", SENTENCE)

    def test_a_missing_config_leaves_them_too(self):
        (self.app / "live-edit.json").unlink()
        self.assert_left_alone(self.rebuild(), "config-missing", "No config file for this app. Ask Claude to write one.")

    def test_an_app_that_cannot_be_watched_again_does_not_take_the_helper_down(self):
        """A helper restart: the app was launched on a copy, and the config it would be watched by now says none."""
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.state / "worktree.json").write_text(json.dumps({"path": str(self.app)}))
        (self.paths.run_dir / "data.json").write_text(json.dumps(
            {"pid": 7, "mode": "copy", "folder": str(self.root / "copy"), "file": "a.sqlite", "base": "applicationSupport"}))
        self.h.app_rec = None
        self.h.on_setup_begin = None
        with mock.patch.object(daemon.appctl, "running", lambda paths: {"pid": 7}):
            daemon.resume_watch(self.h)
        self.assertIsNone(self.h.app_rec["watch"])

    def test_a_restart_that_cannot_read_the_project_still_starts_and_keeps_the_app(self):
        """PR review: Xcode's answer is kept per clone, and a restart that has none must not stop the helper. It asks Xcode
        nothing (`offline`), and a refusal leaves the app running, unwatched, and reachable by the panel."""
        (self.paths.state / "worktree.json").write_text(json.dumps({"path": str(self.app)}))
        self.h.app_rec = None
        self.h.on_setup_begin = None
        seen = {}

        def refused(paths, worktree, **kw):
            seen.update(kw)
            raise Refusal("project-settings-unreadable", "Xcode couldn't read the build settings.")

        with mock.patch.object(daemon.appctl, "running", lambda paths: {"pid": 7}), \
                mock.patch.object(daemon.setup_mod, "context", refused):
            daemon.resume_watch(self.h)
        self.assertEqual(seen, {"offline": True})
        self.assertEqual(self.h.app_rec["pid"], 7)
        self.assertIsNone(self.h.app_rec["watch"])
        self.assertTrue(self.h.app_rec["resumed"])

    def test_a_restart_on_a_home_app_with_no_folder_watches_its_file_not_all_of_application_support(self):
        """`data.redirect` with no folder used to give the watch no folder to look at,
        and step 5b refused the config. Now the restart watches the real file and its side files by name, in the
        container and in the plain Application Support, and no folder as a whole."""
        (self.paths.state / "worktree.json").write_text(json.dumps({"path": str(self.app)}))
        self.paths.run_dir.mkdir(parents=True, exist_ok=True)
        (self.paths.run_dir / "data.json").write_text(json.dumps(
            {"pid": 7, "mode": "copy", "folder": str(self.root / "home/Library/Application Support"),
             "file": "default.store", "base": "container", "redirect": "home", "home": str(self.root / "home")}))
        self.h.app_rec = None
        self.h.on_setup_begin = None
        (self.app / "live-edit.json").write_text(json.dumps(
            {"schema": 1, "data": {"redirect": "home", "base": "container", "file": "default.store"}}))
        facts = SimpleNamespace(app_module="Demo", app_name="Demo", bundle_id="org.example.Demo")
        seen = {}

        def context(paths, worktree, **kw):  # the real config read; Xcode's answer stood in, as `context` gives it
            cfg = setup_mod.config.read(worktree)
            cfg.data.bundle_id = facts.bundle_id
            return setup_mod.Context(paths, worktree, cfg, facts)

        def watch(pid, **kw):
            seen.update(kw, pid=pid)
            return "the watch"

        with mock.patch.object(daemon.appctl, "running", lambda paths: {"pid": 7}), \
                mock.patch.object(daemon.setup_mod, "context", context), \
                mock.patch.object(setup_mod.datacheck, "watch", watch):
            daemon.resume_watch(self.h)
        self.assertEqual(self.h.app_rec["pid"], 7)
        self.assertEqual(self.h.app_rec["watch"], "the watch")
        self.assertIsNone(seen["folder_name"])
        self.assertEqual(seen["data_file"], "default.store")
        self.assertIn("Containers/org.example.Demo", str(seen["real_base"]))
        self.assertEqual(len(seen["also_bases"]), 1)


if __name__ == "__main__":
    unittest.main()
