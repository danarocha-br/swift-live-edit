"""Slice 7 step 9 (7b): a request rule 40 left to Claude (a new parameter) says by Send that it needs a rebuild; the
others don't. The words are the helper's (`origin_edits.SEND_REBUILD`, a draft until the strings round)."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper import origin_edits
from helper.edits import Edits

ROW = {"prop": "gap", "label": "Gap", "group": "Layout", "set": "line", "value": "0",
       "origin": {"kind": "inside", "owner": "FilterChoice", "text": "In `FilterChoice` · FilterChoice.swift:10 · used 9 times"}}
SEL = {"path": "Page.swift", "line": 7, "column": 13, "key": "M/Page.swift:7:13", "name": "FilterChoice"}


class Fake:
    def __init__(self, root: Path):
        self.root = root
        self._survey = ([], [], [])

    def ctx(self):
        return SimpleNamespace(worktree=self.root)

    def ensure_index(self, ctx):
        return SimpleNamespace(report={"names": {"FilterChoice": {"uses": ["Page.swift:7:13", "Other.swift:4:9"]}}})

    def props(self, sel):
        return {"ok": True, "name": "FilterChoice", "props": [ROW]}

    def rows_for(self, ctx, rel, line, column):
        return {"fields": [{"field": "@0.0", "old": "8", "source": "8", "label": "Padding", "readOnly": False}]}

    def call_site(self, ctx, sel, keys):
        return {"type": "FilterChoice", "where": "Page.swift:7"}

    prepare = Edits.prepare
    prepare_row = Edits.prepare_row


class SendRebuild(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.e = Fake(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_this_use_from_a_row_needs_a_rebuild(self):
        r = self.e.prepare({"kind": "row", "prop": "gap", "only": True, "selection": SEL})
        self.assertTrue(r["ok"], r)
        self.assertIn(origin_edits.ASK_ONLY, r["text"])
        self.assertEqual(r["rebuild"], origin_edits.SEND_REBUILD)

    def test_a_plain_row_request_does_not(self):
        r = self.e.prepare({"kind": "row", "prop": "gap", "selection": SEL})
        self.assertTrue(r["ok"], r)
        self.assertNotIn(origin_edits.ASK_ONLY, r["text"])
        self.assertNotIn("rebuild", r)

    def test_only_this_use_on_a_field_needs_a_rebuild(self):
        r = self.e.prepare({"kind": "only-this-use", "field": "@0.0", "selection": SEL, "keys": []})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["rebuild"], origin_edits.SEND_REBUILD)

    def test_ask_claude_for_something_outside_the_set_does_not(self):
        r = self.e.prepare({"kind": "add:other", "selection": SEL})
        self.assertTrue(r["ok"], r)
        self.assertNotIn("rebuild", r)
        self.assertIn("Page.swift:7", r["text"])


class PageHasNoAddMenu(unittest.TestCase):
    def test_props_views_get_one_ask_claude_not_the_add_menu(self):
        # #9 §7: "+ Add" goes where the rows come from `props`; one "Ask Claude…" stays. Slice 8 step 5 (#18): the old menu
        # goes everywhere, so a view without props has no add row at all.
        js = (Path(__file__).resolve().parents[2] / "plugins/live-edit/page/page.js").read_text()
        self.assertIn("if (ui) F.appendChild(askButton(sel, ui));", js)  # step 10b: also while props is late
        self.assertNotIn("function addMenu(", js)
        self.assertIn("preparedRequest('add:other', sel)", js)
        self.assertIn("prepare(kind.split(':')[0], r.text, r.rebuild)", js)


if __name__ == "__main__":
    unittest.main()
