"""Review finding 1: `swift-live-edit rebuild` takes `Edits.lock`, which a reload holds while it waits for InjectionNext.
A reload InjectionNext never answers held it for FAILSAFE_S (ten minutes), so the Rebuild waited as long. A Rebuild (from
the command line or the page) now ends a pending reload's wait, then runs with the lock held. Stand-ins only: no app,
InjectionNext or build; the app's log is a file nothing writes to unless a test does."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import daemon, edits
from helper.ledger import ensure_state_folders
from helper.paths import Paths

QUICK_S = 2.0  # the Rebuild's lock comes in well under the nudge's own 3 s and far under FAILSAFE_S


class RebuildEndsAPendingReload(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = Paths(home=root / "home", plugin_data=root / "pdata")
        ensure_state_folders(self.paths)
        self.wt = root / "App"
        self.wt.mkdir()
        self.h = daemon.Helper(self.paths)
        self.h.worktree = self.wt.resolve()
        self.e = edits.Edits(self.h)
        self.h.edits = self.e
        self.copy = root / "copy"
        self.copy.mkdir()
        self.ctx = SimpleNamespace(copy=self.copy)
        self.app_log = root / "app.log"
        self.app_log.write_text("[live-edit] injected (an earlier reload)\n")

        def regenerate(ctx, rel):
            (ctx.copy / rel).write_text("Text(\"new\")\n")
            return {"wrote": True, "ms": 1}
        self.e.regenerate = regenerate
        self.e.update_manifest = lambda ctx, rel, report: None
        self.saved = edits.FAILSAFE_S
        edits.FAILSAFE_S = 8.0  # so a run that is still red doesn't leave a thread waiting ten minutes
        self.patch = mock.patch.object(edits.appctl, "running", lambda paths: {"pid": 4242, "log": str(self.app_log)})
        self.patch.start()
        self.order: list[tuple[str, float]] = []

    def tearDown(self):
        self.patch.stop()
        edits.FAILSAFE_S = self.saved
        self.tmp.cleanup()

    def start_reload(self) -> dict:
        """A reload as the apply queue's worker runs one: under the lock, from the moment the copy file is written."""
        box: dict = {}

        def run():
            with self.e.lock:
                box["result"] = self.e.reload(self.ctx, "V.swift", 3, {}, {}, time.time())
                self.order.append(("reload returned", time.time()))
        t = threading.Thread(target=run, daemon=True)
        t.start()
        box["thread"] = t
        end = time.time() + 2
        while not (self.copy / "V.swift").exists() and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.3)  # into the wait for InjectionNext
        return box

    def inject_soon(self, after: float = 0.2) -> None:
        """InjectionNext answering: the lines the app's log gets when a reload lands."""
        def inject():
            time.sleep(after)
            with open(self.app_log, "a") as f:
                f.write("Recompiling V.swift\n[live-edit] injected V.swift\n")
        threading.Thread(target=inject, daemon=True).start()

    def cli_rebuild(self, rebuild: bool = True) -> dict:
        box: dict = {}

        def run_setup(wt, rebuild=False, force=False):
            self.order.append(("setup began", time.time()))
            box["locked"] = self.e.lock.locked()
            box["copy"] = (self.copy / "V.swift").read_text()
            return {"ok": True, "rebuild": rebuild}

        def run():
            t0 = time.time()
            with mock.patch.object(self.h, "run_setup", run_setup):
                box["out"] = self.h.run_setup_holding_copy(self.wt.resolve(), rebuild=rebuild)
            box["s"] = time.time() - t0
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(QUICK_S + 1)
        box["finished"] = not t.is_alive()
        return box

    def test_a_cli_rebuild_does_not_wait_behind_a_reload_injectionnext_never_answers(self):
        reload = self.start_reload()
        rebuild = self.cli_rebuild()
        self.assertTrue(rebuild["finished"], "the Rebuild still waits for the reload's lock")
        self.assertLess(rebuild["s"], QUICK_S)
        self.assertEqual(rebuild["out"], {"ok": True, "rebuild": True})
        self.assertTrue(rebuild["locked"])  # the setup ran with the copy held
        reload["thread"].join(2)
        result = reload["result"]["result"]
        self.assertNotEqual(result, "injected")  # never a false success
        self.assertEqual(result, edits.REBUILD_TOOK_OVER)
        self.assertEqual([what for what, _ in self.order], ["reload returned", "setup began"])  # one writer at a time
        self.assertEqual(rebuild["copy"], "Text(\"new\")\n")  # the copy holds the reload's whole file

    def test_a_reload_that_lands_with_no_rebuild_waiting_is_unchanged(self):
        self.inject_soon()
        with self.e.lock:
            out = self.e.reload(self.ctx, "V.swift", 3, {}, {}, time.time())
        self.assertEqual(out["result"], "injected")
        self.assertFalse(self.e.lock.locked())

    def test_after_the_rebuild_a_reload_waits_again(self):
        self.start_reload()
        self.assertTrue(self.cli_rebuild()["finished"])
        self.inject_soon()
        with self.e.lock:
            out = self.e.reload(self.ctx, "V.swift", 3, {}, {}, time.time())
        self.assertEqual(out["result"], "injected")  # the Rebuild's call to end the wait doesn't outlive it


    def test_a_reload_that_landed_says_so_though_a_rebuild_waits(self):
        """Code review: the Rebuild's call was looked at before the log, so a reload that had landed read as not reloaded."""
        write = self.e.regenerate

        def regenerate_and_land(ctx, rel):
            out = write(ctx, rel)
            with open(self.app_log, "a") as f:  # InjectionNext answers before the reload's first look
                f.write("Recompiling V.swift\n[live-edit] injected V.swift\n")
            self.e._rebuilds_waiting = 1  # and a Rebuild starts waiting at the same moment
            return out
        self.e.regenerate = regenerate_and_land
        with self.e.lock:
            out = self.e.reload(self.ctx, "V.swift", 3, {}, {}, time.time())
        self.assertEqual(out["result"], "injected")

    def test_a_start_does_not_end_a_reload(self):
        """Code review: `swift-live-edit start` reaches the same path and may build nothing (the app already runs its build), so
        it waits for the lock as before and the reload goes on to land."""
        reload = self.start_reload()
        start = self.cli_rebuild(rebuild=False)
        self.assertFalse(start["finished"])  # still waiting behind the reload
        self.inject_soon(0)
        reload["thread"].join(3)
        self.assertEqual(reload["result"]["result"], "injected")
        end = time.time() + 2
        while "out" not in start and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(start["out"], {"ok": True, "rebuild": False})
        self.assertEqual([what for what, _ in self.order], ["reload returned", "setup began"])

    def test_the_page_s_rebuild_ends_it_the_same_way(self):
        """routes.Routes.rebuild takes the copy through `holding_copy()`, as the command line does."""
        reload = self.start_reload()
        t0 = time.time()
        with self.e.holding_copy():
            took = time.time() - t0
        self.assertLess(took, QUICK_S)
        reload["thread"].join(2)
        self.assertEqual(reload["result"]["result"], edits.REBUILD_TOOK_OVER)


if __name__ == "__main__":
    unittest.main()
