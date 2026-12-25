"""Slice 9 step 7 (#38 Q1): the row check stays warm after the helper's own writes. Once a write lands, the row lookup runs
again in the background, so two back-to-back writes ask SourceKit-LSP once between them, not twice; a write that arrives
while the warm-up runs waits for it. A counting stand-in for SourceKit-LSP, the real `Names` and `Edits.edit`, no app."""
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_names import settled
from tests.helper.test_queue import wait_for
from helper import edits as edits_mod
from helper import names
from helper.ledger import ensure_state_folders
from helper.paths import Paths

REL = "Sources/Kit/Card.swift"
DECL = "Sources/DS/Space.swift"


class CountingLSP:
    """Answers every definition with `Space.s4`'s declaration, after `delay` seconds, and counts them."""
    delay = 0.0
    calls: list = []
    decl: Path = Path("/nonexistent")

    def __init__(self, root, log):
        pass

    def request(self, method, params, timeout=30):
        if method == "textDocument/definition":
            CountingLSP.calls.append(time.time())
            time.sleep(CountingLSP.delay)
            return {"result": {"uri": names.uri(str(CountingLSP.decl)), "range": {"start": {"line": 1, "character": 4}}}}
        return {"result": None}

    def notify(self, method, params):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.wt = root / "wt"
        (self.wt / REL).parent.mkdir(parents=True)
        (self.wt / DECL).parent.mkdir(parents=True)
        (self.wt / DECL).write_text("public enum Space {\n    public static let s4: CGFloat = 16\n}\n")
        self.file = self.wt / REL
        self.file.write_text("Text(\"a\").padding(Space.s4)\n")
        CountingLSP.calls, CountingLSP.delay, CountingLSP.decl = [], 0.0, self.wt / DECL
        self.orig, names.LSP = names.LSP, CountingLSP
        self.names = names.Names(self.wt, root / "log", warm=False)
        self.assertEqual(settled(self.names), "ready")

    def tearDown(self):
        names.LSP = self.orig
        self.tmp.cleanup()

    def check(self):
        """The row check's lookup for the one name on the line."""
        return self.names.classify(str(self.file), 1, 26, "s4")


class ClassifyTests(Base):
    def test_two_asks_at_once_make_one_lookup(self):
        CountingLSP.delay = 0.3
        got = []
        threads = [threading.Thread(target=lambda: got.append(self.check())) for _ in range(2)]
        threads[0].start()
        time.sleep(0.05)
        threads[1].start()
        for t in threads:
            t.join(5)
        self.assertEqual(len(CountingLSP.calls), 1)
        self.assertEqual([g["kind"] for g in got], ["token", "token"])

    def test_a_write_makes_the_next_ask_cold_without_a_warm_up(self):
        self.check()
        self.file.write_text("Text(\"a\").padding(Space.s4) \n")
        self.check()
        self.assertEqual(len(CountingLSP.calls), 2)  # the cost the warm-up moves off the write


class WarmAfterWriteTests(Base):
    """`Edits.edit` with its write and its check stood in: each write changes the file, then checks its row."""

    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        self.logged = []
        self.e = edits_mod.Edits(SimpleNamespace(paths=paths, log=lambda ev, **k: self.logged.append((ev, k))))
        self.e.queue = SimpleNamespace(run_panel=lambda run, rel=None: run())
        ctx = SimpleNamespace(worktree=self.wt)
        self.e.ctx = lambda: ctx
        self.e.rows_for = lambda ctx, rel, line, column: {"ok": True, "fields": [self.check()]}
        self.checked_at: list[float] = []
        self.n = 0
        self.reload_s = 0.0

        def write(data, t_recv):
            c = self.check()  # the row check before the write
            self.checked_at.append(time.time())
            self.n += 1
            self.file.write_text("Text(\"a\").padding(Space.s4)" + " " * self.n + "\n")
            if c["kind"] == "token":
                self.e.written(data)  # as `_edit` does once the write is in the file, before the reload
                time.sleep(self.reload_s)  # the reload, which the answer waits for
            return {"ok": c["kind"] == "token", "line": "Wrote", "writtenAt": time.time()}
        self.e._edit = write

    def edit(self):
        return self.e.edit({"path": REL, "line": 1, "column": 1, "field": "@padding", "expect": "Space.s4",
                            "value": "Space.s4"})

    def warmed(self, n):
        return wait_for(lambda: sum(1 for ev, _ in self.logged if ev == "rows_warm") >= n)

    def test_two_back_to_back_writes_ask_the_lsp_once_between_them(self):
        self.assertTrue(self.edit()["ok"])
        self.assertTrue(self.warmed(1))
        before = len(CountingLSP.calls)
        self.assertTrue(self.edit()["ok"])
        between = [t for t in CountingLSP.calls if self.checked_at[0] < t <= self.checked_at[1]]
        self.assertEqual(len(between), 1)  # the warm-up's, none from the second write's check
        self.assertEqual(len([t for t in CountingLSP.calls if t <= self.checked_at[1]]), before)  # the second check was warm

    def test_a_write_during_the_warm_up_waits_for_it(self):
        CountingLSP.delay = 1.0  # long, so a slow machine can't finish the warm-up before the second write asks
        self.assertTrue(self.edit()["ok"])
        self.assertTrue(wait_for(lambda: any(t > self.checked_at[0] for t in CountingLSP.calls)))  # the warm-up is asking
        asked = max(CountingLSP.calls)
        self.assertTrue(self.edit()["ok"])
        self.assertGreaterEqual(self.checked_at[1], asked + CountingLSP.delay - 0.01)  # its check waited for the warm-up's answer
        between = [t for t in CountingLSP.calls if self.checked_at[0] < t <= self.checked_at[1]]
        self.assertEqual(len(between), 1)

    def test_the_warm_up_runs_during_the_reload_not_after_it(self):
        CountingLSP.delay = 0.2
        self.reload_s = 0.5
        t0 = time.time()
        self.assertTrue(self.edit()["ok"])
        answered = time.time()
        self.assertGreaterEqual(answered - t0, 0.5)
        self.assertTrue(self.warmed(1))
        done = next(k for ev, k in self.logged if ev == "rows_warm")
        self.assertTrue(done["ok"])
        warm_calls = [t for t in CountingLSP.calls if t > self.checked_at[0]]
        self.assertTrue(warm_calls and warm_calls[0] < answered - 0.2)  # it asked while the reload ran

    def test_every_place_a_write_lands_starts_the_warm_up(self):
        # Slice 11: one write, in `landing.py`, calls the change's `on_written` once the file holds it; every change the
        # panel's checks build (a value, an insert or a reset, a metric) passes `self.written(data)` as that.
        landing_src = Path(edits_mod.__file__).with_name("landing.py").read_text()
        sites = [m.start() for m in re.finditer(r"writtenAt=round\(t_written", landing_src)]
        self.assertEqual(len(sites), 1)
        self.assertIn("change.on_written()", landing_src[sites[0]:sites[0] + 400])
        src = Path(edits_mod.__file__).read_text()
        built = [m.start() for m in re.finditer(r"return (?:Change\.(?:value|metric)|make)\(", src)]
        self.assertEqual(len(built), 3)
        for at in built:
            self.assertIn("on_written=lambda: self.written(data)", src[at:at + 500])

    def test_a_refused_write_warms_nothing(self):
        self.e._edit = lambda data, t: {"ok": False, "line": "Didn't write: stale"}
        self.edit()
        time.sleep(0.2)
        self.assertFalse([ev for ev, _ in self.logged if ev == "rows_warm"])

    def test_the_warm_up_is_logged_with_its_time(self):
        self.edit()
        self.assertTrue(self.warmed(1))
        _, k = next(x for x in self.logged if x[0] == "rows_warm")
        self.assertEqual((k["file"], k["ok"]), (REL, True))
        self.assertIsInstance(k["ms"], int)


if __name__ == "__main__":
    unittest.main()
