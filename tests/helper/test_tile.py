"""Plan 8 step 16 (#16, #20; rules 48 and 49): when the In the app picture is taken, and `/api/tile`.

A fake app answers `insp shot`; the tile is fed the state answers the page's poll already brings back through `/api/app`,
with a clock the test moves. No app, no thread: `pump` takes the picture that is due."""
import base64
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper import daemon, tile as tile_mod
from helper.images import Images
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.tile import Tile


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeApp:
    def __init__(self):
        self.shots: list[str] = []
        self.gate: threading.Event | None = None  # set to hold a shot in flight
        self.started = threading.Event()

    def __call__(self, cmd, args=None, timeout=2.0):
        if cmd == "insp shot":
            self.started.set()
            if self.gate is not None:
                self.gate.wait(5)
            Path(args["path"]).write_bytes(b"\x89PNG " + str(len(self.shots)).encode())
            self.shots.append(args["path"])
            return {"ok": True, "path": args["path"], "ms": 31.0, "width": 800, "height": 1600, "bytes": 7,
                    "scale": 2.0, "points": [400.0, 800.0]}
        if cmd == "insp screen":
            return {"ok": True, "title": "App", "tab": "Today", "visible": True, "files": ["A.swift"]}
        return {"ok": False, "error": "unknown"}


def st(key="App/A.swift:1:1", window=7, tab="Today", gen=1, size=(400, 800), rect=(10, 20, 41, 17), visible="same",
       shown=True, n=1):
    s = {"ok": True, "n": n, "generation": gen, "tab": tab, "window": window, "windowVisible": shown,
         "windowSize": list(size)}
    if key is not None:
        s["selected"] = {"key": key, "name": "Text", "rect": list(rect),
                         "visible": list(rect) if visible == "same" else visible}
    return s


class TileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({"k": {"path": "A.swift"}}))
        self.app = FakeApp()
        self.logs: list[tuple] = []
        self.h = SimpleNamespace(paths=paths, app={"conn": True}, ask_app=self.app,
                                 log=lambda ev, **kw: self.logs.append((ev, kw)),
                                 edits=SimpleNamespace(ctx=lambda: SimpleNamespace(manifest=manifest)))
        self.im = Images(self.h)
        self.clock = Clock()
        self.on = True
        self.tile = Tile(self.h, self.im, clock=self.clock, thread=False, pictures=lambda: self.on)

    def tearDown(self):
        self.tmp.cleanup()

    def shots(self):
        return len(self.app.shots)

    def later(self, s):
        self.clock.t += s
        self.tile.pump()

    def see(self, state, then=0.0):
        self.tile.observe(state)
        self.later(then)

    # Each trigger takes one picture.

    def test_the_first_selection_takes_one_picture(self):
        self.see(st())
        self.assertEqual(self.shots(), 1)
        self.assertEqual(Path(self.app.shots[0]), self.im.tile_path())
        self.assertEqual(self.im.latest["kind"], "tile")

    def test_a_new_screen_takes_one(self):
        self.see(st())
        self.see(st(window=9))
        self.assertEqual(self.shots(), 2)

    def test_a_tab_change_takes_one(self):
        self.see(st())
        self.see(st(tab="Settings"))
        self.assertEqual(self.shots(), 2)

    def test_a_reload_takes_one_after_the_settle(self):
        self.see(st())
        self.see(st(gen=2), then=0.29)
        self.assertEqual(self.shots(), 1)
        self.later(0.02)
        self.assertEqual(self.shots(), 2)
        self.assertEqual(self.im.latest["generation"], 2)

    def test_a_moving_rect_takes_one_once_it_stops(self):
        self.see(st())
        for y in (30, 40, 50):
            self.see(st(rect=(10, y, 41, 17)), then=0.1)
        self.assertEqual(self.shots(), 1)  # 0.1 s after the last move: still waiting
        self.later(0.66)  # the debounce, 0.75 s since the last move
        self.assertEqual(self.shots(), 2)

    def test_a_rect_moving_at_the_polls_pace_waits_until_it_stops(self):
        # Code review (step 21): the page polls every 0.5 s, so a scroll reaches the tile once per poll. The debounce must
        # outlast a poll, or a picture is taken between every two polls of one scroll.
        self.see(st())
        for y in (30, 40, 50, 60):
            self.see(st(rect=(10, y, 41, 17)), then=0.5)
        self.assertEqual(self.shots(), 1)  # still scrolling: nothing yet
        self.later(0.3)
        self.assertEqual(self.shots(), 2)  # it stopped: one picture

    def test_a_resized_window_takes_one_once_it_stops(self):
        self.see(st())
        self.see(st(size=(420, 800)), then=0.1)
        self.see(st(size=(440, 800)), then=0.1)
        self.assertEqual(self.shots(), 1)
        self.later(0.66)
        self.assertEqual(self.shots(), 2)

    # What takes none.

    def test_the_poll_takes_none(self):
        self.see(st())
        for _ in range(20):
            self.see(st(), then=0.5)
        self.assertEqual(self.shots(), 1)

    def test_a_same_screen_selection_reuses_the_picture(self):
        self.see(st())
        self.see(st(key="App/A.swift:9:9", rect=(0, 0, 400, 50), n=2), then=1.0)
        self.see(st(key="App/A.swift:3:3", rect=(5, 5, 10, 10), n=2), then=1.0)  # a walk
        self.assertEqual(self.shots(), 1)

    def test_a_selection_on_a_changed_screen_takes_one(self):
        self.see(st())
        self.see(st(key=None, tab="Settings"))  # nothing selected: no picture
        self.assertEqual(self.shots(), 1)
        self.see(st(key="App/S.swift:1:1", tab="Settings"))
        self.assertEqual(self.shots(), 2)

    def test_nothing_selected_takes_none(self):
        self.see(st(key=None), then=1.0)
        self.assertEqual(self.shots(), 0)

    def test_a_hidden_window_takes_none(self):
        self.see(st(shown=False), then=1.0)
        self.see(st(shown=False, tab="Settings"), then=1.0)
        self.assertEqual(self.shots(), 0)

    def test_pictures_off_takes_none_ever(self):
        self.on = False
        self.see(st())
        self.see(st(tab="Settings"))
        self.see(st(gen=2), then=1.0)
        self.assertEqual(self.tile.route({"retake": True})["ok"], False)
        self.later(1.0)
        self.assertEqual(self.shots(), 0)
        out = self.tile.route({"png": True})
        self.assertIs(out["pictures"], False)
        self.assertIsNone(out["picture"])
        self.assertNotIn("png", out)

    def test_pictures_off_serves_no_after_shot_either(self):
        self.on = False
        self.see(st())
        self.im.before(["A.swift"])
        self.im.after(["A.swift"], {"result": "injected"})
        self.assertIsNotNone(self.im.latest)  # After keeps its pair for Changes, as in slice 2
        self.assertIsNone(self.tile.route({"png": True})["picture"])

    # One in flight.

    def test_two_triggers_before_one_shot_take_one(self):
        self.see(st())
        self.see(st(tab="Settings", gen=2))  # a tab change and a reload at once
        self.later(0.1)
        self.see(st(tab="Settings", gen=2, rect=(10, 40, 41, 17)))  # and a move inside the settle
        self.later(0.8)
        self.assertEqual(self.shots(), 2)

    def test_a_trigger_while_a_shot_is_in_flight_takes_one_more_after_it(self):
        self.see(st())
        self.app.gate = threading.Event()
        self.app.started.clear()
        self.tile.observe(st(tab="Settings"))
        runner = threading.Thread(target=self.tile.pump)
        runner.start()
        self.assertTrue(self.app.started.wait(5))
        self.tile.observe(st(tab="Projects"))
        self.tile.observe(st(tab="Projects", gen=2))
        self.app.gate.set()
        runner.join(5)
        self.later(1.0)
        self.later(1.0)
        self.assertEqual(self.shots(), 3)  # the first, the one in flight, one more after it

    def test_a_retake_is_refused_while_one_is_in_flight(self):
        self.see(st())
        self.app.gate = threading.Event()
        self.app.started.clear()
        self.assertTrue(self.tile.route({"retake": True})["ok"])
        runner = threading.Thread(target=self.tile.pump)
        runner.start()
        self.assertTrue(self.app.started.wait(5))
        out = self.tile.route({"retake": True})
        self.assertEqual((out["ok"], out.get("busy")), (False, True))
        self.app.gate.set()
        runner.join(5)
        self.later(1.0)
        self.assertEqual(self.shots(), 2)

    def test_a_retake_takes_one_now(self):
        self.see(st())
        self.assertTrue(self.tile.route({"retake": True})["ok"])
        self.later(0)
        self.assertEqual(self.shots(), 2)

    # Sharing the After shot.

    def test_after_a_panel_edit_the_tile_takes_the_after_shot(self):
        self.see(st())
        self.im.on_after_start()  # images.after is on its way (a panel edit has been written)
        self.see(st(gen=2), then=1.0)  # the reload, seen by the poll before the After is taken
        self.assertEqual(self.shots(), 1)
        self.im.before(["A.swift"])  # the real pair, through images.py
        self.im.after(["A.swift"], {"result": "injected"})
        self.assertEqual(self.shots(), 3)  # before and after, taken by images.py
        self.assertEqual(self.im.latest["kind"], "after")
        self.see(st(gen=2), then=1.0)
        self.assertEqual(self.shots(), 3)
        self.assertEqual(self.tile.route({})["picture"]["generation"], 2)

    def test_an_after_seen_before_its_reload_still_counts(self):
        self.see(st())
        self.im.before(["A.swift"])
        self.im.after(["A.swift"], {"result": "injected"})  # the poll hasn't seen generation 2 yet
        self.see(st(gen=2), then=1.0)
        self.assertEqual(self.shots(), 3)
        self.assertEqual(self.im.latest["kind"], "after")

    def test_a_tab_change_while_an_after_is_coming_is_taken_after_it(self):
        # Code review (step 21): the After answers a reload, not a tab or size change that came while it was on its way;
        # the tile takes that one fresh once the After has landed, so a picture is never labelled with a layout it lacks.
        self.see(st())
        self.im.on_after_start()
        self.see(st(tab="Settings"), then=0.0)
        self.assertEqual(self.shots(), 1)
        self.im.before(["A.swift"])
        self.im.after(["A.swift"], {"result": "injected"})
        self.assertEqual(self.shots(), 3)
        self.later(0.01)
        self.assertEqual(self.shots(), 4)
        self.assertEqual(self.im.latest["kind"], "tile")

    def test_an_after_that_took_nothing_leaves_the_reload_to_the_tile(self):
        self.see(st())
        self.im.on_after_start()
        self.see(st(gen=2), then=1.0)
        self.im.on_after_end(None)
        self.later(0.31)
        self.assertEqual(self.shots(), 2)

    # The route.

    def test_the_route_answers_the_pictures_facts_and_the_selection(self):
        self.see(st(rect=(10, 20, 41, 17), visible=[10, 20, 41, 9]))
        out = self.tile.route({})
        self.assertTrue(out["ok"])
        self.assertIs(out["pictures"], True)
        pic = out["picture"]
        self.assertEqual((pic["generation"], pic["scale"], pic["points"], pic["size"]), (1, 2.0, [400.0, 800.0], [800, 1600]))
        self.assertIn("time", pic)
        self.assertEqual((out["rect"], out["visible"]), ([10, 20, 41, 17], [10, 20, 41, 9]))
        self.assertNotIn("png", out)
        self.assertNotIn("file", pic)  # the page never sees a path

    def test_the_route_sends_the_png_only_when_the_page_lacks_it(self):
        self.see(st())
        first = self.tile.route({"png": True})
        self.assertEqual(base64.b64decode(first["png"])[:4], b"\x89PNG")
        again = self.tile.route({"png": True, "have": first["picture"]["id"]})
        self.assertNotIn("png", again)
        self.see(st(tab="Settings"))
        newer = self.tile.route({"png": True, "have": first["picture"]["id"]})
        self.assertIn("png", newer)

    def test_the_page_never_names_a_path(self):
        self.see(st())
        self.tile.route({"retake": True, "path": "/tmp/elsewhere.png", "file": "/tmp/x.png"})
        self.later(0)
        self.assertEqual({Path(p) for p in self.app.shots}, {self.im.tile_path()})
        self.assertFalse(Path("/tmp/elsewhere.png").exists())

    def test_close_forgets_the_picture(self):
        self.see(st())
        self.im.close()
        self.assertIsNone(self.tile.route({"png": True})["picture"])
        self.assertFalse(self.im.tile_path().exists())

    def test_the_shot_is_logged_with_times_and_sizes_only(self):
        self.see(st())
        ev = [kw for e, kw in self.logs if e == "tile_shot"]
        self.assertEqual(len(ev), 1)
        self.assertEqual(set(ev[0]) - {"why", "appMs", "roundtripMs", "bytes", "size", "scale"}, set())


class LatestLockTests(unittest.TestCase):
    """Slice 9 step 2 (#40 Q5 (c)): the tile's updates to the latest-shot record go through `Images.lock`, so a newer shot
    never gets an older one's facts and a reader never sees a record half changed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        self.im = Images(SimpleNamespace(paths=paths, log=lambda *a, **k: None))

    def tearDown(self):
        self.tmp.cleanup()

    def test_an_update_for_a_replaced_shot_is_dropped(self):
        old = self.im.set_latest({"kind": "after", "file": "a"})
        new = self.im.set_latest({"kind": "tile", "file": "b"})
        self.assertIsNone(self.im.update_latest(old["id"], {"generation": 7}))
        self.assertNotIn("generation", self.im.latest)
        self.assertEqual(self.im.update_latest(new["id"], {"generation": 8})["generation"], 8)
        self.assertNotIn("generation", new)  # the record a reader held is never changed under it

    def test_concurrent_updates_do_not_interleave(self):
        stop = threading.Event()
        bad = []

        def shooter():
            n = 0
            while not stop.is_set():
                n += 1
                self.im.set_latest({"kind": "tile", "file": f"f{n}", "n": n})

        def updater():
            while not stop.is_set():
                rec = self.im.latest
                if rec is None:
                    continue
                out = self.im.update_latest(rec["id"], {"window": rec["n"], "generation": rec["n"]})
                if out is not None and (out["window"] != out["n"] or out["generation"] != out["n"]):
                    bad.append(out)

        def reader():
            while not stop.is_set():
                rec = self.im.latest
                if rec and "window" in rec and (rec["window"] != rec["n"] or rec.get("generation") != rec["n"]):
                    bad.append(rec)

        threads = [threading.Thread(target=f) for f in (shooter, updater, updater, reader)]
        for t in threads:
            t.start()
        time.sleep(0.3)
        stop.set()
        for t in threads:
            t.join()
        self.assertEqual(bad, [])


class PageAppCommandTests(unittest.TestCase):
    def test_page_app_commands_are_as_per_362_left_them(self):
        self.assertEqual(daemon.PAGE_APP_COMMANDS, frozenset(
            "insp " + c for c in ("layers", "outline", "state", "row", "up", "down", "show")))

    def test_the_tile_never_asks_on_a_thread_of_the_poll(self):
        # observe() only notes what changed; a picture is taken by pump() (the tile's own thread), never inside the
        # page's /api/app request.
        with tempfile.TemporaryDirectory() as d:
            paths = Paths(home=Path(d), plugin_data=Path(d) / "data")
            ensure_state_folders(paths)
            asked = []
            h = SimpleNamespace(paths=paths, app={"conn": True}, ask_app=lambda *a, **k: asked.append(a) or {"ok": False},
                                log=lambda *a, **k: None, edits=None)
            t = Tile(h, Images(h), clock=time.monotonic, thread=False, pictures=lambda: True)
            t.observe(st())
            t.observe(st(tab="Settings"))
            self.assertEqual(asked, [])


class SettingTests(unittest.TestCase):
    def test_a_config_that_cant_be_read_means_no_pictures(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIs(tile_mod.pictures_setting(Path(d)), False)  # no live-edit.json
            self.assertIs(tile_mod.pictures_setting(None), False)

    def test_no_pictures_key_takes_no_picture_and_says_so(self):
        # Plan 8 step 20: a readable live-edit.json without the key; the route answers pictures off and nothing is shot.
        from tests.helper.test_config import GOOD
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "app/config").mkdir(parents=True)
            (Path(d) / "app/config/Local.xcconfig").write_text("X = 1\n")
            (Path(d) / "live-edit.json").write_text(json.dumps(GOOD))
            self.assertIs(tile_mod.pictures_setting(Path(d)), False)  # readable, no key: off
            (Path(d) / "live-edit.json").write_text(json.dumps({**GOOD, "pictures": True}))
            self.assertIs(tile_mod.pictures_setting(Path(d)), True)  # the key still turns them on
            (Path(d) / "live-edit.json").write_text(json.dumps(GOOD))
            paths = Paths(home=Path(d), plugin_data=Path(d) / "data")
            ensure_state_folders(paths)
            asked = []
            h = SimpleNamespace(paths=paths, app={"conn": True}, ask_app=lambda *a, **k: asked.append(a) or {"ok": False},
                                log=lambda *a, **k: None, edits=None)
            t = Tile(h, Images(h), clock=time.monotonic, thread=False, pictures=lambda: tile_mod.pictures_setting(Path(d)))
            t.observe(st())
            t.observe(st(tab="Settings"))
            t.pump()
            out = t.route({})
            self.assertIs(out["pictures"], False)
            self.assertIsNone(out["picture"])
            self.assertFalse(t.route({"retake": True})["ok"])
            self.assertEqual([a for a in asked if a and a[0] == "insp shot"], [])


if __name__ == "__main__":
    unittest.main()
