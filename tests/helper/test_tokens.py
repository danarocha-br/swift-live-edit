"""Plan 4 step 13 (§12.4 item 5): the token line by spec 9.10's syntax fallback, on fixtures shaped like Maccy and Tidepool."""
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import tokens

POPUP = """class Popup {
  static let verticalSeparatorPadding = 6.0
  static let horizontalPadding: CGFloat = 5
  static let cornerRadius: CGFloat = if #available(macOS 26.0, *) {
    7
  } else {
    4
  }
  static let title = "not a token"
  var state = 1
}
"""
VIEW_A = "struct A: View { var body: some View { Text(\"a\").padding(Popup.horizontalPadding) } }\n"
VIEW_B = "struct B: View { var body: some View { Text(\"b\").cornerRadius(Popup.cornerRadius).padding(Popup.verticalSeparatorPadding) } }\n"
COLORS = "extension Color {\n  static let ink = Color(white: 0.1)\n  static let paper = Color.white\n  static let line = Color.gray\n}\n"
SPACE = "enum Space {\n  static let s3: CGFloat = 12\n  static let s4: CGFloat = 16\n}\n"
SPACE_USE = "struct V: View { var body: some View { Text(\"v\").padding(Space.s4) } }\n"


def metrics_view(name: str, modifier: str, side: int, check: int, prefix: str = "") -> str:
    """A view with its own `Metrics` enum, shaped like Tidepool's `private enum Metrics` in `StatusChip.swift`."""
    return (f"{prefix}struct {name}: View {{\n"
            f"  {modifier}enum Metrics {{\n    static let side: CGFloat = {side}\n    static let check: CGFloat = {check}\n  }}\n"
            f"  var body: some View {{ Text(\"{name}\").padding(Metrics.side).frame(width: Metrics.check) }}\n}}\n")


class TokenLineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, files: dict[str, str]):
        for rel, text in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return tokens.survey(self.root, ["App/**"])

    def views(self, text: str, n: int = 5) -> dict[str, str]:
        return {f"App/V{i}.swift": text for i in range(n)}

    def test_a_maccy_shaped_type_is_found_by_the_syntax_fallback(self):
        s = self.write({"App/Popup.swift": POPUP, **self.views(VIEW_A, 3), "App/B.swift": VIEW_B, "App/C.swift": VIEW_B})
        self.assertEqual(s["line"], "Found 1 token type: Popup (3)")
        t = s["types"][0]
        self.assertEqual((t["files"], t["family"], t["file"]), (5, "spacing", "App/Popup.swift"))
        self.assertEqual(t["values"], {"verticalSeparatorPadding": 6.0, "horizontalPadding": 5.0})

    def test_used_from_four_files_is_a_metric_enum_not_a_token_type(self):
        """Plan 5 step 2: Tidepool's `IconTileMetrics` (2 files) and `CardRowMetrics` (3) were token types under "2 files"."""
        s = self.write({"App/Popup.swift": POPUP, **self.views(VIEW_A, 4)})
        self.assertEqual(s["line"], tokens.NONE_LINE)

    def test_two_constants_used_widely_are_enough(self):
        two = "enum TypeWeight {\n  static let regular: Font.Weight = .regular\n  static let semibold: Font.Weight = .semibold\n}\n"
        uses = "Text(\"a\").font(.ui(FontSize.body, weight: TypeWeight.semibold))\n"
        s = self.write({"App/T.swift": two, **self.views(uses)})
        self.assertEqual([(t["name"], t["family"]) for t in s["types"]], [("TypeWeight", "weight")])

    def test_one_constant_is_not_enough(self):
        one = "enum Gap {\n  static let s: CGFloat = 4\n}\n"
        s = self.write({"App/Gap.swift": one, **self.views("let a = Gap.s\n")})
        self.assertEqual(s["types"], [])

    def test_an_extension_on_color_counts_by_its_dot_names(self):
        uses = "Text(\"a\").foregroundStyle(.ink)\n"
        s = self.write({"App/Colors.swift": COLORS, **self.views(uses, 4), "App/B.swift": "x.fill(.paper)\n"})
        self.assertEqual(s["line"], "Found 1 token type: Color (3)")
        self.assertEqual(s["types"][0]["family"], "colour")

    def test_tests_and_the_runtime_folder_are_not_read(self):
        s = self.write({"App/Popup.swift": POPUP, **{f"App/LiveEditRuntime/A{i}.swift": VIEW_A for i in range(5)},
                        **{f"App/AppTests/B{i}.swift": VIEW_B for i in range(5)}})
        self.assertEqual(s["line"], tokens.NONE_LINE)

    def test_private_types_of_one_name_in_many_files_are_not_a_token_type(self):
        """Issue #4: Tidepool's 12 `private enum Metrics` (9 files) merged by name into one 63-member "spacing" type, so a
        padding of 16 was offered `Metrics.*` names private to other files and a padding of 10 lost its hardcoded mark."""
        s = self.write({"App/Space.swift": SPACE, "App/A.swift": SPACE_USE + metrics_view("A", "private ", 16, 10),
                        "App/B.swift": SPACE_USE + metrics_view("B", "fileprivate ", 12, 10),
                        **{f"App/V{i}.swift": SPACE_USE + "let x = Metrics.side\n" for i in range(3)}})
        self.assertEqual(s["line"], "Found 1 token type: Space (2)")
        self.assertEqual(s["types"][0]["values"], {"s3": 12.0, "s4": 16.0})

    def test_a_type_nested_in_a_private_type_is_private_too(self):
        s = self.write({f"App/M{i}.swift": metrics_view(f"M{i}", "", 16, 10, prefix="private ") for i in range(5)})
        self.assertEqual(s["line"], tokens.NONE_LINE)

    def test_a_brace_in_a_string_does_not_expose_a_nested_type(self):
        """A `}` inside a string is not the end of a private type, so the nested `Metrics` stays unnameable."""
        src = ("private struct Box {\n"
               "  static let sample = \"end }\"\n"
               "  enum Metrics {\n"
               "    static let side: CGFloat = 16\n"
               "    static let check: CGFloat = 10\n"
               "  }\n"
               "  var body: some View { Text(\"x\").padding(Metrics.side).frame(width: Metrics.check) }\n"
               "}\n")
        s = self.write({"App/Box.swift": src, **self.views("let x = Metrics.side\n")})
        self.assertEqual(s["line"], tokens.NONE_LINE)

    def test_a_brace_in_a_doc_comment_does_not_hide_a_later_public_type(self):
        """An unmatched `{` in a doc comment is not a scope, so it can't swallow a later public `Space`."""
        src = ("private struct Hidden {\n"
               "  /// The layout { stays open in this note\n"
               "  static let a: CGFloat = 1\n"
               "  static let b: CGFloat = 2\n"
               "}\n" + SPACE)
        s = self.write({"App/Space.swift": src, **self.views(SPACE_USE)})
        self.assertEqual(s["line"], "Found 1 token type: Space (2)")
        self.assertEqual(s["types"][0]["values"], {"s3": 12.0, "s4": 16.0})

    def test_same_named_types_in_two_files_stay_apart(self):
        """Keyed by declaration, not name: two visible `Metrics` keep their own file and values, instead of one merged type
        whose equal member names overwrite each other."""
        s = self.write({"App/A.swift": metrics_view("A", "", 16, 10), "App/B.swift": metrics_view("B", "", 12, 8),
                        **{f"App/V{i}.swift": "let x = Metrics.side\n" for i in range(3)}})
        found = sorted((t["file"], t["members"], t["values"]["side"], t["values"]["check"]) for t in s["types"])
        self.assertEqual(found, [("App/A.swift", 2, 16.0, 10.0), ("App/B.swift", 2, 12.0, 8.0)])

    def test_private_members_of_a_token_type_are_left_out(self):
        space = SPACE.replace("}\n", "  private static let hidden: CGFloat = 99\n  fileprivate static let other: CGFloat = 7\n}\n")
        s = self.write({"App/Space.swift": space, **self.views(SPACE_USE)})
        self.assertEqual((s["types"][0]["members"], s["types"][0]["values"]), (2, {"s3": 12.0, "s4": 16.0}))

    def test_extensions_on_color_still_merge_across_files_but_a_private_one_does_not_count(self):
        more = "extension Color {\n  static let accent = Color.blue\n}\nprivate extension Color {\n  static let mine = Color.red\n}\n"
        uses = "Text(\"a\").foregroundStyle(.ink).background(.accent)\n"
        s = self.write({"App/Colors.swift": COLORS, "App/More.swift": more, **self.views(uses)})
        self.assertEqual(s["line"], "Found 1 token type: Color (4)")

    def test_the_config_entry_wins_and_the_line_says_so(self):
        """Plan 5 step 8: spec 9.10 rule 1 before the syntax fallback."""
        self.write({"App/Popup.swift": POPUP, **self.views(VIEW_A)})
        s = tokens.survey(self.root, ["App/**"], [{"type": "Popup", "file": "App/Popup.swift", "family": "spacing"}])
        self.assertEqual(s["line"], "Found 1 token type in the config: Popup (3)")
        self.assertEqual((s["types"][0]["rule"], s["types"][0]["family"]), ("config", "spacing"))
        self.assertEqual(tokens.survey(self.root, ["App/**"], [])["types"][0]["rule"], "syntax")

class ColourListTests(unittest.TestCase):
    """`tokens.colours`, the list on every colour row (spec 6.2 "Lists")."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def colours(self, files: dict[str, str]) -> list[str]:
        for rel, text in files.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return [c["name"] for c in tokens.colours(self.root, ["App/**"])]

    def test_private_colours_are_not_offered(self):
        """Issue #4: Tidepool's `fileprivate static var textOnTop` (`SnapshotChart.swift:341`) was offered on every colour
        row, where it wouldn't compile."""
        chart = ("struct Chart: View { var body: some View { Text(\"c\").foregroundStyle(Color.textOnTop) } }\n"
                 "extension Color {\n  fileprivate static var textOnTop: Color { Color(dark: 0x000000FF, light: 0x111111FF) }\n"
                 "  private static let hidden = Color.red\n}\n"
                 "private extension ShapeStyle where Self == Color {\n  static var mine: Color { .blue }\n}\n")
        names = self.colours({"App/Colors.swift": COLORS, "App/Chart.swift": chart})
        self.assertEqual(names, [".ink", ".paper", ".line"])


if __name__ == "__main__":
    unittest.main()
