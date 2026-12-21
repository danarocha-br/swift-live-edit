"""Plan 6 step 7: H5, the call first ("Definition: `<file>:<line>`" on a component as used here), and "Still following…"
(the rows at once, the parameter rows followed after). Fakes for the generator and the follow; no app, no Xcode."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper.edits import Edits
from helper.follow import STILL

ROW = "import SwiftUI\n\nstruct OptionsRow: View {\n    let title: String\n    var body: some View { Text(title) }\n}\n"
SCREEN = "struct SettingsView: View {\n    var body: some View {\n        OptionsRow(title: \"Sound\")\n    }\n}\n"


class Fake:
    """An `Edits` with only what `fields`, `fields_follow` and `definition` use."""

    def __init__(self, root: Path, rows: list[dict], followed: list[dict]):
        (root / "UI").mkdir()
        (root / "UI/OptionsRow.swift").write_text(ROW)
        (root / "SettingsView.swift").write_text(SCREEN)
        gen = root / "gen"
        gen.mkdir()
        (gen / "components.json").write_text(json.dumps({"App/OptionsRow.swift": "Component: folder `UI`"}))
        (gen / "options.json").write_text(json.dumps({"appModule": "App"}))
        manifest = root / "manifest.json"
        manifest.write_text(json.dumps({
            "k1": {"path": "SettingsView.swift", "line": 3, "column": 9, "name": "OptionsRow", "enclosing": "SettingsView.body"},
            "k2": {"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "name": "Text", "enclosing": "OptionsRow.body"},
            "k3": {"path": "SettingsView.swift", "line": 2, "column": 5, "name": "VStack", "enclosing": "SettingsView.body"},
        }))
        self.c = SimpleNamespace(worktree=root, manifest=manifest, gen_state=gen)
        self.clock = SimpleNamespace(arm=lambda: None)
        self.live = None
        self.rows = rows
        self.followed = followed
        self.rows_calls = 0
        self.follow_calls = []
        self._asking = 0  # slice 9 step 14: a pick under way, which the warm-up gives way to
        self._ask_lock = threading.Lock()

    def ctx(self):
        return self.c

    def rows_for(self, ctx, rel, line, column):
        self.rows_calls += 1
        return {"ok": True, "name": "x", "fields": [dict(r) for r in self.rows]}

    def follow(self, ctx, rows, keys):
        self.follow_calls.append(([r["field"] for r in rows], keys))
        return [dict(f) for f in self.followed]

    fields = Edits.fields
    _fields = Edits._fields
    _user_ask = Edits._user_ask
    fields_follow = Edits.fields_follow
    definition = Edits.definition
    decorate = Edits.decorate


PARAM = {"field": "@0.0", "label": "Title", "parameter": True, "owner": "OptionsRow", "paramName": "title",
         "readOnly": False, "old": "title"}
PLAIN = {"field": "@1.0", "label": "Padding", "readOnly": False, "old": "8"}


class CallFirstTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_component_as_used_here_names_its_definition_and_rule(self):
        e = Fake(self.root, [PLAIN], [])
        r = e.fields({"path": "SettingsView.swift", "line": 3, "column": 9, "key": "k1"})
        self.assertEqual(r["definition"]["text"], "Definition: `UI/OptionsRow.swift:3`")
        self.assertEqual((r["definition"]["path"], r["definition"]["line"]), ("UI/OptionsRow.swift", 3))
        self.assertEqual(r["component"], "Component: folder `UI`")  # the definition's rule: the call's file has none
        self.assertEqual(r["fields"], [PLAIN])  # the call's own rows

    def test_a_view_of_the_screen_or_inside_the_definition_has_none(self):
        e = Fake(self.root, [PLAIN], [])
        for key, path in (("k3", "SettingsView.swift"), ("k2", "UI/OptionsRow.swift")):
            r = e.fields({"path": path, "line": 1, "column": 1, "key": key})
            self.assertNotIn("definition", r, key)

    def test_deferred_rows_come_at_once_and_the_follow_after(self):
        reached = dict(PARAM, parameter=False, selectedField="@0.0", old='"Sound"', at={"path": "SettingsView.swift"})
        e = Fake(self.root, [PARAM, PLAIN], [reached])
        r = e.fields({"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "key": "k2", "keys": ["k1"], "defer": True})
        self.assertTrue(r["following"])
        pending = r["fields"][0]
        self.assertTrue(pending["pending"])
        self.assertEqual(pending["hint"], STILL)
        self.assertEqual(r["fields"][1], PLAIN)
        self.assertEqual(e.follow_calls, [])  # nothing followed yet
        f = e.fields_follow({"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "keys": ["k1"]})
        self.assertEqual(f["fields"], [reached])
        self.assertEqual(e.follow_calls, [(["@0.0"], ["k1"])])
        self.assertEqual(e.rows_calls, 1)  # the second half reuses the rows

    def test_a_changed_file_reads_the_rows_again(self):
        e = Fake(self.root, [PARAM], [dict(PARAM, readOnly=True, selectedField="@0.0", hint="Couldn't follow this in 15 s")])
        e.fields({"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "key": "k2", "keys": ["k1"], "defer": True})
        p = self.root / "UI/OptionsRow.swift"
        p.write_text(ROW + "\n")
        import os
        st = p.stat()
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
        f = e.fields_follow({"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "keys": ["k1"]})
        self.assertEqual(e.rows_calls, 2)
        self.assertEqual(f["fields"][0]["hint"], "Couldn't follow this in 15 s")

    def test_without_defer_the_follow_runs_as_before(self):
        reached = dict(PARAM, parameter=False, selectedField="@0.0")
        e = Fake(self.root, [PARAM], [reached])
        r = e.fields({"path": "UI/OptionsRow.swift", "line": 5, "column": 27, "key": "k2", "keys": ["k1"]})
        self.assertNotIn("following", r)
        self.assertEqual(r["fields"], [reached])


class MetricTests(unittest.TestCase):
    def test_only_this_use_is_refused_on_a_metrics_constant(self):
        # Plan 6 step 8: §6.3 is about a component's own values; a shared `*Metrics` constant isn't one.
        with tempfile.TemporaryDirectory() as d:
            e = Fake(Path(d), [{"field": "=M.swift:2:gap", "kind": "metric", "readOnly": False, "old": "8"}], [])
            e.prepare = Edits.prepare.__get__(e)
            e._survey = None
            r = e.prepare({"kind": "only-this-use", "field": "=M.swift:2:gap",
                           "selection": {"path": "SettingsView.swift", "line": 3, "column": 9}})
            self.assertFalse(r["ok"])
            self.assertIn("Metrics", r["error"])


if __name__ == "__main__":
    unittest.main()
