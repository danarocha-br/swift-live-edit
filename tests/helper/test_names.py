"""Plan 4 step 13: the names LSP's state on an app with no local package (Maccy), without starting SourceKit-LSP."""
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import names


class FakeLSP:
    def __init__(self, root, log):
        self.answer = None

    def request(self, method, params, timeout=30):
        return {"result": self.answer}

    def notify(self, method, params):
        pass


def settled(n: names.Names) -> str:
    for _ in range(100):
        if n.state != "starting":
            return n.state
        time.sleep(0.02)
    return n.state


class NamesStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.file = self.root / "App" / "V.swift"
        self.file.parent.mkdir()
        self.file.write_text("Text(\"a\").foregroundStyle(.gray)\n")
        self.orig, names.LSP = names.LSP, FakeLSP

    def tearDown(self):
        names.LSP = self.orig
        self.tmp.cleanup()

    def test_no_package_is_ready_once_started_and_an_unplaced_name_gets_the_fixed_line(self):
        n = names.Names(self.root, self.root / "log", warm=False)
        self.assertEqual(settled(n), "ready")
        c = n.classify(str(self.file), 1, 28, "gray")
        self.assertEqual((c["kind"], c["reason"]), ("unknown", names.APP_TARGET_LINE))

    def test_a_package_app_with_no_probe_stays_failed_not_warming(self):
        """The race: the state set after the LSP thread started was overwritten by its own "warming"."""
        n = names.Names(self.root, self.root / "log", failed="no cross-module name to warm with")
        self.assertEqual(settled(n), "failed: no cross-module name to warm with")
        c = n.classify(str(self.file), 1, 28, "gray")
        self.assertEqual(c["reason"], names.APP_TARGET_LINE)
        self.assertNotIn("warming", c)

    def test_with_a_probe_it_warms_first(self):
        n = names.Names(self.root, self.root / "log")
        self.assertEqual(settled(n), "warming")
        self.assertTrue(n.classify(str(self.file), 1, 28, "gray")["warming"])

    def test_a_stale_answer_is_not_cached(self):
        n = names.Names(self.root, self.root / "log", warm=False)
        settled(n)
        n.lsp.answer = {"uri": names.uri(str(self.file)), "range": {"start": {"line": 0, "character": 0}}}
        self.file.write_text("let other = 1\nText(\"a\").foregroundStyle(.gray)\n")
        c = n.classify(str(self.file), 2, 28, "gray")
        self.assertTrue(c["stale"])
        n.lsp.answer = {"uri": names.uri(str(self.file)), "range": {"start": {"line": 1, "character": 0}}}
        self.assertEqual(n.classify(str(self.file), 2, 28, "gray")["kind"], "app")  # asked again, not the cached stale one


class RetryWarmTests(unittest.TestCase):
    """Step 14 finding: started before the copy's gen-state existed, the LSP stayed failed for the helper's life."""

    def setUp(self):
        from types import SimpleNamespace
        from helper import edits
        self.edits_mod = edits
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "gen").mkdir()
        self.ctx = SimpleNamespace(worktree=root / "wt", wt=root, gen_state=root / "gen",
                                   facts=SimpleNamespace(packages=[]))
        self.saved = (edits.Ledger, edits.warm_probe, names.LSP)
        self.src = root / "A.swift"
        self.src.write_text("let a = Space.s4\n")
        names.LSP = FakeLSP
        self.probe = None
        edits.warm_probe = lambda ctx: self.probe
        self.e = edits.Edits(SimpleNamespace(paths=None))
        self.ctx.facts.packages = ["Packages/Kit"]
        edits.Ledger = lambda paths: SimpleNamespace(has=lambda p: True, record=lambda *a: None, remember=lambda *a: False)

    def tearDown(self):
        self.edits_mod.Ledger, self.edits_mod.warm_probe, names.LSP = self.saved
        self.tmp.cleanup()

    def test_a_probe_that_turns_up_later_warms_the_same_lsp(self):
        n = self.e.ensure_names(self.ctx)
        self.assertEqual(settled(n), f"failed: {self.edits_mod.NO_PROBE}")
        self.probe = (str(self.src), 1, 15)
        self.assertIs(self.e.ensure_names(self.ctx), n)
        self.assertEqual(n.state, f"failed: {self.edits_mod.NO_PROBE}")  # gen-state unchanged: not looked at again
        (self.ctx.gen_state / "gen-state.json").write_text("{}")
        n.lsp.answer = [{"uri": self.src.as_uri(), "range": {"start": {"line": 0, "character": 0}}}]
        self.assertIs(self.e.ensure_names(self.ctx), n)
        for _ in range(100):
            if n.state == "ready":
                break
            time.sleep(0.02)
        self.assertEqual(n.state, "ready")


class WarmProbeTests(unittest.TestCase):
    """Slice 7 step 1: Tidepool's `Billing/StatusLine.swift` (30 Nov) made the probe `Line.self`, a file-local `Line` in a
    file that doesn't import DesignSystem, so the LSP never answered and stayed warming from 1 Dec on."""

    def setUp(self):
        import json
        from types import SimpleNamespace
        from helper import edits
        self.warm_probe = edits.warm_probe
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        gen = root / "gen"
        gen.mkdir()
        (gen / "gen-state.json").write_text(json.dumps(
            {"runtime": {"folder": "ds/Sources/DesignSystem/LiveEditRuntime", "module": "DesignSystem"}}))
        (gen / "options.json").write_text(json.dumps({"scanInclude": ["kit/**"]}))
        self.wt = root / "wt"
        ds = self.wt / "ds/Sources/DesignSystem"
        (ds / "LiveEditRuntime").mkdir(parents=True)
        (ds / "Tokens.swift").write_text("public enum Space { public static let s4 = 16.0 }\npublic struct Line {}\n")
        self.src = self.wt / "kit/Sources"
        self.src.mkdir(parents=True)
        self.ctx = SimpleNamespace(worktree=self.wt, gen_state=gen)

    def tearDown(self):
        self.tmp.cleanup()

    def test_skips_a_file_that_does_not_import_the_module_and_dot_self(self):
        (self.src / "AStatusLine.swift").write_text("import Core\nlet x = try decode(Line.self, from: d)\n")
        (self.src / "BView.swift").write_text("import SwiftUI\nimport DesignSystem\nlet a = (Line.self, Space.s4)\n")
        path, line, col = self.warm_probe(self.ctx)
        self.assertEqual((Path(path).name, line, col), ("BView.swift", 3, 27))

    def test_no_importing_file_means_no_probe(self):
        (self.src / "A.swift").write_text("import Core\nlet a = Space.s4\n")
        self.assertIsNone(self.warm_probe(self.ctx))


if __name__ == "__main__":
    unittest.main()
