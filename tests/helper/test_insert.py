"""Slice 7 step 7: writing a row the selection's line doesn't set (an insert on the selection) and "Reset to default" on a
row it does set (a remove), through the generator's splice. The rows come from `origins.props` on a fixture file read by
the real generator (`live-edit-gen splice fields`), the inserts are written by it too, so each test is the whole round
trip: offer → spec → file text."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import fields as fields_mod
from helper import inserts, origins
from helper.landing import Change
from tests.helper.landing_support import write_through, writing_landing

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"
VIEW = "app/Sample.swift"
USES = "app/Uses.swift"
TYPE = "ds/LineHeight.swift"

SAMPLE = """import SwiftUI

struct Sample: View {
    var body: some View {
        VStack {
            Text("Rate")
                .font(.ui(FontSize.small)).foregroundStyle(.textMuted).fixedSize(horizontal: false, vertical: true)
            Text("Plain")
            Text("Styled").typeStyle(.interface, FontSize.body, lineHeight: 16)
            Text("Spaced").lineSpacing(2)
            HStack(spacing: 4) { Text("a") }.frame(width: 20, height: 10)
            Text("Tall").frame(height: 30)
        }
    }
}
"""
USES_SWIFT = """import SwiftUI

struct Uses: View {
    var body: some View {
        Text("a").typeStyle(.interface, FontSize.body, lineHeight: 16)
        Text("b").typeStyle(.interface, FontSize.body, weight: TypeWeight.semibold, lineHeight: 16)
        Text("c").typeStyle(.display, FontSize.title, lineHeight: 24)
    }
}
"""
PARAMS = [{"name": "role", "type": "FontRole"}, {"name": "size", "type": "CGFloat"},
          {"defaultValue": "TypeWeight.regular", "label": "weight", "name": "weight", "type": "Font.Weight"},
          {"label": "lineHeight", "name": "lineHeight", "type": "CGFloat"}]
REPORT = {
    "names": {"typeStyle": {"kind": "modifier", "font": True, "decl": f"{TYPE}:38", "count": 4,
                            "uses": [f"{USES}:5:18", f"{USES}:6:18", f"{USES}:7:18", f"{VIEW}:9:27"]}},
    "files": {TYPE: {"modifiers": [{"name": "typeStyle", "line": 38, "body": [40, 45], "font": True, "kind": "extension",
                                    "calls": ["font", "lineSpacing", "padding"], "params": PARAMS}]}},
}


# The taps' answer for a view nothing above sets: every key at its system default. With no taps (None) an inherited row
# stays read-only, since it may be set inside (slice 7 step 8, 7 Dec).
SYSTEM = {k: {"setAt": "default"} for k in ("controlSize", "font", "foreground", "lineSpacing", "multilineTextAlignment")}


class FakeIndex:
    def __init__(self, report):
        self.report = report

    def origin_candidates(self, rel, line, end_line=None):
        return {"inside": [], "used": []}


class FakeCx:
    """`fields.Cx` as far as the offer reads it: the token families and the colour tokens. A `Font.Weight` token has no
    number; it's listed by name."""
    def __init__(self):
        self.token_types = [{"name": "Space", "family": "spacing", "values": {"s": 8, "m": 12}},
                            {"name": "FontSize", "family": "fontSize", "values": {"small": 12, "body": 14, "title": 20}},
                            {"name": "TypeWeight", "family": "weight", "values": {"medium": 0, "regular": 0, "semibold": 0}}]
        self.colours = [{"name": ".textMuted", "group": "text", "dark": "#999999", "light": "#666666"},
                        {"name": ".textPrimary", "group": "text", "dark": "#FFFFFF", "light": "#000000"}]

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
        for rel, text in {VIEW: SAMPLE, USES: USES_SWIFT, TYPE: "\n" * 50}.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text)
        self.cx = FakeCx()
        self.landing = writing_landing(self.root, GEN)

    def tearDown(self):
        self.tmp.cleanup()

    def gen(self, *args):
        r = subprocess.run([str(GEN), "splice", *args], capture_output=True, text=True)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def offer(self, line, column, env=SYSTEM, rect=None):
        rep = self.gen("fields", "clean", str(self.root / VIEW), f"{line}:{column}")
        self.assertTrue(rep.get("ok"), rep)
        src = origins.Sources(rel=VIEW, line=line, column=column, key=f"Sample.swift:{line}:{column}", name=rep["name"],
                              leaves=rep["leaves"], root=self.root, index=FakeIndex(REPORT), env=env, rect=rect,
                              chain=rep["chain"])
        answer = inserts.offer(src, origins.props(src), rep["chain"], self.cx)
        return answer, {p["prop"]: p for p in answer["props"]}

    def write(self, line, column, row, value, op="insert"):
        """The spec as `Edits.edit`'s checks build it, landed (`landing.py`); the file's new text."""
        if op == "insert":
            self.assertIsNone(fields_mod.allowed(row["edit"], value))
            spec, why = inserts.spec(row["edit"], value)
            self.assertIsNone(why)
            spec.update(expectChain=row["edit"]["chain"], fontModifiers=row["edit"]["fontModifiers"])
            change = Change.insert(VIEW, f"{line}:{column}", spec,
                                   {"field": row["edit"]["field"], "from": inserts.NONE, "to": value})
        else:
            change = Change.remove(VIEW, f"{line}:{column}", row["reset"]["spec"],
                                   {"field": row["reset"]["field"], "from": row["reset"]["expect"], "to": inserts.NONE})
        return write_through(self.landing, change)


class Inserts(Base):
    def test_line_spacing_lands_inline_after_the_colour(self):
        # Request #15: `.lineSpacing(2)` after `.foregroundStyle(.textMuted)`, before `.fixedSize`, on the same line.
        _, rows = self.offer(6, 13)
        r = rows["lineSpacing"]
        self.assertFalse(r["readOnly"])
        self.assertEqual(r["edit"]["field"], "+lineSpacing")
        self.assertEqual(r["edit"]["control"], "number")
        text = self.write(6, 13, r, "2")
        self.assertIn(".font(.ui(FontSize.small)).foregroundStyle(.textMuted).lineSpacing(2).fixedSize(", text)

    def test_a_text_with_no_font_gets_the_apps_font_modifier(self):
        # Filled from how the app calls it: the role its calls give most, the line height its calls give at that size.
        _, rows = self.offer(8, 13)
        r = rows["size"]
        self.assertFalse(r["readOnly"], r.get("hint"))
        self.assertIn("FontSize.body", r["edit"]["familyTokens"])
        text = self.write(8, 13, r, "FontSize.body")
        self.assertIn('Text("Plain").typeStyle(.interface, FontSize.body, lineHeight: 16)', text)

    def test_a_number_matches_the_calls_at_that_size(self):
        _, rows = self.offer(8, 13)
        text = self.write(8, 13, rows["size"], "20")
        self.assertIn('Text("Plain").typeStyle(.interface, 20, lineHeight: 24)', text)

    def test_a_size_no_call_uses_refuses_and_says_why(self):
        _, rows = self.offer(8, 13)
        spec, why = inserts.spec(rows["size"]["edit"], "15")
        self.assertIsNone(spec)
        self.assertEqual(why, inserts.R_UNFILLABLE.format(call="typeStyle", param="lineHeight"))

    def test_weight_goes_into_the_font_modifier_call_in_order(self):
        _, rows = self.offer(9, 13)
        r = rows["weight"]
        self.assertFalse(r["readOnly"])
        self.assertIn("TypeWeight.semibold", [o["value"] for o in r["edit"]["options"]])
        text = self.write(9, 13, r, "TypeWeight.semibold")
        self.assertIn(".typeStyle(.interface, FontSize.body, weight: TypeWeight.semibold, lineHeight: 16)", text)

    def test_a_stacks_gap_writes_spacing(self):
        answer, rows = self.offer(5, 9)
        r = rows["gap"]
        self.assertFalse(r["readOnly"])
        self.assertEqual(r["edit"]["familyTokens"], ["Space.s", "Space.m"])  # typed, as the page and helper both allow
        self.assertEqual(answer["ui"]["reset"], inserts.UI_RESET)
        text = self.write(5, 9, r, "Space.s")
        self.assertIn("        VStack(spacing: Space.s) {\n", text)

    def test_width_goes_into_a_frame_that_has_only_a_height(self):
        _, rows = self.offer(12, 13)
        text = self.write(12, 13, rows["width"], "40")
        self.assertIn('Text("Tall").frame(width: 40, height: 30)', text)

    def test_a_colour_offers_tokens_only(self):
        _, rows = self.offer(8, 13)
        r = rows["colour"]
        self.assertEqual(r["edit"]["control"], "tokens")
        self.assertEqual(fields_mod.allowed(r["edit"], "#FF0000"),
                         "`#FF0000` isn't one of the colour values offered here")
        text = self.write(8, 13, r, ".textPrimary")
        self.assertIn('Text("Plain").foregroundStyle(.textPrimary)', text)

    def test_the_nearest_token_is_a_hint_not_a_snap(self):
        _, rows = self.offer(6, 13, rect=[0, 0, 120, 13])
        r = rows["padding"]
        self.assertEqual(r["edit"]["old"], "0")
        spec, _ = inserts.spec(r["edit"], "9")
        self.assertEqual(spec["args"], "9")  # 9 stays 9; Space.s (8) is only offered

    def test_a_value_equal_to_the_effective_one_writes_nothing(self):
        _, rows = self.offer(6, 13)
        self.assertTrue(inserts.same(rows["padding"]["edit"], "0"))
        self.assertTrue(inserts.same(rows["opacity"]["edit"], "1.0"))
        self.assertFalse(inserts.same(rows["opacity"]["edit"], "0.5"))


class WeightTokens(unittest.TestCase):
    def test_a_weight_token_with_no_number_is_read_from_its_declaration(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "Tokens.swift").write_text("public enum TypeWeight {\n    public static let medium: Font.Weight = "
                                                   ".medium\n    public static let semibold: Font.Weight = .semibold\n}\n"
                                                   "public enum Other { static let x = 1 }\n")
            cx = FakeCx()
            cx.root = Path(d)
            cx.token_types[2] = {"name": "TypeWeight", "family": "weight", "values": {}, "file": "Tokens.swift"}
            self.assertEqual(inserts.weight_values(cx)[:3], ["TypeWeight.medium", "TypeWeight.semibold", ".ultraLight"])


class StillClaude(Base):
    def test_structural_rows_keep_ask_claude_with_a_reason(self):
        _, rows = self.offer(8, 13)
        for pid in ("shadow", "border", "offset"):
            self.assertTrue(rows[pid]["readOnly"], pid)
            self.assertNotIn("edit", rows[pid])
            self.assertEqual(rows[pid]["hint"], inserts.R_STRUCTURE)

    def test_font_is_left_to_claude_and_says_why(self):
        # Step 12 (Maccy): a Text with no font showed "it changes the view's structure" on its Font row.
        _, rows = self.offer(8, 13)
        self.assertTrue(rows["font"]["readOnly"])
        self.assertEqual(rows["font"]["hint"], inserts.R_CHOICE)
        self.assertEqual(inserts.R_CHOICE, "the panel leaves this choice to Claude")

    def test_the_system_fonts_private_name_reads_system(self):
        # Step 12 (Maccy): the unset Font row showed ".AppleSystemUIFont".
        for family, shown in ((".AppleSystemUIFont", "system"), (".SFNS-Regular", "system"), ("Avenir Next", "Avenir Next")):
            env = {**SYSTEM, "font": {"setAt": "default", "value": {"family": family, "points": 13}}}
            _, rows = self.offer(8, 13, env=env)
            self.assertEqual(rows["font"]["value"], shown, family)

    def test_inherited_and_inside_rows_are_left_for_step_8(self):
        env = {"font": {"setAt": "Sample.swift:5:9", "where": "above", "value": {"points": 13}, "text": "13"}}
        _, rows = self.offer(8, 13, env=env)
        self.assertEqual(rows["size"]["set"], "above")
        self.assertNotIn("edit", rows["size"])
        self.assertTrue(rows["size"]["readOnly"])

    def test_a_stack_with_no_spacing_argument_says_so(self):
        rep = self.gen("fields", "clean", str(self.root / VIEW), "5:9")
        src = origins.Sources(rel=VIEW, line=5, column=9, key="k", name="ZStack", leaves=rep["leaves"], root=self.root,
                              index=FakeIndex(REPORT), chain=rep["chain"])
        answer = inserts.offer(src, origins.props(src), rep["chain"], self.cx)
        gap = next(p for p in answer["props"] if p["prop"] == "gap")
        self.assertEqual(gap["hint"], inserts.R_NO_ARGUMENT.format(name="ZStack", label="spacing"))


class Reset(Base):
    def test_a_modifier_that_holds_only_the_row_is_removed(self):
        _, rows = self.offer(10, 13)
        r = rows["lineSpacing"]
        self.assertEqual(r["reset"]["field"], "-lineSpacing")
        self.assertEqual(r["reset"]["expect"], ".lineSpacing(2)")
        text = self.write(10, 13, r, "", op="remove")
        self.assertIn('            Text("Spaced")\n', text)

    def test_an_insert_then_its_reset_leaves_the_file_as_it_was(self):
        _, rows = self.offer(6, 13)
        self.write(6, 13, rows["lineSpacing"], "2")
        _, rows = self.offer(6, 13)
        self.assertEqual(rows["lineSpacing"]["set"], "line")
        self.write(6, 13, rows["lineSpacing"], "", op="remove")
        self.assertEqual((self.root / VIEW).read_text(), SAMPLE)

    def test_one_argument_of_a_frame_with_two(self):
        _, rows = self.offer(11, 13)
        r = rows["width"]
        self.assertEqual(r["reset"]["spec"], {"argument": "width", "in": "frame", "expect": "20"})
        text = self.write(11, 13, r, "", op="remove")
        self.assertIn("HStack(spacing: 4) { Text(\"a\") }.frame(height: 10)", text)

    def test_a_stacks_spacing_argument(self):
        _, rows = self.offer(11, 13)
        text = self.write(11, 13, rows["gap"], "", op="remove")
        self.assertIn('            HStack { Text("a") }.frame(', text)

    def test_a_font_modifiers_required_argument_has_no_reset(self):
        _, rows = self.offer(9, 13)
        self.assertEqual(rows["size"]["set"], "line")
        self.assertNotIn("reset", rows["size"])
        self.assertNotIn("reset", rows["lineHeight"])

    def test_a_shared_modifier_has_no_reset(self):
        # `.font(.ui(FontSize.small))` holds the Font and the Size: neither row removes the whole call.
        _, rows = self.offer(6, 13)
        self.assertNotIn("reset", rows["size"])

    def test_the_review_line_says_added_and_removed(self):
        self.assertEqual(inserts.review_text("insert", "Line spacing", inserts.NONE, "2", "PersonRateField.swift:31"),
                         "Line spacing — → `2`, `PersonRateField.swift:31`, by hand")
        self.assertEqual(inserts.review_text("remove", "Line spacing", ".lineSpacing(2)", inserts.NONE, "A.swift:3"),
                         "Line spacing `.lineSpacing(2)` → —, `A.swift:3`, by hand")


class Chain(Base):
    def test_a_neighbours_modifier_isnt_the_selections(self):
        # Text("Plain") is followed by Text("Styled").typeStyle(…): with the chain, it has no font modifier of its own.
        rep = self.gen("fields", "clean", str(self.root / VIEW), "8:13")
        src = origins.Sources(rel=VIEW, line=8, column=13, key="k", name="Text", leaves=rep["leaves"], root=self.root,
                              index=FakeIndex(REPORT), chain=rep["chain"])
        self.assertEqual(origins.applied_modifiers(src), [])


if __name__ == "__main__":
    unittest.main()
