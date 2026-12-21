"""Slice 10 step 14: after a reload the page lost its key, and its status line ("This page opens from the link Claude gives.
… or ask Claude to reopen the panel.") was cut off in a narrow Browser pane. A status in trouble now wraps; read in
`page.css` (it has no DOM test here)."""

import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[2] / "plugins/live-edit/page"
CSS = (PAGE / "page.css").read_text()
JS = (PAGE / "page.js").read_text()


class StatusWraps(unittest.TestCase):
    def test_a_bad_status_wraps_and_the_bar_grows(self):
        self.assertIn('.bar:has(#chipApp[data-state="bad"]) { height: auto; min-height: 36px; }', CSS)
        self.assertIn('.bar:has(#chipApp[data-state="bad"]) .cell { height: auto; }', CSS)  # the other cells stay centred
        self.assertIn('#chipApp[data-state="bad"] { white-space: normal; text-align: left; }', CSS)
        self.assertIn('#chipApp[data-state="bad"] > span:last-child { overflow: visible; text-overflow: clip;', CSS)

    def test_the_lost_link_line_is_a_bad_status(self):
        line = next(l for l in JS.splitlines() if "key missing or wrong" in l and "NO_LINK" in l)
        self.assertIn("'bad')", line)

    def test_the_sentence_is_unchanged(self):
        self.assertIn("const NO_LINK = 'This page opens from the link Claude gives. Run /swift-live-edit:run in your project, or ask "
                      "Claude to reopen the panel.';", JS)


if __name__ == "__main__":
    unittest.main()
