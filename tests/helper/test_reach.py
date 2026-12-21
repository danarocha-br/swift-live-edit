"""Plan 5 step 15 (U3 in part): N, the places in code that call a component, previews apart, and H6's scope line.
SourceKit-LSP is a fake that answers `references` like the real one (every line naming the type, declaration left out);
the 10 hand-counted names of spec 5.4 on the trial are the step's own check, on the Mac."""
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import reach

CARD = """import SwiftUI

struct Card: View {
    let title: String
    var body: some View { Text(title) }
}

extension Card {
    static let empty = Card(title: "")
}

#Preview {
    Card(title: "Preview")
}
"""
TODAY = """struct InboxView: View {
    let cards: [Card.Model]
    var body: some View {
        VStack {
            Card(title: "Today")
            Card<Never> (title: "Generic")
            Card { Text("trailing") }
            let type: Card.Type = Card.self
            MyCard(title: "not ours")
        }
    }
}

struct InboxView_Previews: PreviewProvider {
    static var previews: some View {
        VStack {
            Card(title: "old-style preview")
        }
    }
}
"""
STORY = "struct CardStory: View {\n    var body: some View { Card(title: \"story\") }\n}\n"


class FakeNames:
    def __init__(self, root: Path, state="ready"):
        self.state = state
        self.root = root
        self.asked = []

    def references(self, path, line, col):
        self.asked.append((Path(path).name, line, col))
        out = []
        for f in sorted(self.root.rglob("*.swift")):
            for i, text in enumerate(f.read_text().split("\n")):
                if "Card" in text and not (f.name == "Card.swift" and i == 2):
                    out.append({"path": str(f), "line": i + 1})
        return out


class ReachTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Card.swift").write_text(CARD)
        (self.root / "InboxView.swift").write_text(TODAY)
        (self.root / "catalog").mkdir()
        (self.root / "catalog" / "CardStory.swift").write_text(STORY)

    def tearDown(self):
        self.tmp.cleanup()

    def test_calls_only_with_previews_and_stories_apart(self):
        names = FakeNames(self.root)
        out = reach.places(names, self.root, "Card.swift", "Card")
        self.assertEqual(out["state"], "ready")
        self.assertEqual(names.asked, [("Card.swift", 3, 8)])  # the name in `struct Card`
        self.assertEqual([(p["path"], p["line"]) for p in out["places"]],
                         [("Card.swift", 9), ("InboxView.swift", 5), ("InboxView.swift", 6), ("InboxView.swift", 7)])
        self.assertEqual([(p["path"], p["line"]) for p in out["previewPlaces"]],
                         [("Card.swift", 13), ("InboxView.swift", 17), ("catalog/CardStory.swift", 2)])
        self.assertEqual((out["n"], out["previews"]), (4, 3))
        self.assertEqual(reach.scope_line(out["n"], previews=out["previews"]),
                         "Used in 4 places in code (+ 3 previews)")

    def test_calls_from_another_package_come_from_the_source(self):
        """Step 15's check (23 Nov 2026): the references left out every call from another package's index."""
        kit = self.root / "kit"
        kit.mkdir()
        (kit / "Home.swift").write_text("struct Home: View {\n    var body: some View { Card(title: \"kit\") }\n"
                                        "    var tile: Card { Card(title: \"x\") }\n}\n")
        names = FakeNames(self.root)
        inner = names.references
        names.references = lambda *a: [r for r in inner(*a) if "/kit/" not in r["path"]]
        out = reach.places(names, self.root, "Card.swift", "Card")
        kit_places = [(p["path"], p["line"], p["via"]) for p in out["places"] if p["path"].startswith("kit/")]
        self.assertEqual(kit_places, [("kit/Home.swift", 2, "source"), ("kit/Home.swift", 3, "source")])
        self.assertEqual(out["n"], 6)

    def test_a_name_declared_twice_needs_the_definition(self):
        other = self.root / "other"
        other.mkdir()
        (other / "Card.swift").write_text("struct Card: View {\n    var body: some View { EmptyView() }\n}\n")
        (other / "Use.swift").write_text("struct Use: View {\n    var body: some View { Card() }\n}\n")
        names = FakeNames(self.root)
        names.references = lambda *a: []
        mine = str(self.root / "Card.swift")
        names.definition = lambda path, line, col: [{"uri": "file://" + (str(other / "Card.swift") if "/other/" in path else mine)}]
        out = reach.places(names, self.root, "Card.swift", "Card")
        self.assertEqual(sorted({p["path"] for p in out["places"]}), ["Card.swift", "InboxView.swift"])
        self.assertTrue(all(p["via"] == "definition" for p in out["places"]))

    def test_is_call(self):
        self.assertTrue(reach.is_call('Card(title: "x")', "Card"))
        self.assertTrue(reach.is_call("Card<Text>(title: x)", "Card"))
        self.assertTrue(reach.is_call("Card { Text(x) }", "Card"))
        self.assertFalse(reach.is_call("let c: Card = make()", "Card"))
        self.assertFalse(reach.is_call("extension Card {", "Card"))
        self.assertFalse(reach.is_call("struct Card: View {", "Card"))
        self.assertFalse(reach.is_call("MyCard(title: x)", "Card"))
        self.assertFalse(reach.is_call("DS.Cards(title: x)", "Card"))
        self.assertFalse(reach.is_call("private var primaryTile: Card {", "Card"))  # step 15's check, the trial
        self.assertFalse(reach.is_call("func tile(for x: Int) -> Card {", "Card"))
        self.assertTrue(reach.is_call("if let icon { Card(icon) }", "Card"))
        self.assertTrue(reach.is_call("Wrapper(content: Card { Text(x) })", "Card"))

    def test_warming_and_no_build_server(self):
        self.assertEqual(reach.places(FakeNames(self.root, "warming"), self.root, "Card.swift", "Card"),
                         {"state": "warming", "text": reach.COUNTING})
        out = reach.places(FakeNames(self.root, "failed: no build server"), self.root, "Card.swift", "Card")
        self.assertEqual(out, {"state": "failed", "reason": reach.CANT_COUNT})

    def test_references_that_cant_answer_leave_n_out(self):
        names = FakeNames(self.root)
        names.references = lambda *a: None
        out = reach.places(names, self.root, "Card.swift", "Card")
        self.assertEqual(out["reason"], reach.CANT_COUNT)

    def test_no_declaration_in_the_file(self):
        out = reach.places(FakeNames(self.root), self.root, "InboxView.swift", "Card")
        self.assertEqual(out["reason"], reach.NO_TYPE)

    def test_scope_line_drafts(self):
        self.assertEqual(reach.scope_line(1), "Used in 1 place in code")
        self.assertEqual(reach.scope_line(12, 3, 1), "Used in 12 places in code, 3 on screen, 1 behind other views")
        self.assertEqual(reach.scope_line(None, 3, 0, reason=reach.CANT_COUNT),
                         "3 on screen, 0 behind other views · " + reach.CANT_COUNT)
        self.assertEqual(reach.scope_line(None, reason=reach.CANT_COUNT), reach.CANT_COUNT)

    def test_type_of(self):
        self.assertEqual(reach.type_of("InboxView.body"), "InboxView")
        self.assertEqual(reach.type_of("Outer.Card.body"), "Card")
        self.assertIsNone(reach.type_of("body"))
        self.assertIsNone(reach.type_of(None))


if __name__ == "__main__":
    unittest.main()


class OnScreenTests(unittest.TestCase):
    """Plan 5 step 16 (U4, U5 in part): M and K beside N, the "single row" line, and M and K left out while a change waits
    to reload. The runtime's copy count itself (hidden, clipped, covered) is the step's check on the Mac."""

    def edits(self, reply, status=None):
        from types import SimpleNamespace  # noqa: PLC0415
        st = {"waiting": [], "held": [], "after": [], "applying": None, "panelsWaiting": 0, **(status or {})}
        asked = []

        def ask(cmd, args=None, timeout=2.0):
            asked.append((cmd, args))
            return reply
        fake = SimpleNamespace(queue=SimpleNamespace(status=lambda: st), h=SimpleNamespace(ask_app=ask))
        return fake, asked

    def test_m_and_k_from_the_runtime(self):
        from helper.edits import Edits  # noqa: PLC0415
        fake, asked = self.edits({"ok": True, "m": 5, "k": 1, "hidden": 2, "clipped": 3, "rects": [[0, 0, 1, 1]]})
        s = Edits.on_screen(fake, "M/F.swift:3:5")
        self.assertEqual(asked, [("insp copies", {"key": "M/F.swift:3:5"})])
        self.assertEqual((s["m"], s["k"], s["hidden"], s["clipped"]), (5, 1, 2, 3))
        self.assertEqual(reach.full_line({"state": "ready", "n": 1, "previews": 2}, s),
                         "Used in 1 place in code (+ 2 previews), 5 on screen, 1 behind other views")

    def test_left_out_while_a_change_waits_or_the_app_is_away(self):
        from helper.edits import Edits  # noqa: PLC0415
        for status in ({"waiting": ["a.swift"]}, {"held": ["a.swift"]}, {"applying": {"rel": "a.swift"}},
                       {"panelsWaiting": 1}):
            fake, asked = self.edits({"ok": True, "m": 1, "k": 0}, status)
            self.assertIsNone(Edits.on_screen(fake, "k"))
            self.assertEqual(asked, [])
        fake, _ = self.edits({"ok": False, "error": "app not connected"})
        self.assertIsNone(Edits.on_screen(fake, "k"))
        self.assertEqual(reach.full_line({"state": "ready", "n": 3, "previews": 0}, None), "Used in 3 places in code")

    def test_lines_while_warming_and_without_n(self):
        s = {"m": 2, "k": 0}
        self.assertEqual(reach.full_line({"state": "warming"}, s), f"{reach.COUNTING} · 2 on screen, 0 behind other views")
        self.assertEqual(reach.full_line({"state": "warming"}, None), reach.COUNTING)
        self.assertEqual(reach.full_line({"state": "failed", "reason": reach.CANT_COUNT}, s),
                         f"2 on screen, 0 behind other views · {reach.CANT_COUNT}")

    def test_single_row(self):
        self.assertTrue(reach.single_row(1, 12))  # one call inside a ForEach
        self.assertTrue(reach.single_row(0, 2))
        self.assertFalse(reach.single_row(3, 3))
        self.assertFalse(reach.single_row(1, 1))
        self.assertFalse(reach.single_row(None, 9))
        self.assertFalse(reach.single_row(2, None))
