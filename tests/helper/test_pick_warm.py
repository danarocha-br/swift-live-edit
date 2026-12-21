"""Slice 9 step 14 (#38 Q2): once the app is up after a setup, the first pick's one-time cost is paid in the background, once
per SourceKit-LSP, after the setup's own steps: a `props` on the root view, then one lookup in each other module on screen,
giving way to a pick."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper import edits


class FakeNames:
    def __init__(self, state="warming", log=None):
        self.state = state
        self.looked = log if log is not None else []

    def definition(self, path, line, col, force=False):
        self.looked.append((Path(path).name, line, col))
        return [{"uri": "file:///x"}]


class Helper:
    def __init__(self, rows):
        self.rows = rows
        self.events = []

    def log(self, event, **kw):
        self.events.append((event, kw))

    def ask_app(self, cmd, data, timeout=1.0):
        return {"rows": self.rows} if cmd == "insp layers" and self.rows is not None else {}


def entry(key, path, line, column):
    return key, {"key": key, "path": path, "line": line, "column": column}


class PickWarmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for rel in ("app/Menu.swift", "Kit/Today.swift", "Kit/Row.swift", "Kit/Card.swift"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        (root / "gen").mkdir()
        manifest = dict([entry("App/Menu.swift:40:9", "app/Menu.swift", 40, 9),
                         entry("App/Menu.swift:12:5", "app/Menu.swift", 12, 5),
                         entry("Kit/Today.swift:63:9", "Kit/Today.swift", 63, 9),
                         entry("Kit/Row.swift:20:7", "Kit/Row.swift", 20, 7),
                         entry("Kit/Card.swift:8:5", "Kit/Card.swift", 8, 5)])
        (root / "gen" / "manifest.json").write_text(json.dumps(manifest))
        self.ctx = SimpleNamespace(worktree=root, manifest=root / "gen" / "manifest.json",
                                   config=SimpleNamespace(entry_points=[{"template": "reload-start", "file": "app/Menu.swift"}]))
        self.rows = [{"key": "App/Menu.swift:40:9"}, {"key": "App/Menu.swift:12:5"}, {"key": "Kit/Today.swift:63:9"},
                     {"key": None}, {"key": "Kit/Row.swift:20:7"}, {"key": "Kit/Card.swift:8:5"}]
        self.h = Helper(self.rows)
        self.e = edits.Edits(self.h)
        self.e.ctx = lambda: self.ctx
        self.asked = []
        self.done = threading.Event()

        def props(data):
            self.asked.append((data["path"], data["line"], data["column"], data.get("warm")))
            return {"ok": True}
        self.e._props = props  # the warm-up asks the inner props, not the route
        self.saved = edits.WARM_WAIT_S

    def tearDown(self):
        edits.WARM_WAIT_S = self.saved
        self.tmp.cleanup()

    def wait_for(self, event, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            if any(e == event for e, _ in self.h.events):
                return dict(next(kw for e, kw in self.h.events if e == event))
            time.sleep(0.02)
        self.fail(f"no {event} logged")

    def test_it_waits_for_the_lsp_then_warms_the_first_root_files(self):
        names = self.e.names = FakeNames("warming")
        t = time.time()
        self.e.warm_first_pick({})
        self.assertLess(time.time() - t, 0.2)  # off the setup's path: it returns at once
        time.sleep(0.3)
        self.assertEqual(self.asked, [])  # nothing is asked of an LSP that isn't ready
        names.state = "ready"
        logged = self.wait_for("pick_warm")
        self.assertEqual(self.asked, [("app/Menu.swift", 40, 9, True)])  # the root view's props, as a pick would ask
        self.assertEqual(names.looked, [("Today.swift", 63, 9)])  # one lookup in each other module: Row and Card are in Kit
        self.assertEqual(logged["files"], ["app/Menu.swift", "Kit/Today.swift"])

    def test_at_most_warm_modules(self):
        self.e.names = FakeNames("ready")
        saved = edits.WARM_MODULES
        edits.WARM_MODULES = 1
        try:
            self.e.warm_first_pick({})
            self.wait_for("pick_warm")
        finally:
            edits.WARM_MODULES = saved
        self.assertEqual(self.asked, [("app/Menu.swift", 40, 9, True)])

    def test_a_pick_goes_first(self):
        names = self.e.names = FakeNames("ready")
        with self.e._user_ask():  # a pick under way when the warm-up starts
            self.e.warm_first_pick({})
            time.sleep(0.4)
            self.assertEqual((self.asked, names.looked), ([], []))
        logged = self.wait_for("pick_warm")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(names.looked, [("Today.swift", 63, 9)])
        self.assertGreaterEqual(logged["gaveWayS"], 0.3)

    def test_props_and_fields_count_as_picks_and_a_caller_s_warm_flag_is_dropped(self):
        seen = []
        e = edits.Edits(self.h)
        e._props = lambda data: seen.append(("props", e._asking, data.get("warm")))
        e._fields = lambda data: seen.append(("fields", e._asking))
        e.props({"path": "x"})
        e.fields({"path": "x"})
        e.props({"path": "x", "warm": True})
        self.assertEqual(seen, [("props", 1, None), ("fields", 1), ("props", 1, None)])  # the route can't skip the queue
        self.assertEqual(e._asking, 0)

    def test_a_key_the_manifest_doesn_t_hold_is_passed_over(self):
        self.h.rows = [{"key": "Gone/Old.swift:1:1"}, {"key": "Kit/Card.swift:8:5"}]
        self.e.names = FakeNames("ready")
        self.e.warm_first_pick({})
        self.wait_for("pick_warm")
        self.assertEqual(self.asked, [("Kit/Card.swift", 8, 5, True)])

    def test_once_per_sourcekit_lsp(self):
        self.e.names = FakeNames("ready")
        self.e.warm_first_pick({})
        self.wait_for("pick_warm")
        self.e.warm_first_pick({})  # a relaunch on the same LSP
        time.sleep(0.3)
        self.assertEqual((len(self.asked), len(self.e.names.looked)), (1, 1))
        self.h.events.clear()
        self.e.names = FakeNames("ready")  # a new helper's LSP
        self.e.warm_first_pick({})
        self.wait_for("pick_warm")
        self.assertEqual((len(self.asked), len(self.e.names.looked)), (2, 1))

    def test_with_no_layer_tree_it_warms_the_entry_point_s_file(self):
        self.h.rows = None
        self.e.names = FakeNames("ready")
        self.e.warm_first_pick({})
        self.wait_for("pick_warm")
        self.assertEqual(self.asked, [("app/Menu.swift", 12, 5, True)])

    def test_a_failed_lsp_asks_nothing(self):
        self.e.names = FakeNames("failed: no build server")
        self.e.warm_first_pick({})
        logged = self.wait_for("pick_warm")
        self.assertEqual(logged["skipped"], "failed: no build server")
        self.assertEqual(self.asked, [])

    def test_no_lsp_yet_starts_nothing(self):
        self.e.names = None
        self.e.warm_first_pick({})
        time.sleep(0.2)
        self.assertEqual((self.asked, self.h.events), ([], []))

    def test_an_error_is_logged_and_goes_no_further(self):
        self.e.names = FakeNames("ready")
        self.e._props = lambda data: (_ for _ in ()).throw(RuntimeError("splice gave no answer"))
        self.e.warm_first_pick({})
        logged = self.wait_for("pick_warm_error")
        self.assertIn("splice gave no answer", logged["error"])


class FirstStartTests(unittest.TestCase):
    """Review finding 2: on a package project's very first start, `ensure_names` runs at setup's step 1, before
    the copy has a gen-state, so the LSP starts as `failed: NO_PROBE`. Nothing asked again before the warm-up, which saw
    the failed state, gave up and kept that LSP as warmed: the first pick paid the full cost. Real `Names`, with a stand-in
    for SourceKit-LSP (no process is started)."""

    def setUp(self):
        from helper import names as names_mod
        self.names_mod = names_mod
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for rel in ("app/Menu.swift", "Kit/Today.swift"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("let a = Space.s4\n" * 70)
        (root / "gen").mkdir()
        (root / "gen" / "manifest.json").write_text(json.dumps(dict([entry("App/Menu.swift:40:9", "app/Menu.swift", 40, 9),
                                                                      entry("Kit/Today.swift:63:9", "Kit/Today.swift", 63, 9)])))
        self.ctx = SimpleNamespace(worktree=root, wt=root, gen_state=root / "gen", manifest=root / "gen" / "manifest.json",
                                   facts=SimpleNamespace(packages=["Kit"]),
                                   config=SimpleNamespace(entry_points=[{"template": "reload-start", "file": "app/Menu.swift"}]))
        answer = [{"uri": (root / "Kit/Today.swift").as_uri(), "range": {"start": {"line": 0, "character": 0}}}]

        class LSP:
            def __init__(self, root, log):
                pass

            def request(self, method, params, timeout=30):
                return {"result": answer}

            def notify(self, method, params):
                pass
        self.saved = (edits.Ledger, edits.warm_probe, names_mod.LSP)
        names_mod.LSP = LSP
        edits.Ledger = lambda paths: SimpleNamespace(has=lambda p: True, record=lambda *a: None, remember=lambda *a: False)
        edits.warm_probe = lambda ctx: (str(root / "Kit/Today.swift"), 1, 15) if (ctx.gen_state / "gen-state.json").exists() \
            else None
        self.h = Helper([{"key": "App/Menu.swift:40:9"}, {"key": "Kit/Today.swift:63:9"}])
        self.h.paths = None
        self.e = edits.Edits(self.h)
        self.e.ctx = lambda: self.ctx
        self.asked = []
        self.e._props = lambda data: self.asked.append((data["path"], data.get("warm")))

    def tearDown(self):
        edits.Ledger, edits.warm_probe, self.names_mod.LSP = self.saved
        self.tmp.cleanup()

    wait_for = PickWarmTests.wait_for

    def first_setup(self):
        n = self.e.ensure_names(self.ctx)  # on_setup_begin: no gen-state yet
        for _ in range(100):
            if n.state != "starting":
                break
            time.sleep(0.02)
        self.assertEqual(n.state, f"failed: {edits.NO_PROBE}")
        return n

    def test_the_first_start_s_warm_up_runs_once_the_copy_is_generated(self):
        n = self.first_setup()
        (self.ctx.gen_state / "gen-state.json").write_text("{}")  # the build generated the copy
        self.e.warm_first_pick({})  # on_launched
        logged = self.wait_for("pick_warm")
        self.assertNotIn("skipped", logged)
        self.assertIs(self.e.names, n)  # the same SourceKit-LSP, warmed: not a second one
        self.assertEqual(n.state, "ready")
        self.assertEqual(self.asked, [("app/Menu.swift", True)])

    def test_still_once_per_sourcekit_lsp(self):
        self.first_setup()
        (self.ctx.gen_state / "gen-state.json").write_text("{}")
        self.e.warm_first_pick({})
        self.wait_for("pick_warm")
        self.h.events.clear()
        self.e.warm_first_pick({})  # a relaunch on the same LSP
        time.sleep(0.3)
        self.assertEqual((self.asked, self.h.events), ([("app/Menu.swift", True)], []))

    def test_with_no_name_yet_a_later_launch_still_warms_it(self):
        self.first_setup()
        self.e.warm_first_pick({})  # still no gen-state: nothing to warm with, and the LSP isn't kept as warmed
        time.sleep(0.3)
        self.assertEqual(self.asked, [])
        (self.ctx.gen_state / "gen-state.json").write_text("{}")
        self.e.warm_first_pick({})  # the next launch (a Rebuild)
        self.assertNotIn("skipped", self.wait_for("pick_warm"))
        self.assertEqual(self.asked, [("app/Menu.swift", True)])


if __name__ == "__main__":
    unittest.main()
