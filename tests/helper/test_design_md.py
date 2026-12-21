"""Slice 8 step 13: DESIGN.md carries every custom property of `page.css` with its values in both themes (tools/design-check)."""
import importlib.machinery
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_tool():
    path = str(ROOT / "tools/design-check")
    loader = importlib.machinery.SourceFileLoader("design_check", path)
    spec = importlib.util.spec_from_loader("design_check", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


TOOL = load_tool()
CSS = (ROOT / "plugins/live-edit/page/page.css").read_text()
MD = (ROOT / "DESIGN.md").read_text()

MINI_CSS = ":root { --a: #111111; --b: 4px; }\n@media (prefers-color-scheme: dark) { :root { --a: #eeeeee; } }\n"
MINI_MD = "| `--a` | `#111111` | `#eeeeee` | x |\n| `--b` | `4px` | same | y |\n"


class TestDesignMd(unittest.TestCase):
    def test_the_real_files_agree(self):
        self.assertEqual(TOOL.check(CSS, MD), [])

    def test_every_property_has_a_row(self):
        names = set(TOOL.declarations(CSS))
        self.assertGreaterEqual(len(names), 56)
        self.assertEqual(names - set(TOOL.table_rows(MD)), set())

    def test_the_check_passes_a_matching_pair(self):
        self.assertEqual(TOOL.check(MINI_CSS, MINI_MD), [])

    def test_a_missing_row_fails(self):
        problems = TOOL.check(MINI_CSS, MINI_MD.splitlines()[0] + "\n")
        self.assertTrue(any("--b" in p and "no row" in p for p in problems))

    def test_a_wrong_light_value_fails(self):
        problems = TOOL.check(MINI_CSS, MINI_MD.replace("`#111111`", "`#222222`"))
        self.assertTrue(any("--a" in p and "light" in p for p in problems))

    def test_a_wrong_dark_value_fails(self):
        problems = TOOL.check(MINI_CSS, MINI_MD.replace("`#eeeeee`", "`#dddddd`"))
        self.assertTrue(any("--a" in p and "dark" in p for p in problems))

    def test_same_is_wrong_where_the_dark_theme_overrides(self):
        problems = TOOL.check(MINI_CSS, MINI_MD.replace("`#eeeeee`", "same"))
        self.assertTrue(any("--a" in p and "dark" in p for p in problems))

    def test_a_dark_value_is_wrong_where_nothing_overrides(self):
        problems = TOOL.check(MINI_CSS, MINI_MD.replace("same", "`5px`"))
        self.assertTrue(any("--b" in p and "same" in p for p in problems))

    def test_a_row_for_a_property_the_css_dropped_fails(self):
        problems = TOOL.check(MINI_CSS, MINI_MD + "| `--gone` | `1px` | same | z |\n")
        self.assertTrue(any("--gone" in p for p in problems))

    def test_a_comment_is_not_a_declaration(self):
        css = MINI_CSS + "/* on the row's --tile: 3:1 */\n"
        self.assertNotIn("tile", TOOL.declarations(css))

    def test_a_front_matter_colour_must_match(self):
        md = '---\ncolors:\n  a: "#999999"\n---\n' + MINI_MD
        problems = TOOL.check(MINI_CSS, md)
        self.assertTrue(any("colors.a" in p for p in problems))

    def test_a_value_declared_in_a_media_query_is_a_dark_value(self):
        css = "#x { --tm: 6px; }\n@media (max-width: 380px) { #x { --tm: 4px; } }\n"
        self.assertEqual(TOOL.check(css, "| `--tm` | `6px` | `4px` at 380 pt | m |\n"), [])


if __name__ == "__main__":
    unittest.main()
