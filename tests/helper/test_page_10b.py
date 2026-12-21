"""Slice 7 step 10b: the page's two fixes from step 9's run, read in `page.js` (it has no DOM test here)."""

import re
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "plugins/live-edit/page"
JS = (PAGE / "page.js").read_text()
CSS = (PAGE / "page.css").read_text()


def body(name: str) -> str:
    start = JS.index(f"function {name}(")
    return JS[start:JS.index("\n}\n", start)]


class LateProps(unittest.TestCase):
    def test_the_late_answer_is_drawn_without_asking_again(self):
        # Step 9's run: the redraw asked `/api/props` again, was late again, and the set never came.
        f = body("propsFor")
        self.assertIn("propsFor.late = { key: sel.key, p: usable(q)", f)
        self.assertLess(f.index("const c = propsFor.late"), f.index("api('/api/props'"))  # used before asking
        self.assertNotIn("redrawn", f)

    def test_ask_claude_stays_while_props_is_late(self):
        self.assertIn("const ui = P ? P.ui : propsFor.ui;", JS)
        self.assertIn("if (ui) F.appendChild(askButton(sel, ui));", JS)


class OnlyThisUse(unittest.TestCase):
    def test_hidden_until_the_count_even_next_to_other_items(self):
        self.assertIn("if (cls === 'onlyuse') b.hidden = true;", body("rowMenu"))
        self.assertIn("for (const w of document.querySelectorAll('#fields .onlyuse')) w.hidden = false;", JS)

    def test_not_on_an_override(self):
        line = next(l for l in JS.splitlines() if "!f.insert && f.modifier !== 'environment'" in l)
        self.assertTrue(re.search(r"!f\.readOnly && !f\.at", line))


class TabOrder(unittest.TestCase):
    def test_the_field_comes_before_its_menu(self):
        # The run: Tab reached ⋯ before the field on rows with extra menu items.
        f = body("fieldRow")
        self.assertNotIn("for (const [text, fn] of f.menuExtra || []) menu.add(text, fn);\n  const", f)
        self.assertGreaterEqual(f.count("extras();"), 2)


def media(width: int) -> str:
    start = CSS.index(f"@media (max-width: {width}px) {{")
    return CSS[start:CSS.index("\n}\n", start)]


class NarrowPanel(unittest.TestCase):
    """The run's 301 pt checks: nothing past the right edge, and nothing squeezed into the value column."""

    def test_long_names_wrap(self):
        self.assertRegex(CSS, r"\.hint \{[^}]*overflow-wrap: anywhere")

    def test_the_other_place_takes_the_whole_row(self):
        # Slice 8 step 5: wide, the inset panel spans the value and ⋯ columns; narrow, the whole row.
        self.assertRegex(CSS, r"\.field > \.alt \{ grid-column: 2 / 4;")
        self.assertIn(".field > .alt { grid-column: 1 / -1; }", media(380))

    def test_the_scope_list_cannot_widen_its_box(self):
        self.assertRegex(CSS, r"\.scopebox \{[^}]*grid-template-columns: minmax\(0, 1fr\)")

    def test_side_rows_take_the_whole_row_when_narrow(self):
        # Specific enough to beat `details.folded .field`'s zero padding, which put Offset x/y 12 px off.
        self.assertIn(".fields .field > .field { grid-column: 1 / -1;", media(520))

    def test_the_rebuild_mark_keeps_send_on_screen(self):
        self.assertRegex(CSS, r"#askRebuild \{[^}]*white-space: nowrap")  # one line by Send when there's room
        narrow = media(380)
        self.assertIn(".compose-foot:has(> #askRebuild:not([hidden])) { flex-wrap: wrap; }", narrow)
        self.assertIn("#askRebuild { flex: 1 0 100%; order: -1; white-space: normal;", narrow)


if __name__ == "__main__":
    unittest.main()
