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
        n = names.Names(self.root, self.root / "log", failed="no name to warm with")
        self.assertEqual(settled(n), "failed: no name to warm with")
        c = n.classify(str(self.file), 1, 28, "gray")
        self.assertEqual(c["reason"], names.APP_TARGET_LINE)
        self.assertNotIn("warming", c)

    def test_with_a_probe_it_warms_first(self):
        n = names.Names(self.root, self.root / "log")
        self.assertEqual(settled(n), "warming")
        self.assertTrue(n.classify(str(self.file), 1, 28, "gray")["warming"])

    def test_a_name_of_its_own_module_is_warm_once_the_index_lists_it(self):
        """The definition of a same-module name answers before the index has the package: "used 0 times" for a while."""
        answers = {"textDocument/definition": [{"uri": self.file.as_uri(), "range": {"start": {"line": 0, "character": 0}}}],
                   "textDocument/references": []}
        n = names.Names(self.root, self.root / "log")
        settled(n)
        n.lsp.request = lambda method, params, timeout=30: {"result": answers[method]}
        n.warm_with(str(self.file), 1, 28, True)
        time.sleep(0.3)
        self.assertEqual(n.state, "warming")
        answers["textDocument/references"] = answers["textDocument/definition"]
        for _ in range(150):
            if n.state == "ready":
                break
            time.sleep(0.02)
        self.assertEqual(n.state, "ready")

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

    def test_no_importing_file_and_no_use_in_the_module_means_no_probe(self):
        (self.src / "A.swift").write_text("import Core\nlet a = Space.s4\n")
        self.assertIsNone(self.warm_probe(self.ctx))

    def one_package(self, **files: str):
        """The probe on an app whose one local package is `ds`, `UI_View="..."` being `ds/Sources/UI/View.swift`."""
        import json
        (self.ctx.gen_state / "options.json").write_text(json.dumps({"packages": ["ds/Sources/**"]}))
        for name, text in files.items():
            f = self.wt / "ds/Sources" / (name.replace("_", "/") + ".swift")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
        found = self.warm_probe(self.ctx)
        if not found:
            return None
        path, line, col, await_index = found
        self.assertTrue(await_index)
        return str(Path(path).relative_to(self.wt / "ds/Sources")), line, col

    def test_one_package_asks_from_another_file_of_the_module(self):
        """One local package of one module: no other module imports it, so every name was read-only in the panel."""
        line = 'struct Badge { let pad = ("é Space.s4", Space.s4) } // Space.s4'
        self.assertEqual(self.one_package(DesignSystem_Badge="import SwiftUI\n" + line + "\n"),
                         ("DesignSystem/Badge.swift", 2, len(line.split("s4) }")[0].encode()) + 1))

    def test_one_package_asks_across_its_own_targets(self):
        """`UI` imports `Tokens`, and only the app imports `UI`."""
        found = self.one_package(DesignSystem_Tokens="",  # the runtime's own module declares no type
                                 Tokens_Gap="public nonisolated enum Gap { public static let m = 8 }\n",
                                 UI_Card="import Tokens\nlet pad = Gap.m\n")
        self.assertEqual(found, ("UI/Card.swift", 2, 15))

    def test_one_package_asks_for_a_member_of_an_extension_a_case_and_a_nested_type(self):
        for declaring, use in (("extension Color {\n    static let brand = Color.red\n}\n", "Color.brand"),
                               ("enum Kind {\n    case a, b\n}\n", "Kind.b"),
                               ("enum Theme {\n    enum Spacing { static let m = 8 }\n}\n", "Theme.Spacing.m")):
            with self.subTest(use):
                found = self.one_package(DesignSystem_Declared=declaring, DesignSystem_Uses=f"let x = {use}\n")
                self.assertEqual(found, ("DesignSystem/Uses.swift", 1, len("let x = " + use.rsplit(".", 1)[0] + ".") + 1))

    def test_a_name_that_might_never_answer_is_passed_over(self):
        self.assertIsNone(self.one_package(
            DesignSystem_Kinds="enum Kind: CaseIterable { case a }\nlet same = Kind.a\n",  # the declaring file
            DesignSystem_Uses='let all = Kind.allCases\nlet s = "Kind.a"\n// Kind.a\nlet t = Other.Kind.a\n'
                              '/*\n Kind.a\n*/\nlet m = """\n  Kind.a\n  """\nlet r = #"say "Kind.a" now"#\n'
                              "#if os(iOS)\nlet p = Kind.a\n#endif\n",
            DesignSystem_Own="private enum Kind { static let a = 1 }\nlet o = Kind.a\n",
            Other_Unimported="let u = Kind.a\n"))

    def test_the_apps_own_files_are_never_asked(self):
        """A runtime in the app target, beside a package of tokens only: SourceKit-LSP places no name of the app's own."""
        self.assertIsNone(self.one_package(DesignSystem_Gap="public enum Gap { public static let m = 8 }\n"))
        app = self.wt / "App/Sources"
        app.mkdir(parents=True)
        (app / "V.swift").write_text("import DesignSystem\nlet p = Gap.m\n")
        self.assertIsNone(self.one_package())


if __name__ == "__main__":
    unittest.main()
