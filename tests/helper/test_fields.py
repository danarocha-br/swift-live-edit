"""Plan 5 step 2 (T2, T3): one test per row of spec 6.2's table, each on its spec example. The leaves come from the real
generator (`live-edit-gen splice fields`); SourceKit-LSP is replaced by a fake that answers like it does on Tidepool."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import fields, names

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"

TOKENS = [
    {"name": "Space", "family": "spacing", "values": {"s1": 4, "s2": 8, "s3": 12, "s4": 16, "s5": 20, "s6": 24, "gutter": 20}},
    {"name": "Radius", "family": "radius", "values": {"xs": 6, "sm": 12, "md": 16, "lg": 28}},
    {"name": "FontSize", "family": "fontSize", "values": {"small": 12, "body": 14, "title": 20}},
    {"name": "TypeWeight", "family": "weight", "values": {}},
]
COLOURS = [{"name": ".accent", "group": "accent", "dark": "#E4FF7AFF", "light": "#E17564FF"},
           {"name": ".accentDim", "group": "accent", "dark": "#E4FF7A66", "light": "#E1756499"},
           {"name": ".surface", "group": "surface", "dark": "#111111FF", "light": "#EEEEEEFF"},
           {"name": ".surfaceStrong", "group": "surface", "dark": "#222222FF", "light": "#DDDDDDFF"},
           {"name": ".textMuted", "group": "text", "dark": "#999999FF", "light": "#666666FF"}]

PALETTE = "struct IconPalette {\n    let background: Color\n}\n"
TYPOGRAPHY = """import SwiftUI

extension Font {
    /// Inter.
    public static func ui(_ size: CGFloat, weight: Font.Weight = TypeWeight.regular) -> Font {
        .custom(FontFamily.ui, size: size).weight(weight)
    }

    public static func display(_ size: CGFloat, weight: Font.Weight = TypeWeight.regular) -> Font {
        .custom(FontFamily.display, size: size).weight(weight)
    }
}
"""
METRICS = """enum FilterStepperMetrics {
    static let inset: CGFloat = 4
    static let gap = Space.s2
    static let radius = Radius.lg - inset
    private static let title = "Today"
}
"""
ROW = "struct OptionsRow: View {\n    let title: String\n    var body: some View { Text(title) }\n}\n"


class FakeNames:
    """Answers `classify` by the name, as SourceKit-LSP does on Tidepool (package tokens, system values, app names)."""

    def __init__(self, root: Path):
        self.root = root
        (root / "IconPalette.swift").write_text(PALETTE)
        (root / "OptionsRow.swift").write_text(ROW)
        (root / "Typography.swift").write_text(TYPOGRAPHY)
        (root / "Metrics.swift").write_text(METRICS)
        self.refs = {"inset": [{"path": str(root / "Metrics.swift"), "line": 4}, {"path": str(root / "V.swift"), "line": 4},
                               {"path": str(root / "Other.swift"), "line": 9}]}
        self.answers = {
            "s3": {"kind": "token", "owner": "Space", "ownerKind": "enum", "options": [f"Space.s{i}" for i in range(1, 7)]},
            "s4": {"kind": "token", "owner": "Space", "ownerKind": "enum", "options": [f"Space.s{i}" for i in range(1, 7)]},
            "body": {"kind": "token", "owner": "FontSize", "ownerKind": "enum", "options": ["FontSize.small", "FontSize.body"]},
            "textMuted": {"kind": "token", "owner": "ShapeStyle", "ownerKind": "extension", "options": [".textMuted"]},
            "accent": {"kind": "token", "owner": "ShapeStyle", "ownerKind": "extension", "options": [".accent"]},
            "surfaceStrong": {"kind": "token", "owner": "ShapeStyle", "ownerKind": "extension", "options": []},
            "inset": {"kind": "token", "owner": "FilterStepperMetrics", "ownerKind": "enum", "init": "4", "options": [],
                      "definedIn": "Metrics.swift", "line": 2},
            "gap": {"kind": "token", "owner": "FilterStepperMetrics", "ownerKind": "enum", "definedIn": "Metrics.swift", "line": 3},
            "radius": {"kind": "token", "owner": "FilterStepperMetrics", "ownerKind": "enum", "definedIn": "Metrics.swift",
                       "line": 4},
            "medium": {"kind": "system"}, "black": {"kind": "system"}, "semibold": {"kind": "system"},
            "title": {"kind": "other", "definedIn": "OptionsRow.swift", "line": 2, "declaration": "let title: String"},
            "background": {"kind": "other", "definedIn": "IconPalette.swift", "line": 2,
                           "declaration": "let background: Color"},
            "title": {"kind": "other", "definedIn": "OptionsRow.swift", "line": 2, "declaration": "let title: String"},
            "rowTitle": {"kind": "other", "declaration": "let rowTitle = model.name"},
            "imageSize": {"kind": "app", "reason": names.APP_TARGET_LINE},
            "ui": {"kind": "other", "definedIn": "Typography.swift", "line": 5, "declaration": "public static func ui("},
        }
        self.asked = []

    def references(self, path, line, col):
        text = Path(path).read_text().split("\n")[line - 1]
        name = next((n for n in ("inset", "gap", "radius") if f" {n}" in text), None)
        return self.refs.get(name, []) if name != "radius" or "radius" in self.refs else []

    def classify(self, path, line, col, name):
        self.asked.append(name)
        return dict(self.answers.get(name, {"kind": "unknown", "reason": names.APP_TARGET_LINE}))


class FieldRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(GEN.parents[2])], check=True, capture_output=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.names = FakeNames(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self, view: str, ordered: bool = False) -> list[dict]:
        f = self.root / "V.swift"
        f.write_text(f"import SwiftUI\nstruct V: View {{\n    var body: some View {{\n        {view}\n    }}\n}}\n")
        r = subprocess.run([str(GEN), "splice", "fields", "clean", str(f), "4:9"], capture_output=True, text=True)
        leaves = json.loads(r.stdout)["leaves"]
        cx = fields.Cx(names=self.names, real=f, root=self.root, token_types=TOKENS, colours=COLOURS, decl=self.decl)
        return fields.rows(cx, leaves) if ordered else [fields.row(cx, leaf) for leaf in leaves]

    def decl(self, rel, line, name):
        r = subprocess.run([str(GEN), "splice", "decl-plan", "clean", str(self.root / rel), f"{line}:1", name],
                           capture_output=True, text=True)
        return json.loads(r.stdout)

    def one(self, view: str, text: str) -> dict:
        return next(r for r in self.rows(view) if r.get("source", r["old"]) == text or r["old"] == text)

    # Row 1: Token
    def test_a_token_offers_only_tokens_of_its_family(self):
        r = self.one("Text(\"a\").padding(Space.s4)", "Space.s4")
        self.assertEqual((r["control"], r["readOnly"]), ("tokens", False))
        self.assertEqual([o["value"] for o in r["options"]][:2], ["Space.s1", "Space.s2"])
        self.assertIsNotNone(fields.allowed(r, "18"))  # never a free number
        self.assertIsNone(fields.allowed(r, "Space.s2"))

    # Row 2: Hardcoded number with an exact match
    def test_an_exact_match_offers_use_token_and_never_converts(self):
        r = self.one("Text(\"a\").padding(16)", "16")
        self.assertEqual(r["control"], "number")
        self.assertEqual(r["shortcuts"], [{"value": "Space.s4", "label": "use Space.s4"}])
        self.assertNotIn("mark", r)
        self.assertEqual(r["old"], "16")  # unchanged until a click
        self.assertIsNone(fields.allowed(r, "18"))

    def test_equal_tokens_both_appear_by_name(self):
        r = self.one("Text(\"a\").padding(20)", "20")
        self.assertEqual([s["value"] for s in r["shortcuts"]], ["Space.gutter", "Space.s5"])

    # Row 3: Hardcoded number with no match
    def test_no_match_is_hardcoded_with_the_two_nearest(self):
        r = self.one("Text(\"a\").padding(14)", "14")
        self.assertEqual(r["mark"], "hardcoded")
        self.assertEqual([s["value"] for s in r["shortcuts"]], ["Space.s3", "Space.s4"])

    # Row 4: Colour that no token matches
    def test_a_colour_with_no_token_swaps_to_a_token_and_its_opacity_stays_a_number(self):
        rows = self.rows("Rectangle().background(.black.opacity(0.25))")
        colour, opacity = rows
        self.assertEqual((colour["control"], colour["mark"], colour["newColour"]), ("tokens", "no token", True))
        self.assertIsNotNone(fields.allowed(colour, "Color.red"))
        self.assertIsNone(fields.allowed(colour, ".accent"))
        self.assertEqual((opacity["control"], opacity["family"]), ("number", "number"))

    def test_a_colour_built_by_a_call_swaps_whole(self):
        r = self.rows("Rectangle().fill(Color(nsColor: .windowBackgroundColor))")[0]
        self.assertEqual((r["kind"], r["control"]), ("colour", "tokens"))

    def test_colour_lists_put_the_current_group_first_with_swatches(self):
        r = self.one("Text(\"a\").foregroundStyle(.textMuted)", ".textMuted")
        self.assertEqual(r["options"][0]["value"], ".textMuted")
        self.assertEqual((r["options"][0]["dark"], r["options"][0]["light"]), ("#999999FF", "#666666FF"))
        self.assertEqual(len(r["options"]), len(COLOURS))

    def test_with_no_colour_tokens_a_colour_is_read_only_with_new_colour(self):
        f = self.root / "V.swift"
        f.write_text("import SwiftUI\nstruct V: View {\n    var body: some View {\n        Text(\"a\").foregroundStyle(.black)\n    }\n}\n")
        leaf = json.loads(subprocess.run([str(GEN), "splice", "fields", "clean", str(f), "4:9"], capture_output=True,
                                         text=True).stdout)["leaves"][1]
        r = fields.row(fields.Cx(names=self.names, real=f, root=self.root), leaf)
        self.assertEqual((r["readOnly"], r["hint"], r["newColour"]), (True, fields.R_COLOUR_NO_TOKENS, True))

    # Row 5: *Metrics (its edit is step 5's)
    def metric(self, name):
        return next(r for r in self.rows(f"Text(\"a\").padding(FilterStepperMetrics.{name})") if r["kind"] == "metric")

    def test_a_metric_is_edited_on_its_declaration_with_its_use_count(self):
        r = self.metric("inset")
        self.assertEqual((r["field"], r["old"], r["control"], r["line"]), ("=Metrics.swift:2:inset", "4", "number", 2))
        self.assertEqual((r["metric"]["owner"], r["metric"]["uses"], r["metric"]["readers"]),
                         ("FilterStepperMetrics", 3, ["Other.swift", "V.swift"]))
        self.assertIn("used 3 times", r["note"])
        self.assertEqual(r["shortcuts"], [{"value": "Space.s1", "label": "use Space.s1"}])
        self.assertIsNone(fields.allowed(r, "5"))
        self.assertIsNone(fields.allowed(r, "Space.s3"))  # a plain number accepts a token: the name survives
        self.assertIsNotNone(fields.allowed(r, "Radius.lg"))
        self.assertTrue(r["leaf"].startswith("@"))  # slice 7 step 10: the property row finds it by its leaf

    def test_a_metric_that_aliases_a_token_offers_tokens_only(self):
        r = self.metric("gap")
        self.assertEqual((r["control"], r["old"]), ("tokens", "Space.s2"))
        self.assertIsNotNone(fields.allowed(r, "8"))

    def test_a_metric_that_is_an_expression_is_read_only(self):
        r = self.metric("radius")
        self.assertEqual((r["readOnly"], r["hint"]), (True, fields.R_METRIC_EXPRESSION))

    def test_with_no_answer_for_its_uses_a_metric_is_read_only(self):
        self.names.references = lambda *a: None
        r = self.metric("inset")
        self.assertEqual((r["readOnly"], r["hint"]), (True, fields.R_CANT_COUNT))

    # Row 8: Ternary, arithmetic, call
    def test_a_ternary_gives_one_row_per_branch_each_by_its_kind(self):
        a, b = self.rows("Circle().fill(isOn ? Color.accent : .surfaceStrong)")
        self.assertEqual((a["old"], b["old"]), ("Color.accent", ".surfaceStrong"))
        self.assertEqual((a["branch"]["condition"], a["branch"]["branch"], b["branch"]["branch"]), ("isOn", "then", "else"))
        self.assertEqual((a["control"], b["control"]), ("tokens", "tokens"))

    def test_arithmetic_gives_one_row_per_operand(self):
        rows = self.rows("Text(\"a\").padding(Space.s3 + 16)")[1:]
        self.assertEqual([(r["old"], r["control"]) for r in rows], [("Space.s3", "tokens"), ("16", "number")])
        self.assertEqual(rows[0]["arithmetic"], {"expression": "Space.s3 + 16", "operator": "+"})
        self.assertNotIn("shortcuts", rows[1])  # an operand isn't the size itself

    def test_a_font_call_gives_its_size_by_its_kind(self):
        rows = self.rows("Text(\"a\").font(.ui(FontSize.body, weight: TypeWeight.semibold))")
        size = next(r for r in rows if r["old"] == "FontSize.body")
        self.assertEqual((size["label"], size["control"]), ("Font size", "tokens"))

    # Step 3: fonts
    def test_a_font_helper_offers_its_sibling_helpers_and_says_it_reloads(self):
        view = "Text(\"a\").font(.ui(FontSize.body, weight: .semibold))"
        rows = self.rows(view)
        helper = next(r for r in rows if r["kind"] == "helper")
        self.assertEqual((helper["label"], helper["control"]), ("Font", "tokens"))
        self.assertEqual([o["value"] for o in helper["options"]], ["ui", "display"])
        self.assertEqual([r.get("note") for r in self.rows(view, ordered=True)].count(fields.NOTE_RELOADS), 1)
        weight = next(r for r in rows if r["old"] == ".semibold")
        self.assertEqual((weight["label"], weight["control"]), ("Weight", "system"))

    def test_a_system_font_keeps_its_helper_read_only_and_offers_size_and_weight(self):
        rows = self.rows("Text(\"a\").font(.system(size: 13, weight: .semibold))")
        by = {r["old"]: r for r in rows}
        self.assertEqual(by["system"]["hint"], fields.R_SYSTEM_FONT)
        self.assertEqual((by["13"]["label"], by["13"]["control"]), ("Font size", "number"))
        self.assertEqual([s["value"] for s in by["13"]["shortcuts"]], ["FontSize.small", "FontSize.body"])
        self.assertEqual(by[".semibold"]["control"], "system")

    def test_a_text_style_offers_the_text_styles(self):
        r = self.one("Text(\"a\").font(.title)", ".title")
        self.assertEqual(r["label"], "Text style")

    # Step 6: branches and arithmetic results
    def test_branch_marks_follow_the_recorder(self):
        rows = self.rows("Circle().fill(isOn ? Color.accent : .surfaceStrong)")
        key = lambda line, col: f"K{line}:{col}"  # noqa: E731
        fields.mark_branches(rows, {key(rows[0]["branch"]["line"], rows[0]["branch"]["column"]): "false"}, key)
        self.assertEqual([r["branchMark"] for r in rows], ["hidden", "showing"])
        fields.mark_branches(rows, {key(rows[0]["branch"]["line"], rows[0]["branch"]["column"]): "mixed"}, key)
        self.assertEqual([r["branchMark"] for r in rows], ["differs", "differs"])  # slice 9 step 5: copies differ
        fields.mark_branches(rows, {}, key)  # never evaluated: inside a closure or helper
        self.assertEqual([r["branchMark"] for r in rows], ["unknown", "unknown"])

    def test_arithmetic_shows_its_result_from_known_values_only(self):
        cx = fields.Cx(names=self.names, real=self.root / "V.swift", root=self.root, token_types=TOKENS)
        self.assertEqual(fields.arithmetic_result(cx, "Space.s3 + 16"), 28)
        self.assertEqual(fields.arithmetic_result(cx, "Space.s1 - 18"), -14)
        self.assertEqual(fields.arithmetic_result(cx, "(Radius.lg - Space.s2) / 2"), 10)
        self.assertIsNone(fields.arithmetic_result(cx, "InfoBannerMetrics.icon - 2"))
        self.assertIsNone(fields.arithmetic_result(cx, "proxy.size.height - 2"))
        rows = self.rows("Text(\"a\").padding(Space.s3 + 16)", ordered=True)
        self.assertEqual([r.get("result") for r in rows if r.get("arithmetic")], [28, 28])

    # Row 9: Width and height
    def test_a_literal_width_is_a_free_number_with_no_token_family(self):
        r = self.one("Image(systemName: \"x\").frame(width: 34)", "34")
        self.assertEqual((r["label"], r["control"]), ("Width", "number"))
        self.assertNotIn("shortcuts", r)

    def test_infinity_shows_fill_read_only(self):
        r = self.rows("Rectangle().frame(maxWidth: .infinity)")[0]
        self.assertEqual((r["old"], r["readOnly"], r["hint"]), ("Fill", True, fields.R_FILL))

    # Row 10: Component parameter
    def test_a_views_stored_property_is_a_parameter(self):
        r = self.one("Text(title)", "title")
        self.assertEqual((r["readOnly"], r["hint"]), (True, "a parameter of `OptionsRow`: set where it\'s used"))

    # Row 11: Field of a plain struct
    def test_a_plain_structs_field_is_read_only_showing_the_source(self):
        r = self.one("Rectangle().fill(palette.background)", "palette.background")
        self.assertEqual((r["readOnly"], r["hint"]), (True, "a field of `IconPalette`"))

    # Row 12: Text
    def test_a_text_literal_and_a_localized_literal_are_text_fields_from_the_source(self):
        self.assertEqual(self.rows("Text(\"Theme\")")[0]["old"], "Theme")
        r = self.rows("Text(String(localized: \"Theme\"))")[0]
        self.assertEqual((r["control"], r["old"], r["localized"]), ("text", "Theme", True))

    # Row 13: Other text
    def test_an_interpolation_has_editable_literal_parts_and_read_only_chips(self):
        r = self.rows("Text(\"Due \\(row.title)!\")")[0]
        self.assertEqual(r["control"], "segments")
        self.assertEqual([(s["kind"], s["text"]) for s in r["segments"]], [("text", "Due "), ("expr", "\\(row.title)"), ("text", "!")])
        self.assertTrue(r["segments"][0]["field"].endswith("#0"))

    def test_data_text_is_read_only_with_the_reason(self):
        r = self.rows("Text(rowTitle)")[0]
        self.assertEqual((r["readOnly"], r["hint"]), (True, fields.R_DATA))

    # Row 14: System constant
    def test_a_system_constant_offers_only_its_type(self):
        r = self.one("Text(\"a\").fontWeight(.medium)", ".medium")
        self.assertEqual(r["control"], "system")
        self.assertIn(".semibold", [o["value"] for o in r["options"]])
        self.assertIsNotNone(fields.allowed(r, ".title"))

    def test_with_no_build_server_a_listed_swiftui_constant_is_still_a_system_constant(self):
        """Plan 5 step 9 (Maccy): SourceKit-LSP can't place `.caption` in an app target; the fixed list can."""
        self.names.answers["caption"] = {"kind": "app", "reason": names.APP_TARGET_LINE}
        r = self.one("Text(\"a\").font(.caption)", ".caption")
        self.assertEqual((r["control"], r["class"]["by"]), ("system", "syntax"))
        self.names.answers["gray"] = {"kind": "app", "reason": names.APP_TARGET_LINE}
        r = self.one("Text(\"a\").font(.gray)", ".gray")  # not on the text-style list: stays read-only
        self.assertTrue(r["readOnly"])

    def test_a_system_member_of_an_app_value_names_the_value(self):
        """Step 14, #12: `Metrics.arrow.width` is CGSize's `width`, but the value is the app's `Metrics.arrow`."""
        self.names.answers["width"] = {"kind": "system"}
        r = self.one("Image(systemName: \"x\").frame(width: Metrics.arrow.width)", "Metrics.arrow.width")
        self.assertEqual((r["readOnly"], r["hint"]), (True, fields.R_PLAIN_FIELD.format(owner="Metrics.arrow")))

    # Names in the app (no build server, G9)
    def test_an_app_target_name_keeps_the_fixed_line(self):
        r = self.one("Image(systemName: \"x\").frame(width: imageSize)", "imageSize")
        self.assertEqual(r["hint"], names.APP_TARGET_LINE)

    def test_rows_are_ordered_editable_first(self):
        rows = fields.rows(fields.Cx(names=self.names, real=self.root / "V.swift", root=self.root, token_types=TOKENS,
                                     colours=COLOURS),
                           [{"id": "a", "kind": "expression", "text": "x", "line": 1, "column": 1},
                            {"id": "b", "kind": "literal", "text": "4", "line": 1, "column": 1, "family": "number"}])
        self.assertEqual([r["field"] for r in rows], ["b", "a"])


if __name__ == "__main__":
    unittest.main()
