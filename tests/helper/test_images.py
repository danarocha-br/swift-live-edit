"""Plan 2 step 9: before and after images per applied batch. A fake app answers `insp screen` and `insp shot`; the apply queue
runs with a fake apply. No app."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import FakeEdits, tree, wait_for
from helper.applyqueue import ApplyQueue
from helper.images import EARLIER_EDITS, NOT_ON_VIEW, NOTHING_ON_VIEW, Images
from helper.ledger import ensure_state_folders
from helper.paths import Paths

TODAY = "packages/tidepool-kit/Sources/FeatureInbox/InboxView.swift"
NAV = "packages/tidepool-kit/Sources/FeatureInbox/InboxDayNavigator.swift"
SETTINGS = "packages/tidepool-kit/Sources/FeatureAccounts/SettingsView.swift"
TOKENS = "packages/design-system/Sources/DesignSystem/generated/Tokens.swift"


class FakeApp:
    def __init__(self):
        self.tab = "Today"
        self.on_screen = {"Today": [TODAY, NAV], "Settings": [SETTINGS]}
        self.shots: list[str] = []

    def __call__(self, cmd, args=None, timeout=2.0):
        if cmd == "insp screen":
            return {"ok": True, "title": "Tidepool", "tab": self.tab, "visible": True, "files": self.on_screen[self.tab]}
        if cmd == "insp shot":
            Path(args["path"]).write_bytes(b"\x89PNG " + self.tab.encode())
            self.shots.append(Path(args["path"]).name)
            return {"ok": True, "path": args["path"], "ms": 80.0, "width": 10, "height": 10, "bytes": 10,
                    "scale": 2.0, "points": [5.0, 5.0]}
        return {"ok": False, "error": "unknown"}


class ImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({f"k{i}": {"path": p} for i, p in enumerate([TODAY, NAV, SETTINGS])}))
        self.app = FakeApp()
        self.logs: list[tuple] = []
        self.h = SimpleNamespace(paths=paths, app={"conn": True}, ask_app=self.app,
                                 log=lambda ev, **kw: self.logs.append((ev, kw)),
                                 edits=SimpleNamespace(ctx=lambda: SimpleNamespace(manifest=manifest)))
        self.im = Images(self.h)

    def tearDown(self):
        self.tmp.cleanup()

    def batch(self, files):
        self.im.before(files)
        self.im.after(files, {"result": "injected"})
        return self.im.view()

    def test_one_batch_keeps_one_before_and_one_after_of_the_screen(self):
        b = self.batch([TODAY])
        self.assertEqual(len(b["screens"]), 1)
        s = b["screens"][0]
        self.assertEqual(s["screen"], "Tidepool · Today")
        self.assertEqual((s["before"]["name"], s["after"]["name"]), ("001-before.png", "002-after.png"))
        self.assertIsNone(s["notice"])
        self.assertEqual(s["because"], [TODAY])

    def test_the_oldest_before_stays_and_the_latest_after_replaces_the_older(self):
        self.batch([TODAY])
        b = self.batch([NAV])
        s = b["screens"][0]
        self.assertEqual(s["before"]["name"], "001-before.png")
        self.assertEqual(s["after"]["name"], "003-after.png")
        folder = self.im.base() / self.im.run_id
        self.assertFalse((folder / "002-after.png").exists())
        self.assertTrue((folder / "001-before.png").exists())

    def test_every_batch_gets_a_new_id_even_without_images(self):
        ids = [self.batch([SETTINGS])["id"], self.batch([SETTINGS])["id"], self.batch([TODAY])["id"]]
        self.assertEqual(len(set(ids)), 3)

    def test_a_batch_that_draws_nothing_on_the_screen_keeps_no_pair(self):
        b = self.batch([SETTINGS])
        self.assertEqual(b["screens"], [])
        self.assertEqual(b["note"], NOTHING_ON_VIEW)
        self.assertEqual(self.app.shots, ["001-before.png"])  # the before is taken before it's known; no after

    def test_a_file_that_draws_no_view_keeps_the_pair(self):
        b = self.batch([TOKENS])
        self.assertEqual(b["screens"][0]["because"], [TOKENS])

    def test_a_before_after_an_earlier_edit_that_could_touch_it_carries_the_notice(self):
        self.app.tab = "Settings"
        self.batch([TOKENS])  # applied while Settings was on view; tokens reach every screen
        self.app.tab = "Today"
        b = self.batch([TODAY])
        self.assertEqual(b["screens"][0]["notice"], EARLIER_EDITS)

    def test_an_earlier_edit_of_another_screen_brings_no_notice(self):
        self.app.tab = "Settings"
        self.batch([SETTINGS])
        self.app.tab = "Today"
        self.assertIsNone(self.batch([TODAY])["screens"][0]["notice"])

    def test_a_new_run_keeps_an_open_sessions_images(self):
        # Plan 6 step 4: images last until Done, across runs (rule 36).
        self.batch([TODAY])
        run = self.im.run_id
        self.im.new_run()
        self.assertEqual(self.im.run_id, run)
        self.assertTrue((self.im.base() / run / "001-before.png").exists())

    def test_a_new_run_with_no_session_starts_fresh(self):
        old = self.im.base() / self.im.run_id
        (old / "stray.png").parent.mkdir(parents=True, exist_ok=True)
        (old / "stray.png").write_bytes(b"x")
        self.im.run_id = "older"
        self.im.new_run()
        self.assertFalse(old.exists())
        self.assertIsNone(self.im.view())

    def test_done_removes_every_image(self):
        self.batch([TODAY])
        old = self.im.base() / self.im.run_id
        self.im.close()
        self.assertFalse(old.exists())
        self.assertEqual(self.im.review_view()["screens"], [])

    # Plan 8 step 16: one "latest shot" record, written by After and by the tile; tile.png goes at Done.
    def test_after_writes_the_latest_shot(self):
        self.assertIsNone(self.im.latest)
        self.batch([TODAY])
        latest = self.im.latest
        self.assertEqual(latest["kind"], "after")
        self.assertEqual(Path(latest["file"]).name, "002-after.png")
        self.assertTrue(Path(latest["file"]).is_file())
        self.assertEqual((latest["scale"], latest["points"]), (2.0, [5.0, 5.0]))
        self.assertIn("time", latest)

    def test_a_before_does_not_write_the_latest_shot(self):
        self.im.before([TODAY])
        self.assertIsNone(self.im.latest)

    def test_close_deletes_tile_png_and_the_latest_shot(self):
        tile = self.im.tile_path()
        self.assertEqual(tile, self.im.base() / "tile.png")
        tile.write_bytes(b"\x89PNG tile")
        self.im.set_latest({"kind": "tile", "file": str(tile), "time": 1.0})
        self.im.close()
        self.assertFalse(tile.exists())
        self.assertIsNone(self.im.latest)

    def test_after_tells_the_tile_it_is_coming_and_what_it_took(self):
        seen = []
        self.im.on_after_start = lambda: seen.append("start")
        self.im.on_after_end = lambda rec: seen.append(Path(rec["file"]).name if rec else None)
        self.batch([TODAY])
        self.batch([SETTINGS])  # Settings isn't on view: no after-image
        self.assertEqual(seen, ["start", "002-after.png", "start", None])

    def test_a_restart_reads_the_sessions_screens_back(self):
        self.batch([TODAY])
        again = Images(self.h)
        self.assertEqual(again.run_id, self.im.run_id)
        v = again.review_view()
        self.assertEqual([s["screen"] for s in v["screens"]], ["Tidepool · Today"])
        self.assertEqual(v["screens"][0]["before"]["name"], "001-before.png")
        again.before([NAV])
        again.after([NAV], {"result": "injected"})
        self.assertEqual(again.review_view()["screens"][0]["after"]["name"], "003-after.png")  # names go on

    def test_review_shows_edited_screens_only_and_the_not_on_view_notice(self):
        self.app.tab = "Settings"
        self.batch([TODAY])  # Today's file changed while Settings was on view: no pair, the notice
        v = self.im.review_view()
        self.assertEqual(v["screens"], [])
        self.assertEqual(v["notOnView"], NOT_ON_VIEW)
        self.app.tab = "Today"
        self.batch([TODAY])  # now on view: its pair, and the notice goes
        v = self.im.review_view()
        self.assertEqual([s["screen"] for s in v["screens"]], ["Tidepool · Today"])
        self.assertIsNone(v["notOnView"])
        self.assertIsNone(self.im.review_view({SETTINGS})["notOnView"])

    def test_a_batch_on_two_screens_keeps_one_pair_and_notes_the_other(self):
        # Plan 6 step 4's check, as seen on the Mac: a Claude turn on Today (on view) and Settings (not) gave the pair and
        # no notice, because only a batch that touched nothing was noted.
        self.batch([TODAY, SETTINGS])
        v = self.im.review_view()
        self.assertEqual([s["screen"] for s in v["screens"]], ["Tidepool · Today"])
        self.assertEqual(v["screens"][0]["files"], [TODAY])
        self.assertEqual(v["notOnView"], NOT_ON_VIEW)
        self.assertEqual(v["unimaged"], [SETTINGS])
        self.app.tab = "Settings"
        self.batch([SETTINGS])  # its own pair later: the notice goes
        self.assertIsNone(self.im.review_view()["notOnView"])

    def test_a_panel_edit_takes_its_pair_off_the_answer_path(self):
        pending = self.im.panel_before([TODAY])
        self.assertIsNone(self.im.pending)
        self.im.panel_after([TODAY], {"writtenAt": 1, "result": "injected"}, pending)
        self.assertTrue(wait_for(lambda: len(self.im.review_view()["screens"]) == 1))
        self.assertEqual(self.app.shots, ["001-before.png", "002-after.png"])

    def test_a_held_panel_edit_takes_no_after(self):
        pending = self.im.panel_before([TODAY])
        self.im.panel_after([TODAY], {"writtenAt": 1, "result": "held"}, pending)
        import time
        time.sleep(0.5)
        self.assertEqual(self.app.shots, ["001-before.png"])

    def test_the_page_gets_an_image_by_its_name_only(self):
        self.batch([TODAY])
        r = self.im.image({"name": "001-before.png"})
        self.assertTrue(r["ok"])
        for bad in ("../helper.json", "001-before.png/..", "x.png", ""):
            self.assertFalse(self.im.image({"name": bad})["ok"], bad)

    def test_each_project_keeps_its_own_images(self):
        # Finding #4 of the slice 6 Mac checks: Maccy's review showed the trial's pairs, and Maccy's Done deleted them.
        self.h.worktree = Path(self.tmp.name) / "trial"
        self.batch([TODAY])
        trial_run, trial_base = self.im.run_id, self.im.base()
        self.h.worktree = Path(self.tmp.name) / "maccy"
        self.assertEqual(self.im.review_view()["screens"], [])  # another project: none of the trial's pairs
        self.assertNotEqual(self.im.base(), trial_base)
        self.batch([TODAY])
        self.im.close()  # Maccy's Done
        self.assertTrue((trial_base / trial_run / "001-before.png").exists())
        self.h.worktree = Path(self.tmp.name) / "trial"
        v = self.im.review_view()
        self.assertEqual(self.im.run_id, trial_run)
        self.assertEqual([s["screen"] for s in v["screens"]], ["Tidepool · Today"])
        self.assertTrue(self.im.image({"name": "001-before.png"})["ok"])

    def test_the_shared_layout_from_before_goes_once(self):
        from helper.images import drop_shared_layout
        root = self.h.paths.images
        (root / "20261125-120000").mkdir(parents=True)
        (root / "current").write_text("20261125-120000")
        keep = self.im.base()
        drop_shared_layout(root)
        self.assertFalse((root / "20261125-120000").exists())
        self.assertFalse((root / "current").exists())
        self.assertTrue(keep.is_dir())

    def test_an_undone_files_screen_leaves_the_review(self):
        # Finding #6: pairs stayed under the screen after their edits were undone.
        self.batch([TODAY])
        self.app.tab = "Settings"
        self.batch([SETTINGS])
        v = self.im.review_view({SETTINGS})  # Today's edit undone: only Settings is left in the session
        self.assertEqual([(s["screen"], s["files"]) for s in v["screens"]], [("Tidepool · Settings", [SETTINGS])])
        self.assertEqual(len(self.im.review_view({TODAY, SETTINGS})["screens"]), 2)

    def test_no_app_takes_no_images(self):
        self.h.app["conn"] = None
        self.im.before([TODAY])
        self.im.after([TODAY], None)
        self.assertEqual(self.app.shots, [])


class QueueHookTests(unittest.TestCase):
    def test_the_queue_calls_before_and_after_around_each_batch_and_a_failing_hook_stops_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = FakeEdits(tree(Path(tmp) / "wt"))
            q = ApplyQueue(fake)
            seen = []

            def before(files):
                seen.append(("before", files))
                raise RuntimeError("no window")
            q.before_batch = before
            q.after_batch = lambda files, row: seen.append(("after", files))
            q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
            self.assertTrue(wait_for(lambda: len(seen) == 2))
            self.assertEqual(seen, [("before", ["app/App/AppView.swift"]), ("after", ["app/App/AppView.swift"])])
            self.assertEqual(len(fake.applied), 1)


if __name__ == "__main__":
    unittest.main()
