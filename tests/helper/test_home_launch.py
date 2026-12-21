"""Plan 10 step 7 (7b): the launch on the private home folder, the check after launch with no data folder, the window
step, and the app's models for the store check.

Stand-ins for the app and the generator, scratch homes only (rule 18). The sample app itself runs in `test_home_proofs`.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from tests.helper.test_guard_before_launch import GEN
from helper import appctl, build, config as C, datacheck, ownmodels, setup
from helper.config import Config, DataSection
from helper.paths import Paths
from helper.reasons import Refusal

HOME = DataSection(none=False, file="default.store", redirect="home")
OWN_REDIRECT = DataSection(none=False, folder="Tidepool", file="Tidepool.sqlite")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.paths = Paths(home=self.base / "home", plugin_data=self.base / "home" / "pdata")
        self.paths.run_dir.mkdir(parents=True)

    def ctx(self, data: DataSection, entry_points=None, window=None):
        cfg = Config(root=self.base / "wt", schema=1, entry_points=entry_points or [], data=data, window=window)
        return SimpleNamespace(config=cfg, paths=self.paths, worktree=cfg.root, copy=self.base / "copy", app_id="Ordinary",
                               gen_state=self.base / "gen", wt=self.base / "state", derived_data=self.base / "dd",
                               manifest=self.base / "gen" / "manifest.json",
                               facts=SimpleNamespace(product_name=None, app_name="Ordinary", app_folders=["Ordinary"],
                                                     packages=[]))


class LaunchEnv(Base):
    """`CFFIXED_USER_HOME`, `HOME` and `LIVE_EDIT_HOME`, all the private home: only for these apps, only by the plugin."""

    def launch(self, ctx, plan):
        seen = {}

        def fake_launch(paths, executable, env, log, args=None):
            seen["env"] = dict(env)
            return {"pid": 4242, "log": str(log)}
        with mock.patch.object(setup.appctl, "running", lambda paths: False), \
                mock.patch.object(setup, "check_guard", lambda c: {"guard": "Ordinary/OrdinaryApp.swift:5"}), \
                mock.patch.object(setup, "component_map", lambda c: self.base / "components.json"), \
                mock.patch.object(setup, "modifier_map", lambda c: self.base / "modifiers.json"), \
                mock.patch.object(setup, "watch_plan", lambda *a, **k: None), \
                mock.patch.object(setup.build, "product", lambda dd, name: SimpleNamespace(executable=Path("/x/Ordinary"))), \
                mock.patch.object(setup.appctl, "launch", fake_launch):
            rec = setup.launch(ctx, None, plan)
        return rec, seen.get("env")

    def test_an_app_on_the_private_home_gets_all_three(self):
        home = str(self.base / "home" / "pdata" / "copies" / "Ordinary" / "k")
        rec, env = self.launch(self.ctx(HOME), {"mode": "copy", "folder": home + "/Library/Application Support",
                                                "file": "default.store", "home": home, "redirect": "home"})
        self.assertEqual({k: env.get(k) for k in setup.HOME_VARIABLES}, dict.fromkeys(setup.HOME_VARIABLES, home))
        self.assertEqual(setup.HOME_VARIABLES, ("CFFIXED_USER_HOME", "HOME", "LIVE_EDIT_HOME"))
        self.assertNotIn("LIVE_EDIT_DATA_DIR", env, "the app has no redirect line to read it")
        self.assertEqual(rec["home"], home)
        kept = json.loads((self.paths.run_dir / "data.json").read_text())
        self.assertEqual((kept["home"], kept["redirect"]), (home, "home"))

    def test_the_empty_home_of_a_thrown_away_copy_launches(self):
        home = str(self.base / "home" / "pdata" / "copies" / "Ordinary" / "k-none")
        _, env = self.launch(self.ctx(HOME), {"mode": "not-own", "folder": home + "/Library/Application Support",
                                              "file": "default.store", "home": home, "notOwn": {"why": "foreign-models"}})
        self.assertEqual(env["CFFIXED_USER_HOME"], home)
        self.assertEqual(json.loads((self.paths.run_dir / "data.json").read_text())["notOwn"], {"why": "foreign-models"})

    def test_a_plan_with_no_home_launches_nothing(self):
        with self.assertRaises(RuntimeError):
            self.launch(self.ctx(HOME), {"mode": "copy", "folder": "/f", "file": "default.store"})
        self.assertFalse((self.paths.run_dir / "data.json").exists())

    def test_an_app_with_its_own_redirect_keeps_its_data_folder_and_no_home(self):
        _, env = self.launch(self.ctx(OWN_REDIRECT), {"mode": "copy", "folder": "/copies/Tidepool/k",
                                                      "file": "Tidepool.sqlite", "home": "/should/not/be/used"})
        self.assertEqual(env["LIVE_EDIT_DATA_DIR"], "/copies/Tidepool/k")
        self.assertFalse(set(setup.HOME_VARIABLES) & set(env), env)

    def test_the_helpers_own_home_variables_never_reach_another_app(self):
        """`appctl` passes `HOME` from the helper and nothing else of these: a stray `CFFIXED_USER_HOME` or `LIVE_EDIT_HOME` in
        the helper's environment stays there."""
        seen = {}

        class P:
            pid = 1

            def __init__(self, argv, **kw):
                seen.update(kw["env"])
        stray = {"CFFIXED_USER_HOME": "/tmp/stray", "LIVE_EDIT_HOME": "/tmp/stray", "HOME": "/Users/someone"}
        with mock.patch.dict(os.environ, stray), mock.patch.object(appctl.subprocess, "Popen", P), \
                mock.patch("builtins.open", mock.mock_open()):
            appctl.launch(self.paths, Path("/x/App"), {"LIVE_EDIT_DATA_DIR": "/d"}, self.base / "app.log")
        self.assertEqual(seen["HOME"], "/Users/someone")
        self.assertNotIn("CFFIXED_USER_HOME", seen)
        self.assertNotIn("LIVE_EDIT_HOME", seen)


class NoFolderWatch(Base):
    """The check after launch for a store with no folder (SwiftData's `default.store`): the real file and its side files by
    name. Application Support itself is everyone's, so nothing else in it counts."""

    def watch(self, folder_name=None, file="default.store", base=None, also=()):
        with mock.patch.object(datacheck.Watch, "start", lambda w: w):
            return datacheck.watch(4242, home=self.paths.home, folder_name=folder_name,
                                   private_folder=self.base / "private" / "Library" / "Application Support",
                                   data_file=file, log=self.base / "lsof.jsonl", app_name="Ordinary",
                                   real_base=base, also_bases=also)

    def look(self, w, names):
        with mock.patch.object(datacheck, "open_names", lambda pid: names), \
                mock.patch.object(datacheck, "alive", lambda pid: True), \
                mock.patch.object(datacheck.os, "kill") as kill:
            alive = w.look()
        return alive, kill.called

    def support(self) -> str:
        return os.path.realpath(self.paths.home / "Library" / "Application Support")

    def test_the_real_file_and_each_side_file_kill(self):
        for name in ("default.store", "default.store-wal", "default.store-shm", "default.store-journal"):
            w = self.watch()
            self.assertEqual(self.look(w, [f"{self.support()}/{name}"]), (False, True), name)
            self.assertEqual(w.killed["id"], "real-file-open")

    def test_other_apps_files_in_application_support_dont(self):
        w = self.watch()
        others = [f"{self.support()}/OtherApp/data.sqlite", f"{self.support()}/default.store.bak",
                  f"{self.support()}/Other.store", self.support()]
        self.assertEqual(self.look(w, others), (True, False))
        self.assertIsNone(w.real_prefix)

    def test_the_private_file_is_the_pass(self):
        w = self.watch()
        private = os.path.realpath(self.base / "private" / "Library" / "Application Support") + "/default.store"
        self.assertEqual(self.look(w, [private]), (True, False))
        self.assertIsNotNone(w.confirmed_at)

    def test_a_container_app_is_watched_in_both_places(self):
        container = self.paths.home / "Library" / "Containers" / "dev.x" / "Data" / "Library" / "Application Support"
        container.mkdir(parents=True)
        w = self.watch(base=container, also=(self.paths.home / "Library" / "Application Support",))
        self.assertEqual(self.look(w, [os.path.realpath(container) + "/default.store-wal"]), (False, True))
        w = self.watch(base=container, also=(self.paths.home / "Library" / "Application Support",))
        self.assertEqual(self.look(w, [f"{self.support()}/default.store"]), (False, True))

    def test_with_a_folder_the_whole_folder_still_counts(self):
        w = self.watch(folder_name="Ordinary")
        self.assertEqual(self.look(w, [f"{self.support()}/Ordinary/cache.db"]), (False, True))

    def test_watch_plan_watches_a_thrown_away_copys_empty_home(self):
        ctx = self.ctx(HOME)
        plan = {"mode": "not-own", "folder": str(self.base / "private" / "Library" / "Application Support"),
                "file": "default.store"}
        with mock.patch.object(datacheck.Watch, "start", lambda w: w):
            w = setup.watch_plan(ctx, 4242, plan, self.base / "lsof.jsonl")
        self.assertIsNotNone(w)
        self.assertIn(f"{self.support()}/default.store".lower(), w.real_names)


class WindowStep(Base):
    """Results §6 finding 2: the start says so when the window never opens."""

    def run_step(self, answers, entry_points=None, alive=True, limit=0.2):
        asked = []

        def ask():
            asked.append(1)
            return answers[min(len(asked), len(answers)) - 1]
        with mock.patch.object(setup.datacheck, "process_alive", lambda pid: alive):
            out = setup.wait_window(self.ctx(HOME, entry_points=entry_points, window="LibraryView"), ask, 4242,
                                    limit=limit, every=0.01)
        return out, asked

    def test_a_visible_window_passes(self):
        out, asked = self.run_step([{"ok": False}, {"window": 7, "windowVisible": False}, {"window": 7, "windowVisible": True}])
        self.assertIn("windowAfterS", out)
        self.assertEqual(len(asked), 3)

    def test_no_window_ends_in_a_sentence(self):
        """Code review: the runtime's `state` has no `window` key until there is a window; `ok` is the answer."""
        with self.assertRaises(Refusal) as cm:
            self.run_step([{"ok": True, "windowVisible": False, "generation": 1}])
        self.assertEqual(cm.exception.id, "window-not-open")
        self.assertEqual(cm.exception.sentence, "Ordinary started, but its window (`LibraryView`) didn't open within 0 "
                                                "seconds. Open it from the Dock or its menu bar item and run /swift-live-edit:run "
                                                "again.")

    def test_an_app_that_never_answers_isnt_blamed_on_its_window(self):
        out, asked = self.run_step([{"ok": False, "error": "app not connected"}])
        self.assertEqual(out["skipped"], "the app's runtime never answered")
        self.assertGreater(len(asked), 1)

    def test_an_app_that_quit_isnt_waited_for(self):
        with self.assertRaises(RuntimeError):
            self.run_step([{}], alive=False, limit=5)

    def test_apps_with_entry_points_arent_asked(self):
        out, asked = self.run_step([{}], entry_points=[{"template": "attach-window"}])
        self.assertEqual((out, asked), ({"skipped": "entry points"}, []))

    def test_a_setup_outside_the_helper_skips_it(self):
        self.assertEqual(setup.wait_window(self.ctx(HOME), None, 4242), {"skipped": "no app connection"})

    def test_the_step_comes_before_the_proof(self):
        import inspect
        for fn in (setup._setup, setup.relaunch):
            src = inspect.getsource(fn)
            self.assertLess(src.index("check_after_launch(run, app)"), src.index('"window", wait_window'), fn.__name__)
            self.assertLess(src.index('"window", wait_window'), src.index('"proof"'), fn.__name__)


class OwnModels(Base):
    """The app's models for the store check, through `survey`; failing closed."""

    def test_a_survey_that_fails_refuses_the_start(self):
        ctx = self.ctx(HOME)
        for raised in (subprocess.TimeoutExpired("gen", 120), build.BuildFailed("no generator")):
            def boom(c, gen=None, e=raised):
                raise e
            with mock.patch.object(setup, "survey", boom):
                with self.assertRaises(Refusal) as cm:
                    setup.own_models(ctx)
            self.assertEqual(cm.exception.id, "models-unreadable")
        with mock.patch.object(setup, "survey", lambda c, gen=None: (1, {})):
            with self.assertRaises(Refusal) as cm:
                setup.own_models(ctx)
        self.assertIn("the code reader stopped with an error", cm.exception.sentence)

    def test_copy_data_gives_the_copy_the_apps_models(self):
        ctx = self.ctx(HOME)
        seen = {}

        def ensure(paths, data, app_id, app_name, ledger, say=None, confirmed_large=False, own=None):
            seen["own"] = own
            return {"mode": "no-file"}
        with mock.patch.object(setup.datamode, "check_cloud", lambda *a: None), \
                mock.patch("helper.paths.clone_id", lambda wt: "c"), \
                mock.patch.object(setup.datamode, "ensure_copy", ensure), \
                mock.patch.object(setup, "own_models", lambda c: "the models"):
            setup.copy_data(ctx, None)
            self.assertEqual(seen["own"](), "the models")  # asked only when a copy is made, so it's a function

    def test_a_rebuild_that_steps_back_from_real_data_checks_the_copy_too(self):
        """The step-back path made its copy with no check."""
        ctx = self.ctx(HOME)
        seen = {}

        def ensure(paths, data, app_id, app_name, ledger, say=None, confirmed_large=False, own=None):
            seen["own"] = own
            return {"mode": "not-own"}
        with mock.patch.object(setup.datamode, "check_cloud", lambda *a: None), \
                mock.patch("helper.paths.clone_id", lambda wt: "c"), \
                mock.patch.object(setup.datamode, "read_record", lambda *a: {}), \
                mock.patch.object(setup.datamode, "fingerprint_changes", lambda *a: ["Ordinary/Store.swift"]), \
                mock.patch.object(setup.datamode, "clear_record", lambda *a: None), \
                mock.patch.object(setup.datamode, "ensure_copy", ensure), \
                mock.patch.object(setup, "own_models", lambda c: "the models"):
            plan = setup.copy_data(ctx, None, real=True)
            self.assertEqual(seen["own"](), "the models")
        self.assertEqual(plan["steppedBack"]["kind"], "branch")
        self.assertNotIn("dataCode", plan, "no data code for a copy that wasn't used")

    def test_a_core_data_model_that_cant_be_read_refuses_the_start(self):
        """Not taken as "no model"."""
        ctx = self.ctx(HOME)
        bad = Path(ctx.worktree) / ctx.facts.app_folders[0] / "Bad.xcdatamodel"
        bad.mkdir(parents=True)
        (bad / "contents").write_text("<model><entity name=")
        with mock.patch.object(setup, "survey", lambda c, gen=None: (0, {"models": [], "structs": []})):
            with self.assertRaises(Refusal) as cm:
                setup.own_models(ctx)
        self.assertEqual(cm.exception.id, "models-unreadable")
        self.assertIn("the Core Data model `Bad.xcdatamodel` couldn't be read", cm.exception.sentence)

    @unittest.skipUnless(GEN.is_file(), "the generator isn't built (test_guard_before_launch builds it)")
    def test_the_sample_apps_models_through_the_real_generator(self):
        real = sample_app.make(None, self.base / "wt")
        subprocess.run(["git", "init", "-q", "-b", "main", str(real)], check=True)
        subprocess.run(["git", "-C", str(real), "add", "-A"], check=True)
        (self.base / "gen").mkdir()
        ctx = self.ctx(HOME)
        ctx.worktree = real
        facts = C.ProjectFacts("Ordinary.xcodeproj", "Ordinary", ["Ordinary"], [])
        (self.base / "gen" / "options.json").write_text(json.dumps(C.gen_options(ctx.config, facts, build.RUNTIME_SRC)))
        app = setup.own_models(ctx, gen=GEN)
        self.assertEqual(set(app.columns), {"Note"})
        self.assertIsInstance(app, ownmodels.AppModels)


if __name__ == "__main__":
    unittest.main()
