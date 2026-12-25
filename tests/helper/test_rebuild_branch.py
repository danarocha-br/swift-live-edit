"""Slice 9 step 12, 9a finding 4: a Rebuild that launched its new build makes that build's branch the baseline, even when
a later step (the prime) failed. Before, a failed prime left "The branch changed … Editing is off until you rebuild" up on
the branch it had just built, and switching back gave the same line the other way round."""

import json
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import daemon, setup
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.routes import BRANCH_CHANGED, Routes


def git(root: Path, *a: str) -> str:
    return subprocess.run(["/usr/bin/git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout.strip()


def repo(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    git(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "a")


class Launched(unittest.TestCase):
    def test_a_failure_after_the_launch_counts_as_launched(self):
        row = {"steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": False}]}
        self.assertTrue(setup.launched(row))

    def test_a_failed_build_is_not_launched(self):
        self.assertFalse(setup.launched({"steps": [{"step": "build", "ok": False}]}))

    def test_a_second_pass_that_fails_at_its_build_is_not_launched(self):
        row = {"steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "taps off", "ok": True},
                         {"step": "build", "ok": False}]}
        self.assertFalse(setup.launched(row))


class Undo:
    def __init__(self):
        self.closed = []

    def close(self, why):
        self.closed.append(why)


class FakeEdits:
    def __init__(self, root: Path, out: dict):
        self.lock = threading.Lock()
        self.queue = None
        self.reread = 0
        state = root / "state"
        state.mkdir()
        self.h = SimpleNamespace(worktree=root, app_rec={}, turns=None, setup={"running": False}, undo=Undo(),
                                 paths=SimpleNamespace(state=state), run_setup=lambda *a, **k: self.run_setup(out),
                                 log=lambda *a, **k: None, on_new_build=None)

    def holding_copy(self, rebuild=True):
        return self.lock

    def run_setup(self, out: dict) -> dict:
        """What daemon.Helper._run_setup does at its end (tested on its own below)."""
        if self.h.on_new_build and out.get("built") and setup.launched(out):
            self.h.on_new_build(out)
        return out

    def ctx(self):
        return SimpleNamespace(copy=Path("/nowhere/copy"))

    built_ctx = ctx

    def tree_as_built(self, ctx):
        self.reread += 1


class RebuildAfterABranchSwitch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "wt"
        self.root.mkdir()
        repo(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def routes(self, out: dict) -> Routes:
        e = FakeEdits(Path(self.tmp.name), out)
        r = Routes(e)
        e.h.on_new_build = r.after_new_build
        r.router.warm = lambda ctx: None
        r.branch._attach(self.root)  # on main
        git(self.root, "checkout", "-q", "-b", "scratch")
        r.branch._attach(self.root)
        r.branch.branch = "main"
        r.branch.go_readonly("main → scratch", ["checkout: moving from main to scratch"])
        return r

    def run_rebuild(self, r: Routes) -> dict:
        self.assertTrue(r.rebuild({})["ok"])
        end = time.time() + 5
        while r.rebuilding and time.time() < end:
            time.sleep(0.02)
        return r.last_rebuild

    def failed_prime(self, built: str) -> dict:
        return {"ok": False, "error": "prime: InjectionNext's log path isn't the command log after priming: None",
                "built": {"branch": built},
                "steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": False}]}

    def test_a_failed_prime_still_turns_editing_back_on(self):
        r = self.routes(self.failed_prime("scratch"))
        row = self.run_rebuild(r)
        self.assertFalse(row["ok"])
        self.assertTrue(row.get("baselineReset"))
        self.assertIsNone(r.branch.readonly)
        self.assertEqual(r.branch.branch, "scratch")
        kinds = [n["kind"] for n in r.notices.visible()]
        self.assertNotIn("branch", kinds)
        self.assertIn("rebuild-failed", kinds)  # the prime's failure is still shown

    def test_switching_back_afterwards_names_the_built_branch(self):
        r = self.routes(self.failed_prime("scratch"))
        self.run_rebuild(r)
        git(self.root, "checkout", "-q", "main")
        lines = r.branch._reflog()[r.branch.seen:]
        self.assertTrue(lines)  # what the loop would see: scratch → main, not main → scratch
        r.branch.go_readonly(f"{r.branch.branch} → main", [])
        self.assertEqual(r.branch.refusal(), BRANCH_CHANGED.format(what="scratch → main"))

    def test_a_branch_moved_during_the_build_keeps_editing_off(self):
        r = self.routes(self.failed_prime("main"))  # built from main, scratch checked out by the time it launched
        self.run_rebuild(r)
        self.assertEqual(r.branch.refusal(), BRANCH_CHANGED.format(what="main → scratch"))

    def test_a_failure_before_the_launch_leaves_it_off(self):
        out = {"ok": False, "error": "build: failed", "built": {"branch": "scratch"},
               "steps": [{"step": "build", "ok": False}]}
        r = self.routes(out)
        row = self.run_rebuild(r)
        self.assertNotIn("baselineReset", row)
        self.assertIsNotNone(r.branch.readonly)


    def test_a_rebuild_keeps_the_held_key_for_the_files_waiting_for_it(self):
        """Step 7 renamed `routes.held` to `needs_rebuild`. Written out, the word stays (rule 64): `rebuilding["held"]`, the
        Rebuild's row in `edits.jsonl` and the status answer's `held`, which `tools/queue-check` reads."""
        out = {"ok": True, "built": {"branch": "scratch"},
               "steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": True}]}
        r = self.routes(out)
        r.needs_rebuild["Sources/View.swift"] = "a stored property was added"
        seen = {}
        inner = r.e.h.run_setup

        def run_setup(*a, **k):
            seen["rebuilding"] = dict(r.rebuilding)
            seen["status"] = r.status()["held"]
            return inner(*a, **k)

        r.e.h.run_setup = run_setup
        row = self.run_rebuild(r)
        self.assertEqual(seen["rebuilding"]["held"], ["Sources/View.swift"])
        self.assertEqual(seen["status"], {"Sources/View.swift": "a stored property was added"})
        self.assertEqual(row["held"], ["Sources/View.swift"])
        written = json.loads((Path(self.tmp.name) / "state" / "edits.jsonl").read_text().splitlines()[-1])
        self.assertEqual(written["held"], ["Sources/View.swift"])
        self.assertEqual(r.status()["held"], {})  # the new build took them

    def test_a_rebuild_that_passes_turns_editing_back_on(self):
        out = {"ok": True, "built": {"branch": "scratch"},
               "steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": True}]}
        r = self.routes(out)
        self.assertTrue(self.run_rebuild(r)["ok"])
        self.assertIsNone(r.branch.readonly)


class RunSetupResetsTheBaseline(unittest.TestCase):
    """`swift-live-edit rebuild` (the /swift-live-edit:rebuild skill) and a stale `start` reach run_setup without the page's Rebuild
    route: before step 12 a passing CLI Rebuild after a branch switch left editing off."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = Paths(home=root / "home", plugin_data=root / "pdata")
        ensure_state_folders(self.paths)
        self.wt = root / "App"
        self.wt.mkdir()
        (self.wt / "live-edit.json").write_text("{}")
        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.wt.resolve()
        self.seen: list[dict] = []
        self.h.on_new_build = self.seen.append

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, row: dict, stale: list[str] | None = None, rebuild: bool = True) -> dict:
        with mock.patch.object(daemon.appctl, "running", lambda paths: None), \
                mock.patch.object(daemon.setup_mod, "read_config", lambda paths, wt: None), \
                mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: stale or []), \
                mock.patch.object(daemon.setup_mod, "swift_changed", lambda ctx: False), \
                mock.patch.object(daemon.setup_mod, "setup", lambda *a, **k: (row, None)), \
                mock.patch.object(daemon.setup_mod, "relaunch", lambda *a, **k: ({"ok": True, "kind": "relaunch",
                                                                                  "steps": [{"step": "launch", "ok": True}]}, None)):
            return self.h.run_setup(self.wt.resolve(), rebuild=rebuild)

    def launched(self, ok: bool) -> dict:
        return {"ok": ok, "built": {"branch": "scratch"},
                "steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": ok}]}

    def test_a_cli_rebuild_that_passes(self):
        self.run_with(self.launched(True))
        self.assertEqual([r["built"]["branch"] for r in self.seen], ["scratch"])

    def test_a_cli_rebuild_whose_prime_fails(self):
        self.run_with(self.launched(False))
        self.assertEqual(len(self.seen), 1)

    def test_a_stale_start(self):
        self.run_with(self.launched(True), stale=["branch"], rebuild=False)
        self.assertEqual(len(self.seen), 1)

    def test_a_failed_build_does_not(self):
        self.run_with({"ok": False, "built": {"branch": "scratch"}, "steps": [{"step": "build", "ok": False}]})
        self.assertEqual(self.seen, [])

    def test_a_relaunch_of_the_old_build_does_not(self):
        self.run_with({}, stale=[], rebuild=False)  # not stale: the build already there is launched again
        self.assertEqual(self.seen, [])


if __name__ == "__main__":
    unittest.main()


class CliSetupHoldsTheCopy(unittest.TestCase):
    """Code review of 9b: the resets after a new build (the apply queue's files, the tree, the edits waiting for a Rebuild) ran without the
    lock the page's Rebuild holds when `swift-live-edit rebuild` or a stale `start` asked for the setup."""

    setUp = RunSetupResetsTheBaseline.setUp
    tearDown = RunSetupResetsTheBaseline.tearDown
    run_with = RunSetupResetsTheBaseline.run_with
    launched = RunSetupResetsTheBaseline.launched

    def test_the_cli_path_holds_the_edits_lock(self):
        lock = threading.Lock()
        self.h.edits = SimpleNamespace(lock=lock, holding_copy=lambda rebuild=True: lock)
        held = []
        self.h.on_new_build = lambda row: held.append(lock.locked())
        with mock.patch.object(daemon.appctl, "running", lambda paths: None), \
                mock.patch.object(daemon.setup_mod, "read_config", lambda paths, wt: None), \
                mock.patch.object(daemon.setup_mod, "stale_reasons", lambda ctx: []), \
                mock.patch.object(daemon.setup_mod, "setup", lambda *a, **k: (self.launched(True), None)):
            self.h.run_setup_holding_copy(self.wt.resolve(), rebuild=True)
        self.assertEqual(held, [True])
        self.assertFalse(lock.locked())

    def test_without_edits_it_runs_as_before(self):
        self.run_with(self.launched(True))
        out = None
        with mock.patch.object(self.h, "run_setup", lambda wt, rebuild=False, force=False: {"ok": True, "rebuild": rebuild}):
            out = self.h.run_setup_holding_copy(self.wt.resolve(), rebuild=True)
        self.assertEqual(out, {"ok": True, "rebuild": True})

    def test_a_failing_warm_up_does_not_fail_the_setup(self):
        self.h.app_rec = {}
        self.h.on_launched = lambda rec: (_ for _ in ()).throw(RuntimeError("warm-up broke"))
        row = self.run_with(self.launched(True))
        self.assertTrue(row["ok"])
