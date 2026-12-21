"""Plan 5 step 14 (U1, U2 in part): following a parameter to the caller's argument. The generator's leaves and SourceKit-LSP
are fakes shaped like their real answers (`live-edit-gen splice fields`, `Names.classify`), so this runs without Xcode;
the census and the hand-read trails on the trial are the step's own check, on the Mac."""
import os
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import fields, follow, inits, names

CARD = """struct Card: View {
    let title: String
    var tint: Color = .accent
    var body: some View { Text(title).foregroundStyle(tint) }
}
"""
ROW = """struct Row: View {
    let heading: String
    var body: some View { Card(title: heading) }
}
"""
MODEL = "struct Item {\n    let name: String\n}\n"


def leaf(lid, modifier, label, kind, text, line=3, column=27, **more):
    out = {"id": lid, "modifier": modifier, "modifierIndex": 0 if lid.startswith("@0.") else 1, "label": label,
           "path": "", "kind": kind, "text": text, "start": 0, "end": len(text), "line": line, "column": column}
    if kind in ("name", "member"):
        out.update(nameLine=line, nameColumn=column)
    out.update(more)
    return out


class FakeNames:
    def __init__(self, root: Path):
        for name, text in (("Card.swift", CARD), ("Row.swift", ROW), ("Item.swift", MODEL)):
            (root / name).write_text(text)
        self.answers = {
            "title": {"kind": "other", "definedIn": "Card.swift", "line": 2, "declaration": "let title: String"},
            "tint": {"kind": "other", "definedIn": "Card.swift", "line": 3, "declaration": "var tint: Color = .accent"},
            "heading": {"kind": "other", "definedIn": "Row.swift", "line": 2, "declaration": "let heading: String"},
            "name": {"kind": "other", "definedIn": "Item.swift", "line": 2, "declaration": "let name: String"},
            "item": {"kind": "other", "declaration": "func tile(for item: Item) -> some View {"},
            "featured": {"kind": "app", "reason": names.APP_TARGET_LINE},
        }

    def classify(self, path, line, col, name):
        return dict(self.answers.get(name, {"kind": "unknown", "reason": names.APP_TARGET_LINE}))


def entry(name, path, line, enclosing="Screen.body"):
    return {"key": f"App/{path}:{line}:5", "path": path, "line": line, "column": 5, "name": name, "enclosing": enclosing}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.names = FakeNames(self.root)
        self.at = {}  # (path, line) -> leaves

    def tearDown(self):
        self.tmp.cleanup()

    def cx(self, rel="Card.swift"):
        return fields.Cx(names=self.names, real=self.root / rel, root=self.root)

    def leaves_at(self, path, line, column):
        return self.at.get((path, line))

    def start(self, name="title"):
        r = fields.row(self.cx(), leaf("@0.Text.0", "Text", None, "name", name, line=4))
        self.assertTrue(r.get("parameter"), r)
        return r

    def run_follow(self, r, ancestors, **kw):
        return follow.follow(r, ancestors, self.leaves_at, lambda rel: self.cx(rel), **kw)



class FollowTests(Base):
    def test_the_parameter_row_names_its_owner_and_name(self):
        r = self.start()
        self.assertEqual((r["owner"], r["paramName"]), ("Card", "title"))
        self.assertEqual(r["hint"], fields.R_PARAMETER.format(owner="Card"))

    def test_two_hops_reach_a_literal_and_the_edit_lands_at_that_call(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "heading")]
        self.at[("Screen.swift", 9)] = [leaf("@0.Row.0", "Row", "heading", "string", '"Today"', line=9)]
        ancestors = [entry("VStack", "Card.swift", 4), entry("Card", "Row.swift", 3, "Row.body"),
                     entry("ScrollView", "Screen.swift", 7), entry("Row", "Screen.swift", 9)]
        out = self.run_follow(self.start(), ancestors)
        self.assertFalse(out["readOnly"], out)
        self.assertEqual(out["control"], "text")
        self.assertEqual(out["old"], "Today")
        self.assertEqual(out["at"], {"path": "Screen.swift", "line": 9, "column": 5, "field": "@0.Row.0"})
        self.assertEqual(out["usedAt"]["text"], "Used at Screen.swift:9")
        self.assertEqual([t["owner"] for t in out["trail"]], ["Card", "Row"])
        self.assertEqual(out["hops"], 2)

    def test_a_number_argument_gets_the_number_row(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "literal", "12")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertEqual((out["control"], out["value"], out["readOnly"]), ("number", 12, False))

    def test_generic_and_qualified_calls_match_the_owner(self):
        self.assertEqual(follow.base_name("DesignSystem.Card<Text>"), "Card")
        self.at[("Row.swift", 3)] = [leaf("@0.DesignSystem.Card.0", "DesignSystem.Card", "title", "literal", "1")]
        out = self.run_follow(self.start(), [entry("DesignSystem.Card", "Row.swift", 3)])
        self.assertFalse(out["readOnly"])

    def test_data_stops_read_only_with_its_reason(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "member", "item.name")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertTrue(out["readOnly"])
        self.assertEqual(out["hint"], fields.R_PLAIN_FIELD.format(owner="Item"))
        self.assertEqual(out["usedAt"]["path"], "Row.swift")

    def test_an_expression_stops(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "call", "name.uppercased()")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], fields.R_CALL)

    def test_the_default_value_stops(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "heading")]
        out = self.run_follow(self.start("tint"), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_DEFAULT.format(owner="Card", name="tint"))

    def test_an_argument_missing_without_a_default_is_a_custom_init(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "text", "name", "heading")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_CUSTOM_INIT.format(owner="Card", name="title"))

    def test_no_call_of_the_owner_among_the_ancestors(self):
        out = self.run_follow(self.start(), [entry("VStack", "Card.swift", 4)])
        self.assertEqual(out["hint"], follow.R_NOT_ON_SCREEN.format(owner="Card"))
        self.assertEqual(out["trail"], [])

    def test_a_view_built_in_a_helper_function_stops_there(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "item")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3, "Row.tile")])
        self.assertEqual(out["hint"], follow.R_OUTSIDE.format(member="tile"))

    def test_a_case_or_static_member_asks_claude(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "member", ".featured")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_CASE)
        self.assertTrue(out["askClaude"])

    def test_the_budget_runs_out(self):
        t = iter([0.0, 16.0, 16.0, 16.0])
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)], clock=lambda: next(t))
        self.assertEqual(out["hint"], follow.R_TIMEOUT)
        self.assertTrue(out["retry"])

    def test_eight_hops_at_most(self):
        # Card(title: title) nine times up: each call passes its own parameter on.
        self.names.answers["title"] = {"kind": "other", "definedIn": "Card.swift", "line": 2, "declaration": "let title: String"}
        ancestors = []
        for i in range(10):
            self.at[(f"C{i}.swift", 1)] = [leaf("@0.Card.0", "Card", "title", "name", "title", line=1)]
            ancestors.append(entry("Card", f"C{i}.swift", 1, "Card.body"))
        out = self.run_follow(self.start(), ancestors)
        self.assertEqual(out["hint"], follow.R_HOPS)
        self.assertEqual(out["hops"], follow.MAX_HOPS)

    def test_follow_rows_keeps_other_rows_and_puts_editable_first(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "literal", "3")]
        other = {"field": "@1.padding.0", "readOnly": True, "label": "Padding"}
        logged = []
        out = follow.follow_rows([other, self.start()], [entry("Card", "Row.swift", 3)], self.leaves_at,
                                 lambda rel: self.cx(rel), log=logged.append)
        self.assertEqual(out[0]["selectedField"], "@0.Text.0")
        self.assertEqual(out[0]["label"], "Text")
        self.assertFalse(out[0]["readOnly"])
        self.assertIs(out[1], other)
        self.assertEqual(logged[0]["follow"], "Card.title")
        self.assertTrue(logged[0]["reached"])

    def test_one_budget_per_selection(self):
        ticks = iter([0.0, 0.0, 20.0, 20.0, 20.0, 20.0])
        a, b = self.start(), self.start()
        logged = []
        out = follow.follow_rows([a, b], [], self.leaves_at, lambda rel: self.cx(rel), clock=lambda: next(ticks),
                                 log=logged.append)
        self.assertEqual([r["hint"] for r in out], [follow.R_NOT_ON_SCREEN.format(owner="Card"), follow.R_TIMEOUT])
        self.assertEqual([x["hint"] for x in logged], [follow.R_NOT_ON_SCREEN.format(owner="Card"), follow.R_TIMEOUT])
        self.assertEqual((logged[1]["follow"], logged[1]["reached"]), ("Card.title", False))


CUSTOM = """struct Card: View {
    let title: String
    var tint: Color = .accent
    @State private var count: Int

    init(_ text: String, tint: Color = .red) {
        self.title = text
        self.tint = tint
        _count = State(initialValue: 0)
    }

    init(heading: String, count: Int, action: @escaping () -> Void = {}, note: String) {
        title = heading.uppercased()
        _count = State(initialValue: count)
    }

    var body: some View { Text(title).foregroundStyle(tint) }
}
"""


class InitTests(Base):
    """Following through the owner's own inits (the plan's init cache)."""

    def setUp(self):
        super().setUp()
        (self.root / "Card.swift").write_text(CUSTOM)
        self.names.answers["count"] = {"kind": "other", "definedIn": "Card.swift", "line": 4,
                                       "declaration": "@State private var count: Int"}

    def test_the_inits_are_read_with_their_parameters_and_assignments(self):
        found = inits.parse_inits(CUSTOM, "Card")
        self.assertEqual([i.line for i in found], [6, 12])
        self.assertEqual([(p.label, p.name, p.has_default, p.closure) for p in found[1].params],
                         [("heading", "heading", False, False), ("count", "count", False, False),
                          ("action", "action", True, True), ("note", "note", False, False)])
        self.assertEqual(found[0].sets, {"title": "text", "tint": "tint", "count": "State(initialValue: 0)"})
        self.assertIsNone(inits.parse_inits(CUSTOM, "Row"))

    def test_an_unlabelled_argument_reaches_through_the_init(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", None, "string", '"Today"')]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertFalse(out["readOnly"], out)
        self.assertEqual((out["old"], out["at"]["field"]), ("Today", "@0.Card.0"))

    def test_a_parameter_passed_on_keeps_following(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", None, "name", "heading")]
        self.at[("Screen.swift", 9)] = [leaf("@0.Row.0", "Row", "heading", "literal", "1", line=9)]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3), entry("Row", "Screen.swift", 9)])
        self.assertFalse(out["readOnly"], out)
        self.assertEqual(out["hops"], 2)

    def test_a_left_out_default_parameter_is_the_default(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", None, "string", '"Today"')]
        out = self.run_follow(self.start("tint"), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_DEFAULT.format(owner="Card", name="tint"))

    def test_a_computed_assignment_stops(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "heading", "string", '"a"'),
                                     leaf("@0.Card.1", "Card", "count", "literal", "2"),
                                     leaf("@0.Card.3", "Card", "note", "string", '"n"')]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_INIT_EXPR.format(owner="Card", name="title"))

    def test_state_initial_value_and_a_closure_gap(self):
        # Card(heading:count:action:note:) with `action: { }` written out: the leaves skip index 2.
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "heading", "string", '"a"'),
                                     leaf("@0.Card.1", "Card", "count", "literal", "2"),
                                     leaf("@0.Card.3", "Card", "note", "string", '"n"')]
        r = fields.row(self.cx(), leaf("@0.Text.0", "Text", None, "name", "count", line=4))
        r.update(parameter=True, owner="Card", paramName="count")
        out = self.run_follow(r, [entry("Card", "Row.swift", 3)])
        self.assertFalse(out["readOnly"], out)
        self.assertEqual((out["value"], out["at"]["field"]), (2, "@0.Card.1"))

    def test_several_inits_fit_and_references_decide(self):
        (self.root / "Card.swift").write_text(CUSTOM.replace("    var body", "    init(_ n: Int) { title = \"\\(n)\" }\n\n    var body"))
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", None, "string", '"Today"')]
        ancestors = [entry("Card", "Row.swift", 3)]
        out = self.run_follow(self.start(), ancestors)
        self.assertEqual(out["hint"], follow.R_CUSTOM_INIT.format(owner="Card", name="title"))  # no references here
        self.names.references = lambda path, line, col: [{"path": "Row.swift", "line": 3}] if line == 6 else []
        out = self.run_follow(self.start(), ancestors)
        self.assertFalse(out["readOnly"], out)

    def test_the_cache_drops_a_changed_file(self):
        f = self.root / "Card.swift"
        self.assertEqual(len(inits.inits_of(f, "Card")), 2)
        f.write_text(CARD)
        os.utime(f, ns=(1, 1))
        self.assertEqual(inits.inits_of(f, "Card"), [])


    def test_an_init_handing_on_through_self_init_is_followed(self):
        # `OptionsRow`: a convenience init passes its parameter on to the init that sets the property.
        (self.root / "Card.swift").write_text(CUSTOM.replace(
            "    var body", "    init(label: String) {\n        self.init(label, tint: .blue)\n    }\n\n    var body"))
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "label", "string", '"Today"')]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertFalse(out["readOnly"], out)
        self.assertEqual((out["old"], out["at"]["field"]), ("Today", "@0.Card.0"))
        out = self.run_follow(self.start("tint"), [entry("Card", "Row.swift", 3)])
        self.assertEqual(out["hint"], follow.R_INIT_EXPR.format(owner="Card", name="tint"))  # `.blue`, fixed in the init


class ReRunTests(Base):
    """The step 14 re-run's wrong trails."""

    def test_a_bool_literal_is_a_value(self):
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "bool", "false")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3)])
        self.assertFalse(out["readOnly"], out)
        self.assertEqual(out["control"], "system")
        self.assertEqual(fields.allowed(out, "true"), None)
        self.assertIsNotNone(fields.allowed(out, "maybe"))

    def test_a_local_in_another_member_is_not_built_outside(self):
        self.names.answers["rows"] = {"kind": "other", "definedIn": "Row.swift", "line": 2,
                                      "declaration": "let rows = model.rows(for: day)"}
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "rows")]
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3, "Row.content")])
        self.assertNotEqual(out["hint"], follow.R_OUTSIDE.format(member="content"))
        self.assertTrue(out["readOnly"])

    def test_a_computed_property_is_not_a_parameter(self):
        self.assertTrue(fields.computed("private var selectionInk: Color {"))
        self.assertFalse(fields.computed("var tint: Color = .accent"))
        self.assertFalse(fields.computed("var x: Int = 0 { didSet { y() } }"))
        self.assertFalse(fields.computed("let title: String"))
        (self.root / "Card.swift").write_text(CARD.replace("    var body", "    private var ink: Color { tint }\n    var body"))
        self.names.answers["ink"] = {"kind": "other", "definedIn": "Card.swift", "line": 4,
                                     "declaration": "private var ink: Color { tint }"}
        r = fields.row(self.cx(), leaf("@0.Text.0", "Text", None, "name", "ink", line=5))
        self.assertFalse(r.get("parameter"), r)


APP_SHELL = """struct Shell: View {
    let heading: String
    static let fixed = "x"

    var body: some View {
        Row(heading: heading)
        ForEach(items) { item in
            Row(heading: item)
        }
    }
}
"""
LOCAL = """struct Holder: View {
    var body: some View {
        let built = Card(
            title: "Today"
        )
        .padding(4)
        if flag {
            built.bold()
        } else {
            built
        }
    }
}
"""
HELPER = """struct List: View {
    var body: some View { empty(symbol: "a", title: "Nothing yet") }

    private func empty(
        symbol: String, title: String, detail: String? = nil, button: String? = nil
    ) -> some View {
        Card(title: title)
    }
}
"""


RIBBON = """struct Panel: View {
    let model: InboxModel

    var body: some View {
        SwiftUI.TimelineView(.everyMinute) { context in
            Ribbon(
                isToday: model.isToday, now: context.date,
                offset: TimeZone.current.secondsFromGMT(for: context.date))
        }
    }
}
"""


class LeftoverTests(Base):
    """Step 14's leftovers: app-target names read by syntax, views built into locals, a helper's parameter list."""

    def test_an_app_target_name_that_is_a_views_property_is_followed_on(self):
        (self.root / "Shell.swift").write_text(APP_SHELL)
        self.names.answers["heading"] = {"kind": "app", "reason": names.APP_TARGET_LINE}
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "heading")]
        self.at[("Shell.swift", 6)] = [leaf("@0.Row.0", "Row", "heading", "name", "heading", line=6, column=22)]
        self.at[("Screen.swift", 2)] = [leaf("@0.Shell.0", "Shell", "heading", "string", '"Hi"', line=2)]
        # Row.swift's `heading` is placed by the index; Shell.swift's isn't (the app target).
        real = self.names.classify
        self.names.classify = lambda path, line, col, name: (
            {"kind": "other", "definedIn": "Row.swift", "line": 2, "declaration": "let heading: String"}
            if path.endswith("Row.swift") else real(path, line, col, name))
        ancestors = [entry("Card", "Row.swift", 3, "Row.body"), entry("Row", "Shell.swift", 6, "Shell.body"),
                     entry("Shell", "Screen.swift", 2)]
        out = self.run_follow(self.start(), ancestors)
        self.assertFalse(out["readOnly"], out)
        self.assertEqual((out["old"], out["hops"]), ("Hi", 3))

    def test_an_app_target_closure_parameter_is_data(self):
        (self.root / "Shell.swift").write_text(APP_SHELL)
        self.at[("Row.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "name", "heading")]
        self.at[("Shell.swift", 8)] = [leaf("@0.Row.0", "Row", "heading", "name", "item", line=8, column=26)]
        self.names.classify = lambda path, line, col, name: (
            {"kind": "other", "definedIn": "Row.swift", "line": 2, "declaration": "let heading: String"}
            if path.endswith("Row.swift") else {"kind": "app", "reason": names.APP_TARGET_LINE})
        out = self.run_follow(self.start(), [entry("Card", "Row.swift", 3, "Row.body"), entry("Row", "Shell.swift", 8, "Shell.body")])
        self.assertTrue(out["readOnly"])
        self.assertEqual(out["hint"], fields.R_DATA)
        self.assertEqual((out["class"]["by"], out["class"]["scope"]), ("syntax", "closure"))

    def test_an_app_target_static_keeps_the_app_line(self):
        (self.root / "Shell.swift").write_text(APP_SHELL)
        r = fields.row(fields.Cx(names=self.names, real=self.root / "Shell.swift", root=self.root),
                       leaf("@0.Row.0", "Row", "heading", "name", "fixed", line=6, column=22))
        self.assertEqual(r["hint"], names.APP_TARGET_LINE)

    def test_a_view_built_into_a_local_is_followed_from_its_call(self):
        (self.root / "Holder.swift").write_text(LOCAL)
        self.at[("Holder.swift", 3)] = [leaf("@0.Card.0", "Card", "title", "string", '"Today"', line=4)]
        ancestors = [entry("VStack", "Card.swift", 4), {**entry("built", "Holder.swift", 8, "Holder.body"), "column": 13}]
        out = self.run_follow(self.start(), ancestors)
        self.assertFalse(out["readOnly"], out)
        self.assertEqual(out["at"], {"path": "Holder.swift", "line": 3, "column": 21, "field": "@0.Card.0"})
        self.assertEqual(out["usedAt"]["text"], "Used at Holder.swift:3")

    def test_a_local_built_from_another_view_is_not_taken(self):
        (self.root / "Holder.swift").write_text(LOCAL)
        r = self.start()
        r["owner"] = "Badge"
        out = self.run_follow(r, [{**entry("built", "Holder.swift", 8, "Holder.body"), "column": 13}])
        self.assertEqual(out["hint"], follow.R_NOT_ON_SCREEN.format(owner="Badge"))

    def test_a_helpers_parameter_over_lines_with_defaults_is_built_outside(self):
        (self.root / "List.swift").write_text(HELPER)
        self.names.answers["title"] = {"kind": "other", "definedIn": "Card.swift", "line": 2, "declaration": "let title: String"}
        real = self.names.classify
        self.names.classify = lambda path, line, col, name: (
            {"kind": "other", "definedIn": "List.swift", "line": 5,
             "declaration": "symbol: String, title: String, detail: String? = nil, button: String? = nil"}
            if path.endswith("List.swift") else real(path, line, col, name))
        self.at[("List.swift", 7)] = [leaf("@0.Card.0", "Card", "title", "name", "title", line=7, column=21)]
        out = self.run_follow(self.start(), [entry("Card", "List.swift", 7, "List.empty")])
        self.assertEqual(out["hint"], follow.R_OUTSIDE.format(member="empty"))

    def test_a_closure_given_in_a_helper_is_built_outside_not_its_own_init(self):
        # The census's `InboxList.viewDetails`: `InboxPanelContent(…, viewDetails: { … })` in `view(isActive:)`, a view
        # with no init of its own; the closure isn't a leaf.
        self.at[("Page.swift", 4)] = [leaf("@0.Card.1", "Card", "tint", "member", ".red", line=4)]
        out = self.run_follow(self.start(), [entry("Card", "Page.swift", 4, "Page.view")])
        self.assertEqual(out["hint"], follow.R_OUTSIDE.format(member="view"))
        out = self.run_follow(self.start(), [entry("Card", "Page.swift", 4, "Page.body")])
        self.assertEqual(out["hint"], follow.R_CUSTOM_INIT.format(owner="Card", name="title"))

    def ribbon_row(self, text):
        (self.root / "Panel.swift").write_text(RIBBON)
        line = RIBBON.split("\n")[6] if "Zone" not in text else RIBBON.split("\n")[7]
        no = 7 if "Zone" not in text else 8
        name = text.split("(")[0].split(".")[-1]
        col = line.index(text) + len(text.split("(")[0]) - len(name) + 1
        return fields.row(fields.Cx(names=self.names, real=self.root / "Panel.swift", root=self.root),
                          leaf("@0.Ribbon.0", "Ribbon", "x", "member", text, line=no, column=col))

    def test_a_method_passed_as_a_function_is_worded_as_a_method(self):
        # Plan 6 step 8, the slice 5 finding: `openProject: projects.open` said "a field of `ProjectsModel`".
        (self.root / "InboxModel.swift").write_text(
            "@Observable\nfinal class InboxModel {\n    var isToday = true\n    func isToday(at d: Date) -> Bool { true }\n}\n")
        fields._METHODS.clear()
        self.assertEqual(self.ribbon_row("model.isToday")["hint"], fields.R_METHOD.format(owner="InboxModel"))
        (self.root / "InboxModel.swift").write_text("final class InboxModel {\n    var isToday = true\n}\n")
        fields._METHODS.clear()
        self.assertEqual(self.ribbon_row("model.isToday")["hint"], fields.R_PLAIN_FIELD.format(owner="InboxModel"))

    def test_app_target_members_are_read_by_syntax(self):
        # The census's `ActivityRibbon` rows: a field of the view's model, a closure parameter's member, a call.
        self.assertEqual(self.ribbon_row("model.isToday")["hint"], fields.R_PLAIN_FIELD.format(owner="InboxModel"))
        self.assertEqual(self.ribbon_row("context.date")["hint"], fields.R_DATA)
        self.assertEqual(self.ribbon_row("TimeZone.current.secondsFromGMT(for: context.date)")["hint"], fields.R_CALL)
        # The generator's leaf there is the call's receiver, with the call as its parent (the Mac re-check on 90c1cfd).
        call = "TimeZone.current.secondsFromGMT(for: context.date)"
        (self.root / "Panel.swift").write_text(RIBBON)
        col = RIBBON.split("\n")[7].index("current") + 1
        r = fields.row(fields.Cx(names=self.names, real=self.root / "Panel.swift", root=self.root),
                       leaf("@0.Ribbon.2", "Ribbon", "offset", "member", "TimeZone.current", line=8, column=col,
                            parents=[{"kind": "call", "text": call, "fixed": "TimeZone.current.secondsFromGMT"}]))
        self.assertEqual(r["hint"], fields.R_CALL)


if __name__ == "__main__":
    unittest.main()
