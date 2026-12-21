"""Slice 7 step 2: the helper's syntax index, on the real generator (`live-edit-gen index`); SourceKit-LSP is a fake."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import index as index_mod

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"

KIT = """import SwiftUI

extension View {
    public func typeStyle(_ size: CGFloat, weight: Font.Weight = .regular, lineHeight: CGFloat) -> some View {
        font(.system(size: size, weight: weight)).lineSpacing(lineHeight - size)
    }
}

public struct CompactButtonStyle: ButtonStyle {
    public func makeBody(configuration: Configuration) -> some View {
        configuration.label.padding(SheetMetrics.inset)
    }
}

public enum SheetMetrics {
    public static let inset: CGFloat = 14
}

extension EnvironmentValues {
    @Entry public var contentMargin: CGFloat = Space.gutter
}
"""

APP = """import SwiftUI

struct Shell: View {
    var body: some View {
        Button("New") {}
            .buttonStyle(CompactButtonStyle())
            .typeStyle(13, weight: .semibold, lineHeight: 16)
            .environment(\\.contentMargin, 12)
    }
}
"""


class FakeNames:
    state = "ready"

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def references(self, path, line, col):
        self.asked.append((Path(path).name, line, col))
        return self.answer


class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(GEN.parents[2])], check=True, capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "repo"
        (self.root / "Kit/Sources").mkdir(parents=True)
        (self.root / "App").mkdir()
        (self.root / "Kit/Tests/KitTests").mkdir(parents=True)
        (self.root / "Kit/Sources/Kit.swift").write_text(KIT)
        (self.root / "App/Shell.swift").write_text(APP)
        (self.root / "Kit/Tests/KitTests/T.swift").write_text(APP)
        subprocess.run(["/usr/bin/git", "-C", str(self.root), "init", "-q"], check=True)
        self.state = base / "state"
        self.events = []
        self.runs = 0

        def gen():
            self.runs += 1
            return GEN

        self.idx = index_mod.Index(gen, self.root, self.state, log=lambda event, **kw: self.events.append((event, kw)))

    def tearDown(self):
        self.tmp.cleanup()

    def test_uses_across_the_tree_test_files_left_out(self):
        self.idx.refresh()
        u = self.idx.uses("typeStyle")
        self.assertEqual((u["kind"], u["decl"], u["count"], u["font"]), ("modifier", "Kit/Sources/Kit.swift:4", 1, True))
        self.assertEqual(u["uses"], ["App/Shell.swift:7:14"])
        g = self.idx.uses("contentMargin")
        self.assertEqual((g["defaultValue"], g["setters"]), ("Space.gutter", ["App/Shell.swift:8:14"]))
        self.assertIsNone(self.idx.uses("nothing"))

    def test_cached_by_mtime_and_run_again_when_a_file_changes_or_is_added(self):
        self.idx.refresh()
        self.assertEqual(self.runs, 1)
        again = index_mod.Index(lambda: GEN, self.root, self.state)
        again.refresh()
        self.assertTrue(again.last["cached"])
        self.assertEqual(again.uses("typeStyle")["count"], 1)
        shell = self.root / "App/Shell.swift"
        shell.write_text(APP.replace(".typeStyle(13", ".typeStyle(14").replace("    }\n}\n", "    }\n    var other: some View { Text(\"a\").typeStyle(9, lineHeight: 12) }\n}\n"))
        os.utime(shell, ns=(time.time_ns(), time.time_ns() + 10**9))
        self.idx.refresh()
        self.assertEqual(self.runs, 2)
        self.assertEqual(self.idx.uses("typeStyle")["count"], 2)
        (self.root / "App/More.swift").write_text("let p = SheetMetrics.inset\n")
        self.idx.refresh()
        self.assertEqual(self.runs, 3)
        self.assertEqual(self.idx.uses("SheetMetrics.inset")["count"], 2)

    def test_origin_candidates_inside_a_style_and_on_a_call_site(self):
        self.idx.refresh()
        inside = self.idx.origin_candidates("Kit/Sources/Kit.swift", 11)
        self.assertEqual([(c["what"], c["name"]) for c in inside["inside"]], [("buttonStyle", "CompactButtonStyle")])
        self.assertEqual([u["name"] for u in inside["used"]], ["SheetMetrics.inset"])
        site = self.idx.origin_candidates("App/Shell.swift", 5, 8)
        self.assertEqual([(c["what"], c["name"]) for c in site["inside"]], [("component", "Shell")])
        self.assertEqual([(u["name"], u["kind"]) for u in site["used"]],
                         [("CompactButtonStyle", "buttonStyle"), ("typeStyle", "modifier"), ("contentMargin", "envKey")])
        self.assertTrue(site["used"][1]["font"])

    def test_confirm_asks_the_lsp_at_the_declaration_and_logs_a_disagreement(self):
        self.idx.refresh()
        names = FakeNames([{"path": "x", "line": 1}])
        self.assertEqual(self.idx.confirm("typeStyle", names), {"name": "typeStyle", "count": 1, "lsp": 1})
        self.assertEqual(names.asked, [("Kit.swift", 4, 17)])
        self.assertFalse([e for e in self.events if e[0] == "index-disagrees"])
        names.answer = []  # the LSP lists no app uses of a package name (#5)
        self.assertEqual(self.idx.confirm("typeStyle", names)["count"], 1)
        self.assertIn(("index-disagrees", {"name": "typeStyle", "syntax": 1, "lsp": 0}), self.events)
        names.state = "warming"
        self.assertNotIn("lsp", self.idx.confirm("typeStyle", names))

    def test_a_failed_run_keeps_the_last_index(self):
        self.idx.refresh()
        bad = index_mod.Index(lambda: Path("/usr/bin/false"), self.root, self.state, log=lambda e, **kw: self.events.append((e, kw)))
        (self.root / "App/Shell.swift").write_text(APP + "\n")
        os.utime(self.root / "App/Shell.swift", ns=(time.time_ns(), time.time_ns() + 10**9))
        out = bad.refresh()
        self.assertFalse(out["ok"])
        self.assertTrue(any(e[0] == "index-failed" for e in self.events))
        self.assertTrue(json.loads((self.state / "index.json").read_text())["report"]["ok"])


if __name__ == "__main__":
    unittest.main()
