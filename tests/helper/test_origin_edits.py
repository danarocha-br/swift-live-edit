"""Slice 7 step 8: origin edits and overrides. A row whose value is set inside the selection (its component's body, its
style) writes there; one read through an environment key is overridden with `.environment(\\.key, value)` where it takes
effect; an unset row of a control goes into its style's body; ⋯ offers the other place. The fixtures are read and written
by the real generator (`live-edit-gen splice`), so each test is the round trip: offer → edit → file text."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import fields as fields_mod
from helper import inserts, origin_edits, origins
from helper.landing import Change
from tests.helper.landing_support import write_through, writing_landing

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"
COMP = "ds/FilterChoice.swift"
STYLE = "ds/CompactButtonStyle.swift"
KEY = "ds/ContentGutter.swift"
PAGE = "app/Page.swift"
TAB = "app/Tab.swift"

COMP_SWIFT = """import SwiftUI

enum InsetMetrics {
    static let inset: CGFloat = 2
}

public struct FilterChoice: View {
    @Environment(\\.contentMargin) private var gutter
    public var body: some View {
        HStack(spacing: 0) {
            Text("Day")
        }
        .padding(.vertical, InsetMetrics.inset)
        .padding(.horizontal, gutter)
    }
}
"""
STYLE_SWIFT = """import SwiftUI

public struct CompactButtonStyle: ButtonStyle {
    public enum Size: Sendable {
        case regular
        case small
    }

    private let size: Size

    public func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body)
            .padding(.horizontal, 8)
    }
}
"""
KEY_SWIFT = """import SwiftUI

extension EnvironmentValues {
    /// The margin between a screen's content and its window's edge.
    @Entry public var contentMargin: CGFloat = Space.gutter
}
"""
PAGE_SWIFT = """import SwiftUI

struct Page: View {
    @Environment(\\.contentMargin) private var gutter
    var body: some View {
        VStack {
            FilterChoice()
            Button("Go") {}.buttonStyle(CompactButtonStyle())
        }
        .padding(.horizontal, gutter)
    }
}
"""
TAB_SWIFT = """import SwiftUI

struct Tab: View {
    var body: some View {
        Page()
            .frame(width: 300)
    }
}
"""
REPORT = {
    "names": {
        "FilterChoice": {"kind": "component", "decl": f"{COMP}:7", "count": 9},
        "Page": {"kind": "component", "decl": f"{PAGE}:3", "count": 1},
        "CompactButtonStyle": {"kind": "buttonStyle", "decl": f"{STYLE}:3", "count": 5},
        "InsetMetrics.inset": {"kind": "metric", "decl": f"{COMP}:4", "count": 3},
        "contentMargin": {"kind": "envKey", "decl": f"{KEY}:5", "count": 16, "defaultValue": "Space.gutter"},
    },
    "files": {
        COMP: {"components": [{"name": "FilterChoice", "line": 7, "body": [9, 15], "end": 16}],
               "metrics": [{"type": "InsetMetrics", "name": "inset", "line": 4, "kind": "literal", "value": "2"}],
               "envReaders": [{"key": "contentMargin", "line": 8, "column": 5, "variable": "gutter"}]},
        PAGE: {"components": [{"name": "Page", "line": 3, "body": [5, 11], "end": 12}],
               "envReaders": [{"key": "contentMargin", "line": 4, "column": 5, "variable": "gutter"}]},
        STYLE: {"buttonStyles": [{"name": "CompactButtonStyle", "line": 3, "makeBody": [11, 15]}]},
        "ds/SheetMetrics.swift": {"metrics": [{"type": "SheetMetrics", "name": "gutter", "line": 4, "kind": "member",
                                               "value": "Space.m"},
                                              {"type": "ButtonMetrics", "name": "disabledOpacity", "line": 5,
                                               "kind": "literal", "value": "0.4"}]},
    },
}
MANIFEST = {
    "M/FilterChoice.swift:10:9": {"path": COMP, "line": 10, "column": 9, "name": "HStack"},
    "M/Page.swift:6:9": {"path": PAGE, "line": 6, "column": 9, "name": "VStack"},
    "M/Page.swift:7:13": {"path": PAGE, "line": 7, "column": 13, "name": "FilterChoice"},
    "M/Page.swift:8:13": {"path": PAGE, "line": 8, "column": 13, "name": "Button"},
    "M/Tab.swift:5:9": {"path": TAB, "line": 5, "column": 9, "name": "Page"},
}
DEFAULT = {"contentMargin": {"key": "contentMargin", "text": "16", "setAt": "default", "where": "above"},
           **{k: {"setAt": "default"} for k in ("controlSize", "font", "foreground", "lineSpacing", "multilineTextAlignment")}}


class FakeIndex:
    def __init__(self, report):
        self.report = report

    def origin_candidates(self, rel, line, end_line=None):
        f = self.report["files"].get(rel, {})
        inside, used = [], []
        for c in f.get("components", []):
            if c["body"][0] <= line <= c["body"][1]:
                inside.append({"what": "component", "name": c["name"], "range": c["body"], "decl": f"{rel}:{c['line']}"})
        for s in f.get("buttonStyles", []):
            if s["makeBody"][0] <= line <= s["makeBody"][1]:
                inside.append({"what": "buttonStyle", "name": s["name"], "range": s["makeBody"]})
        if rel == PAGE and line <= 8 <= (end_line or line):
            used.append({"kind": "buttonStyle", "name": "CompactButtonStyle", "decl": f"{STYLE}:3"})
        return {"inside": inside, "used": used}


class FakeCx:
    def __init__(self):
        self.token_types = [{"name": "Space", "family": "spacing", "values": {"s": 8, "m": 12, "gutter": 16}}]
        self.colours = []

    def types_of(self, family):
        return [t for t in self.token_types if t["family"] == family]

    def token_values(self, family):
        return sorted((v, f"{t['name']}.{n}") for t in self.types_of(family) for n, v in t["values"].items())


@unittest.skipUnless(Path("/usr/bin/swift").exists(), "needs the Swift toolchain")
class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(GEN.parents[2])], check=True, capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for rel, text in {COMP: COMP_SWIFT, STYLE: STYLE_SWIFT, KEY: KEY_SWIFT, PAGE: PAGE_SWIFT, TAB: TAB_SWIFT}.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text)
        self.cx = FakeCx()

    def tearDown(self):
        self.tmp.cleanup()

    def gen(self, *args):
        r = subprocess.run([str(GEN), "splice", *args], capture_output=True, text=True)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def fields_at(self, rel, line, column):
        return self.gen("fields", "clean", str(self.root / rel), f"{line}:{column}")

    def rows_at(self, rel, line, column):
        """Today's rows as `Edits.rows_for` draws them, as far as an origin edit reads them: one per leaf; a `*Metrics`
        constant is its declaration's row (slice 6), found by its leaf."""
        rep = self.fields_at(rel, line, column)
        out = []
        for lf in rep.get("leaves") or []:
            m = next((m for f in REPORT["files"].values() for m in f.get("metrics") or []
                      if f"{m['type']}.{m['name']}" == lf["text"]), None)
            if m:
                drel = next(r for r, f in REPORT["files"].items() if m in (f.get("metrics") or []))
                out.append({"field": f"={drel}:{m['line']}:{m['name']}", "leaf": lf["id"], "kind": "metric",
                            "metric": {"name": lf["text"]}, "old": m["value"], "control": "number", "family": "spacing",
                            "label": "Padding", "readOnly": False})
            else:
                out.append({"field": lf["id"], "old": lf["text"], "control": "number", "label": lf.get("modifier"),
                            "readOnly": False})
        return out

    def offer(self, rel, line, column, env=DEFAULT, above=None, report=REPORT, under=None):
        rep = self.fields_at(rel, line, column)
        self.assertTrue(rep.get("ok"), rep)
        src = origins.Sources(rel=rel, line=line, column=column, key=f"M/{Path(rel).name}:{line}:{column}",
                              name=rep["name"], leaves=rep["leaves"], root=self.root, index=FakeIndex(report),
                              leaves_at=lambda r, ln, c: (self.fields_at(r, ln, c) or {}).get("leaves"),
                              manifest=MANIFEST, env=env, chain=rep["chain"], above=above, under=under,
                              fields_at=self.fields_at)
        answer = inserts.offer(src, origins.props(src), rep["chain"], self.cx)
        answer = origin_edits.offer(src, answer, self.cx, self.rows_at)
        return answer, {p["prop"]: p for p in answer["props"]}

    def apply(self, edit, value):
        """A leaf edit where the row says (`at`), as `Edits.edit`'s checks pass it on, landed (`landing.py`)."""
        at = edit["at"]
        return write_through(writing_landing(self.root, GEN), Change.value(
            at["path"], f"{at['line']}:{at['column']}", edit["field"].lstrip("~"), edit["old"], value,
            {"field": edit["field"]}))

    def insert(self, edit, value, sel):
        """An insert where the row says, as `Edits.edit`'s checks build it, landed (`landing.py`)."""
        self.assertIsNone(fields_mod.allowed(edit, value))
        spec, why = inserts.spec(edit, value)
        self.assertIsNone(why)
        spec.update(expectChain=edit["chain"], fontModifiers=edit["fontModifiers"])
        at = edit.get("at") or sel
        return write_through(writing_landing(self.root, GEN), Change.insert(
            at["path"], f"{at['line']}:{at['column']}", spec, {"field": edit["field"], "from": inserts.NONE, "to": value}))


class Inside(Base):
    def test_gap_in_the_components_body_is_edited_there(self):
        # Request #10: Gap on a `FilterChoice` use edits `HStack(spacing: 0)` in its body, for every use.
        _, rows = self.offer(PAGE, 7, 13)
        r = rows["gap"]
        self.assertFalse(r["readOnly"], r.get("hint"))
        self.assertEqual(r["origin"]["text"], "In `FilterChoice` · FilterChoice.swift:10 · used 9 times")
        self.assertEqual(r["edit"]["at"]["path"], COMP)
        self.assertEqual(r["edit"]["originName"], "FilterChoice")
        self.assertIn({"label": origin_edits.ALT_ONLY, "ask": "only"}, r["alts"])
        text = self.apply(r["edit"], "4")
        self.assertIn("HStack(spacing: 4) {", text)

    def test_a_metric_read_inside_edits_its_declaration_and_offers_the_swap(self):
        # Request #16's shape: the side reads `InsetMetrics.inset`; its row is the declaration's, and ⋯ swaps it there only.
        _, rows = self.offer(PAGE, 7, 13)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "vertical")
        self.assertEqual(side["edit"]["field"], f"={COMP}:4:inset")
        swap = next(a for a in side["alts"] if a["label"].startswith("Change on"))
        self.assertEqual(swap["label"], origin_edits.ALT_SWAP.format(where="FilterChoice.swift:13"))
        self.assertEqual(swap["edit"]["old"], "InsetMetrics.inset")
        self.assertTrue(swap["edit"]["field"].startswith("~"))
        self.assertNotIn("originName", swap["edit"])  # step 9 run: a swap covers its own line, not the constant's uses
        text = self.apply(swap["edit"], "Space.s")
        self.assertIn(".padding(.vertical, Space.s)", text)
        self.assertIn("static let inset: CGFloat = 2", text)

    def test_only_this_use_needs_more_than_one_use(self):
        # Step 10b's run: a component used once offered "Only this use…".
        report = json.loads(json.dumps(REPORT))
        report["names"]["FilterChoice"]["count"] = 1
        _, rows = self.offer(PAGE, 7, 13, report=report)
        self.assertFalse(rows["gap"]["readOnly"])
        self.assertNotIn({"label": origin_edits.ALT_ONLY, "ask": "only"}, rows["gap"].get("alts") or [])
        self.assertEqual(origin_edits.only_alt(1), [])
        self.assertEqual(origin_edits.only_alt(2), [{"label": origin_edits.ALT_ONLY, "ask": "only"}])

    def test_no_count_no_edit(self):
        # Rule 41: an origin edit is writable only once its use count is known.
        report = json.loads(json.dumps(REPORT))
        report["names"]["FilterChoice"].pop("count")
        _, rows = self.offer(PAGE, 7, 13, report=report)
        self.assertTrue(rows["gap"]["readOnly"])
        self.assertNotIn("edit", rows["gap"])


class Overrides(Base):
    def test_a_key_read_inside_is_overridden_on_the_selection(self):
        # Request #11's shape: the use of the view that reads `contentMargin` gets `.environment(\.contentMargin, 8)`.
        _, rows = self.offer(PAGE, 7, 13)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        e = side["edit"]
        self.assertNotIn("at", e)
        self.assertEqual(e["field"], "+environment.contentMargin")
        self.assertTrue(side["origin"]["text"].endswith(" · " + origin_edits.SCOPE_HERE))
        self.assertIn("SheetMetrics.gutter", e["familyTokens"])
        self.assertNotIn("ButtonMetrics.disabledOpacity", e["familyTokens"])  # a bare number isn't this row's family
        text = self.insert(e, "8", {"path": PAGE, "line": 7, "column": 13})
        self.assertIn("FilterChoice()", text)
        self.assertIn(".environment(\\.contentMargin, 8)", text)

    def test_a_key_read_by_the_view_around_the_selection_goes_on_its_use(self):
        # Request #14's shape: the VStack's padding reads the page's `gutter`; the override goes on `Page()` in Tab.swift.
        above = [{"key": "M/Tab.swift:5:9", "name": "Page"}]
        _, rows = self.offer(PAGE, 6, 9, above=above)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        e = side["edit"]
        self.assertEqual(e["at"]["path"], TAB)
        self.assertIn(origin_edits.SCOPE_USE.format(name="Page", where="Tab.swift:5"), side["origin"]["text"])
        text = self.insert(e, "SheetMetrics.gutter", {"path": PAGE, "line": 6, "column": 9})
        self.assertIn(".environment(\\.contentMargin, SheetMetrics.gutter)", text)

    def test_without_the_use_on_screen_it_says_so(self):
        _, rows = self.offer(PAGE, 6, 9, above=[])
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        self.assertNotIn("edit", side)
        self.assertEqual(side["hint"], origin_edits.R_PLACE.format(name="Page"))

    def test_an_override_already_written_is_edited_and_reset(self):
        (self.root / PAGE).write_text(PAGE_SWIFT.replace("FilterChoice()", "FilterChoice().environment(\\.contentMargin, 8)"))
        _, rows = self.offer(PAGE, 7, 13)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        e = side["edit"]
        self.assertEqual(e["old"], "8")
        self.assertEqual(e["reset"]["field"], "-environment.contentMargin")
        self.assertEqual(e["reset"]["spec"]["expect"], ".environment(\\.contentMargin, 8)")
        # The taps name the selection as the setter: the row already writes there, so no "Change where it's set…".
        env = dict(DEFAULT, contentMargin={"key": "contentMargin", "text": "8", "setAt": "M/Page.swift:7:13",
                                           "where": "above"})
        _, rows = self.offer(PAGE, 7, 13, env=env)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        self.assertNotIn(origin_edits.ALT_SETTER, [a["label"] for a in side.get("alts") or []])

    def test_change_the_default(self):
        _, rows = self.offer(PAGE, 7, 13)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        alt = next(a for a in side["alts"] if a["label"] == origin_edits.ALT_DEFAULT)
        self.assertEqual(alt["edit"]["field"], f"={KEY}:5:contentMargin")
        self.assertEqual(alt["edit"]["old"], "Space.gutter")
        self.assertEqual(alt["line"], origin_edits.LINE_DEFAULT.format(key="contentMargin", where="ContentGutter.swift:5",
                                                                        n="16 times"))
        out = self.gen("decl-apply", "clean", str(self.root / KEY), "5:1", "contentMargin", "Space.gutter", "14")
        self.assertTrue(out.get("ok"), out)
        self.assertIn("@Entry public var contentMargin: CGFloat = 14", (self.root / KEY).read_text())

    def test_change_where_it_is_set(self):
        (self.root / TAB).write_text(TAB_SWIFT.replace("Page()", "Page().environment(\\.contentMargin, 12)"))
        env = dict(DEFAULT, contentMargin={"key": "contentMargin", "text": "12", "setAt": "M/Tab.swift:5:9",
                                           "where": "above"})
        _, rows = self.offer(PAGE, 7, 13, env=env)
        side = next(s for s in rows["padding"]["sides"] if s["edges"] == "horizontal")
        self.assertEqual(side["edit"]["field"], "+environment.contentMargin")  # the override still goes here
        alt = next(a for a in side["alts"] if a["label"] == origin_edits.ALT_SETTER)
        self.assertEqual(alt["edit"]["at"]["path"], TAB)
        self.assertEqual(alt["line"], origin_edits.LINE_SETTER.format(where="Tab.swift:5", name="Page"))
        text = self.apply(alt["edit"], "Space.m")
        self.assertIn("Page().environment(\\.contentMargin, Space.m)", text)

    def test_find_reaches_sides_and_alternatives(self):
        answer, _ = self.offer(PAGE, 7, 13)
        self.assertEqual(origin_edits.find(answer, "+environment.contentMargin")["field"], "+environment.contentMargin")
        self.assertIsNotNone(origin_edits.find(answer, f"={KEY}:5:contentMargin"))


class IntoTheStyle(Base):
    def test_offset_y_goes_into_the_styles_label_for_every_size(self):
        # Request #9: Offset y on a Button inserts `.offset(y:)` into `CompactButtonStyle.makeBody`'s label chain.
        _, rows = self.offer(PAGE, 8, 13)
        r = rows["offset"]
        self.assertEqual(r["origin"]["text"],
                         "In `CompactButtonStyle` · CompactButtonStyle.swift:12 · for every size · used 5 times")
        y = next(s for s in r["sides"] if s["edges"] == "y")["edit"]
        self.assertEqual(y["at"]["path"], STYLE)
        text = self.insert(y, "2", {"path": PAGE, "line": 8, "column": 13})
        # Step 14: in a style's body the offset moves the label, so it goes before padding and background, not last.
        self.assertIn(".font(.body)\n            .offset(y: 2)\n            .padding(.horizontal, 8)", text)

    def test_unset_box_rows_go_into_the_style_not_the_use(self):
        _, rows = self.offer(PAGE, 8, 13)
        e = rows["opacity"]["edit"]
        self.assertEqual(e["at"]["path"], STYLE)
        self.assertEqual(e["originName"], "CompactButtonStyle")


class VariantOf(unittest.TestCase):
    def test_a_later_enum_property_is_not_the_owners_variant(self):
        # #13: the scan ran to end of file, so `let tone: Tone` after CompactButtonStyle labelled the edit "for every tone".
        fixture = """import SwiftUI

public struct CompactButtonStyle: ButtonStyle {
    public func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.body)
            .padding(.horizontal, 8)
    }
}

struct Later {
    let tone: Tone
}

enum Tone {
    case a, b
}
"""
        from types import SimpleNamespace
        src = SimpleNamespace(text=lambda _rel: fixture.split("\n"))
        o = {"what": "buttonStyle", "owner": "CompactButtonStyle", "path": STYLE,
             "text": "In `CompactButtonStyle` · CompactButtonStyle.swift:4 · used 5 times"}
        self.assertIsNone(origin_edits.variant_of(src, o))
        self.assertEqual(origin_edits.with_scope(src, o), o["text"])


class Unknown(Base):
    def test_an_inherited_row_with_no_taps_is_read_only(self):
        # the user, 7 Dec: with no taps the panel can't tell inside from above, so it writes neither.
        _, rows = self.offer(PAGE, 7, 13, env=None)
        for pid in ("size", "colour"):
            if pid in rows and (rows[pid].get("origin") or {}).get("kind") == "unknown":
                self.assertTrue(rows[pid]["readOnly"])
                self.assertNotIn("edit", rows[pid])


class Words(unittest.TestCase):
    def test_what_a_write_says(self):
        self.assertEqual(origin_edits.where_text("FilterChoice.swift:10", "FilterChoice", 9),
                         "FilterChoice.swift:10 (`FilterChoice`, used 9 times)")
        self.assertEqual(origin_edits.where_text("Page.swift:7", None, None), "Page.swift:7")

    def test_a_name_declared_in_several_files_is_counted_by_its_file(self):
        # Step 14, #18: `private enum Metrics` in several files; the index keys each `Metrics.bar@<file>`.
        from types import SimpleNamespace
        from helper.edits import Edits
        report = {"names": {"Metrics.bar@app/Parts.swift": {"count": 2}, "Metrics.bar@app/Other.swift": {"count": 5},
                            "FilterChoice": {"count": 9}}}
        stub = SimpleNamespace(ensure_index=lambda ctx: SimpleNamespace(report=report))
        self.assertEqual(Edits.origin_count(stub, None, "Metrics.bar", "app/Parts.swift"), ("Metrics.bar", 2))
        self.assertEqual(Edits.origin_count(stub, None, "Metrics.bar"), (None, None))
        self.assertEqual(Edits.origin_count(stub, None, "FilterChoice", "app/Parts.swift"), ("FilterChoice", 9))

    def test_a_name_declared_twice_in_one_file_isnt_counted_for_the_other_declaration(self):
        # Step 14, #18: two `Metrics.bar` in one file share the index's one entry, whose count is both's.
        from types import SimpleNamespace
        from helper.edits import Edits
        report = {"names": {"Metrics.bar@app/Parts.swift": {"count": 4, "decl": "app/Parts.swift:220"}}}
        stub = SimpleNamespace(ensure_index=lambda ctx: SimpleNamespace(report=report))
        self.assertEqual(Edits.origin_count(stub, None, "Metrics.bar", "app/Parts.swift", 122), (None, None))
        self.assertEqual(Edits.origin_count(stub, None, "Metrics.bar", "app/Parts.swift", 220), ("Metrics.bar", 4))


if __name__ == "__main__":
    unittest.main()
