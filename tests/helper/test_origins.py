"""Slice 7 step 5: each row's value and origin, on fixtures for every origin kind (line, metric, inside a style or a
component or a Button's label, set by a custom modifier, inherited from above, a key's or the system's default)."""
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import origin_edits, origins

DS = "packages/ds/Sources/DS"
STYLE = f"{DS}/CompactButtonStyle.swift"
ROW = f"{DS}/PickerRow.swift"
PAGE = "app/Page.swift"
SHELL = "app/PanelFrame.swift"
TYPE = f"{DS}/LineHeight.swift"
HEADER = f"{DS}/SnapshotHeader.swift"

ROW_SWIFT = """import SwiftUI

enum InsetRowMetrics {
    static let verticalPadding: CGFloat = 6
}

public struct PickerRow: View {
    let action: () -> Void
    public var body: some View {
        Button(action: action) { label }
            .buttonStyle(.plain)
    }

    private var label: some View {
        HStack(spacing: 4) {
            Text("Choice")
        }
        .padding(.vertical, InsetRowMetrics.verticalPadding)
    }
}
"""

REPORT = {
    "names": {
        "typeStyle": {"kind": "modifier", "decl": f"{TYPE}:38", "count": 106, "font": True, "uses": [f"{PAGE}:20:14"]},
        "CompactButtonStyle": {"kind": "buttonStyle", "decl": f"{STYLE}:17", "count": 5},
        "PickerRow": {"kind": "component", "decl": f"{ROW}:7", "count": 4},
        "SnapshotHeader": {"kind": "component", "decl": f"{HEADER}:20", "count": 3},
        "InsetRowMetrics.verticalPadding": {"kind": "metric", "decl": f"{ROW}:4", "count": 3},
        "SnapshotHeaderMetrics.arrow": {"kind": "metric", "decl": f"{HEADER}:8", "count": 3},
        "Space.s": {"kind": "metric", "decl": f"{DS}/Space.swift:5", "count": 40},
        "contentMargin": {"kind": "envKey", "decl": f"{DS}/ContentGutter.swift:6", "count": 16,
                          "defaultValue": "Space.gutter"},
    },
    "files": {
        TYPE: {"modifiers": [{"name": "typeStyle", "line": 38, "body": [39, 44], "calls": ["font", "lineSpacing", "padding"],
                              "font": True, "kind": "func",
                              "params": [{"name": "role", "type": "FontRole"}, {"name": "size", "type": "CGFloat"},
                                         {"label": "weight", "name": "weight", "type": "Font.Weight"},
                                         {"label": "lineHeight", "name": "lineHeight", "type": "CGFloat"}]}]},
        STYLE: {"buttonStyles": [{"name": "CompactButtonStyle", "line": 17, "makeBody": [20, 34]}]},
        ROW: {"components": [{"name": "PickerRow", "line": 7, "body": [9, 12], "end": 20}],
              "metrics": [{"type": "InsetRowMetrics", "name": "verticalPadding", "line": 4, "kind": "literal", "value": "6"}]},
        HEADER: {"components": [{"name": "SnapshotHeader", "line": 20, "body": [26, 60], "end": 80}],
                 "metrics": [{"type": "SnapshotHeaderMetrics", "name": "arrow", "line": 8, "kind": "expression",
                              "value": "CGSize(width: 20, height: 22)"}],
                 "envReaders": [{"key": "contentMargin", "line": 31, "column": 5, "variable": "gutter"}]},
        f"{DS}/Space.swift": {"metrics": [{"type": "Space", "name": "s", "line": 5, "kind": "literal", "value": "8"}]},
    },
}


class FakeIndex:
    def __init__(self, report):
        self.report = report

    def origin_candidates(self, rel, line, end_line=None):
        f = (self.report or {}).get("files", {}).get(rel, {})
        inside = []
        for c in f.get("components", []):
            if c["body"][0] <= line <= c["body"][1]:
                inside.append({"what": "component", "name": c["name"], "range": c["body"], "decl": f"{rel}:{c['line']}"})
        for s in f.get("buttonStyles", []):
            if s["makeBody"][0] <= line <= s["makeBody"][1]:
                inside.append({"what": "buttonStyle", "name": s["name"], "range": s["makeBody"], "decl": f"{rel}:{s['line']}"})
        for m in f.get("modifiers", []):
            if m["body"][0] <= line <= m["body"][1]:
                inside.append({"what": "modifier", "name": m["name"], "range": m["body"], "decl": f"{rel}:{m['line']}"})
        return {"inside": inside, "used": []}


def leaf(i, modifier, text, label=None, family=None, kind="literal", arg=0, suffix="", line=10, parents=None):
    return {"id": f"@{i}.{modifier}.{arg}{suffix}", "modifier": modifier, "label": label, "family": family, "text": text,
            "kind": kind, "line": line, "column": 5, "parents": parents or []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for rel, text in {ROW: ROW_SWIFT, PAGE: "\n" * 40, STYLE: "\n" * 40, HEADER: "\n" * 90}.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text(text)

    def tearDown(self):
        self.tmp.cleanup()

    def src(self, rel=PAGE, line=10, column=5, name="Text", leaves=(), report=REPORT, **kw):
        kw.setdefault("key", f"{Path(rel).name}:{line}:{column}")
        return origins.Sources(rel=rel, line=line, column=column, name=name, leaves=list(leaves), root=self.root,
                               index=FakeIndex(report) if report is not None else None, **kw)

    def row(self, answer, prop):
        return next(p for p in answer["props"] if p["prop"] == prop)


class OnTheLine(Base):
    def test_literal_is_line_and_editable(self):
        a = origins.props(self.src(leaves=[leaf(1, "padding", "8")]))
        r = self.row(a, "padding")
        self.assertEqual((r["value"], r["origin"]["kind"], r["readOnly"]), ("8", "line", False))

    def test_metric_names_its_declaration_and_uses(self):
        a = origins.props(self.src(leaves=[leaf(1, "padding", "InsetRowMetrics.verticalPadding", kind="member")]))
        o = self.row(a, "padding")["origin"]
        self.assertEqual(o["kind"], "metric")
        self.assertEqual(o["text"], "`InsetRowMetrics.verticalPadding` · PickerRow.swift:4 · used 3 times")

    def test_constant_that_is_an_expression_is_read_only(self):
        # #12: `SnapshotHeaderMetrics.arrow.width` is a member of the constant `SnapshotHeaderMetrics.arrow`, a CGSize
        a = origins.props(self.src(rel=HEADER, line=75, name="Image",
                                   leaves=[leaf(1, "frame", "SnapshotHeaderMetrics.arrow.width", label="width",
                                                kind="member")]))
        r = self.row(a, "width")
        self.assertTrue(r["readOnly"])
        self.assertEqual(r["hint"], origins.R_METRIC_EXPRESSION)
        self.assertEqual(r["origin"]["text"], "`SnapshotHeaderMetrics.arrow` · SnapshotHeader.swift:8 · used 3 times")

    def test_negated_token_is_read_only(self):
        a = origins.props(self.src(leaves=[leaf(1, "offset", "-Space.s", label="y", kind="member")]))
        r = self.row(a, "offset")
        self.assertTrue(r["readOnly"])
        self.assertEqual(r["hint"], origins.R_NEGATED)

    def test_ternary_is_branch_rows(self):
        t = [{"kind": "ternary", "fixed": "size == .small"}]
        a = origins.props(self.src(leaves=[leaf(1, "frame", "22", label="height", suffix="/t", parents=t),
                                           leaf(1, "frame", "28", label="height", suffix="/e", parents=t)]))
        r = self.row(a, "height")
        self.assertEqual([(b["branch"], b["text"]) for b in r["branches"]], [("then", "22"), ("else", "28")])
        self.assertEqual(r["note"], origins.R_DIFFERS)
        self.assertEqual(r["value"], "22 / 28")

    def test_todays_row_keeps_its_control(self):
        lf = leaf(1, "padding", "8")
        a = origins.props(self.src(leaves=[lf], line_rows={lf["id"]: {"readOnly": True, "hint": "comes from an expression"}}))
        r = self.row(a, "padding")
        self.assertTrue(r["readOnly"])
        self.assertEqual(r["hint"], "comes from an expression")


class Sides(Base):
    def test_padding_per_side_with_own_origins(self):
        env = {"contentMargin": {"key": "contentMargin", "text": "16", "setAt": "default", "where": "above"}}
        lfs = [leaf(1, "padding", ".horizontal", family="edges", kind="member", line=39),
               leaf(1, "padding", "gutter", kind="name", arg=1, line=39),
               leaf(2, "padding", ".top", family="edges", kind="member", line=40),
               leaf(2, "padding", "Space.s", kind="member", arg=1, line=40)]
        a = origins.props(self.src(rel=HEADER, line=38, name="VStack", leaves=lfs, env=env))
        r = self.row(a, "padding")
        self.assertEqual([(sd["edges"], sd["value"]) for sd in r["sides"]], [("horizontal", "gutter"), ("top", "Space.s")])
        self.assertEqual(r["sides"][0]["origin"]["text"], "Default of `contentMargin` (`Space.gutter`)")
        self.assertEqual(r["sides"][1]["origin"]["kind"], "metric")
        self.assertEqual(r["value"], "horizontal gutter · top Space.s")


STYLE_SWIFT = """import SwiftUI

public struct CompactButtonStyle: ButtonStyle {
    public enum Size: Sendable {
        case regular
        case small

        fileprivate var height: CGFloat { self == .regular ? 30 : 22 }
        fileprivate var horizontalPadding: CGFloat { self == .regular ? 14 : Space.s }
        fileprivate var font: Font {
            self == .regular
                ? .ui(FontSize.body, weight: TypeWeight.regular) : .ui(FontSize.small, weight: TypeWeight.medium)
        }
    }

    private let size: Size

    public init(size: Size = .regular) {
        self.size = size
    }

    public func makeBody(configuration: Configuration) -> some View {
        Wrapper {
            configuration.label
                .font(size.font)
                .padding(.horizontal, size.horizontalPadding)
                .frame(height: size.height)
        }
    }
}
"""


class StyleLabel(Base):
    def setUp(self):
        super().setUp()
        (self.root / STYLE).write_text(STYLE_SWIFT)
        (self.root / PAGE).write_text("\n" * 9 + '        Button("New") { }\n            .buttonStyle(CompactButtonStyle(size: .small))\n')
        self.report = {"names": dict(REPORT["names"]), "files": dict(REPORT["files"])}
        self.report["files"][STYLE] = {"buttonStyles": [{"name": "CompactButtonStyle", "line": 3, "makeBody": [22, 29]}]}
        self.leaves = [leaf(1, "font", "size.font", family="textStyle", kind="member", line=25),
                       leaf(2, "padding", ".horizontal", family="edges", kind="member", line=26),
                       leaf(2, "padding", "size.horizontalPadding", kind="member", arg=1, line=26),
                       leaf(3, "frame", "size.height", label="height", kind="member", line=27)]

    def answer(self, case_line=True):
        idx = FakeIndex(self.report)
        idx.origin_candidates = lambda rel, line, end=None: {
            "inside": [], "used": [{"name": "CompactButtonStyle", "kind": "buttonStyle", "decl": f"{STYLE}:3"}]}
        src = self.src(name="Button", report=self.report, manifest={},
                       leaves_at=lambda rel, line, col: self.leaves if (rel, line, col) == (STYLE, 24, 13) else None)
        src.index = idx
        return origins.props(src)

    def test_height_is_a_branch_row_for_the_case_used(self):
        a = self.answer()
        h = self.row(a, "height")
        self.assertEqual(h["value"], "22")
        self.assertEqual([(b["branch"], b["text"], b["showing"]) for b in h["branches"]],
                         [(".regular", "30", False), (".small", "22", True)])
        self.assertEqual(h["origin"]["text"], "In `CompactButtonStyle` · CompactButtonStyle.swift:8 · used 5 times")
        self.assertTrue(h["readOnly"])

    def test_font_and_padding_from_the_style(self):
        a = self.answer()
        self.assertEqual(self.row(a, "font")["value"], ".ui(FontSize.small, weight: TypeWeight.medium)")
        p = self.row(a, "padding")
        self.assertEqual(p["sides"][0]["edges"], "horizontal")

    def test_unlabelled_case_in_a_style_shorthand(self):
        (self.root / PAGE).write_text("\n" * 9 + '        Button("New") { }\n            .buttonStyle(.compact(.small))\n')
        h = self.row(self.answer(), "height")
        self.assertEqual(h["value"], "22")

    def test_split_ternary_skips_brackets(self):
        self.assertEqual(origins.split_ternary("self == .regular ? .ui(a, weight: b) : .ui(c, weight: d)"),
                         ("self == .regular", ".ui(a, weight: b)", ".ui(c, weight: d)"))
        self.assertIsNone(origins.split_ternary(".ui(a, weight: b)"))


class ComponentBody(Base):
    def test_without_layers_the_body_by_syntax(self):
        manifest = {"DS/SnapshotHeader.swift:27:9": {"path": HEADER, "line": 27, "column": 9, "name": "HStack"},
                    "DS/SnapshotHeader.swift:28:13": {"path": HEADER, "line": 28, "column": 13, "name": "Text"}}
        leaves = {27: [leaf(1, "padding", "Space.s", kind="member", line=31)],
                  28: [leaf(1, "padding", "4", line=28)]}
        a = origins.props(self.src(name="SnapshotHeader", manifest=manifest,
                                   leaves_at=lambda rel, line, col: leaves.get(line)))
        p = self.row(a, "padding")
        self.assertEqual(p["value"], "Space.s")
        self.assertEqual(p["origin"]["kind"], "metric")


class Owners(Base):
    def test_a_component_inside_doesnt_set_the_selection(self):
        # #11: SnapshotHeader draws an IconTile; the tile's frame and fill are the tile's, not the header's
        tile = f"{DS}/IconTile.swift"
        report = {"names": dict(REPORT["names"], IconTile={"kind": "component", "decl": f"{tile}:90", "count": 84}),
                  "files": dict(REPORT["files"], **{tile: {"components": [{"name": "IconTile", "line": 90, "body": [99, 110],
                                                                            "end": 120}]}})}
        manifest = {"DS/SnapshotHeader.swift:27:9": {"path": HEADER, "line": 27, "column": 9, "name": "HStack"},
                    "DS/IconTile.swift:100:13": {"path": tile, "line": 100, "column": 13, "name": "image"}}
        leaves = {27: [leaf(1, "background", ".surfaceFaint", kind="member", line=30)],
                  100: [leaf(1, "frame", "side", label="width", kind="name", line=105),
                        leaf(2, "background", "palette.background", kind="member", line=108)]}
        a = origins.props(self.src(name="SnapshotHeader", report=report, manifest=manifest,
                                   under=[{"key": "DS/IconTile.swift:100:13", "depth": 1}],
                                   leaves_at=lambda rel, line, col: leaves.get(line)))
        self.assertEqual(self.row(a, "background")["value"], ".surfaceFaint")  # the body's root, though no layer
        self.assertEqual(self.row(a, "width")["set"], "unset")

    def test_label_in_an_extension(self):
        # #5: the Button is written in an extension's method, outside any component body
        text = "\n".join(["import SwiftUI", "extension Card {", "    func kinds() -> some View {", "        Button {",
                          "            toggle()", "        } label: {", "            HStack {", "                Text(t)",
                          "            }", "            .frame(minHeight: 32)", "        }", "    }", "}", ""])
        (self.root / PAGE).write_text(text)
        manifest = {"P:4:9": {"path": PAGE, "line": 4, "column": 9, "name": "Button"},
                    "P:7:13": {"path": PAGE, "line": 7, "column": 13, "name": "HStack"}}
        a = origins.props(self.src(line=4, column=9, name="Button", key="P:4:9", manifest=manifest,
                                   leaves_at=lambda rel, line, col: [leaf(1, "frame", "32", label="minHeight", line=10)]
                                   if line == 7 else None))
        self.assertEqual(self.row(a, "height")["origin"]["text"], "In its label · Page.swift:10")


class Values(unittest.TestCase):
    def test_arithmetic_rebuilt(self):
        a = lambda o: {"kind": "arithmetic", "fixed": o}  # noqa: E731
        lfs = [{"id": "@2.frame.0/l", "text": "style.look.segmentHeight", "parents": [a("+")]},
               {"id": "@2.frame.0/r/l", "text": "2", "parents": [a("+"), a("*")]},
               {"id": "@2.frame.0/r/r", "text": "style.look.inset", "parents": [a("+"), a("*")]}]
        self.assertEqual(origins.value_of(lfs), "style.look.segmentHeight + 2 * style.look.inset")
        lfs = [{"id": "@1.x.0/l/l", "text": "a", "parents": [a("*"), a("+")]},
               {"id": "@1.x.0/l/r", "text": "b", "parents": [a("*"), a("+")]},
               {"id": "@1.x.0/r", "text": "2", "parents": [a("*")]}]
        self.assertEqual(origins.value_of(lfs), "(a + b) * 2")


class ComponentStack(Base):
    def test_a_component_whose_body_is_a_stack_offers_gap(self):
        manifest = {"DS/SnapshotHeader.swift:27:9": {"path": HEADER, "line": 27, "column": 9, "name": "HStack"}}
        a = origins.props(self.src(name="SnapshotHeader", manifest=manifest,
                                   leaves_at=lambda rel, line, col: [leaf(0, "HStack", "0", label="spacing", line=27)]))
        g = self.row(a, "gap")
        self.assertEqual((g["value"], g["origin"]["text"]), ("0", "In `SnapshotHeader` · SnapshotHeader.swift:27 · used 3 times"))
        self.assertEqual(a["props"][0]["prop"], "gap")


class EnvironmentKey(Base):
    LEAVES = [leaf(1, "padding", "gutter", kind="name", line=40)]

    def test_default_of_the_key(self):
        env = {"contentMargin": {"key": "contentMargin", "text": "16", "setAt": "default", "where": "above"}}
        a = origins.props(self.src(rel=HEADER, line=40, name="HStack", leaves=self.LEAVES, env=env))
        o = self.row(a, "padding")["origin"]
        self.assertEqual((o["kind"], o["text"]), ("default", "Default of `contentMargin` (`Space.gutter`)"))

    def test_inherited_from_a_setter_above(self):
        env = {"contentMargin": {"key": "contentMargin", "text": "12", "setAt": "Tidepool/PanelFrame.swift:47:10",
                                 "where": "above"}}
        manifest = {"Tidepool/PanelFrame.swift:47:10": {"path": SHELL, "line": 47, "column": 10, "name": "VStack"}}
        a = origins.props(self.src(rel=HEADER, line=40, name="HStack", leaves=self.LEAVES, env=env, manifest=manifest))
        r = self.row(a, "padding")
        self.assertEqual(r["origin"]["text"], "Inherited: `contentMargin` is set at PanelFrame.swift:47")
        self.assertEqual(r["effective"], "12")
        self.assertTrue(r["readOnly"])

    def test_no_taps_cant_tell(self):
        a = origins.props(self.src(rel=HEADER, line=40, name="HStack", leaves=self.LEAVES, env=None))
        self.assertEqual(self.row(a, "padding")["origin"]["text"], origins.O_INHERITED_UNKNOWN)


class CustomModifier(Base):
    LEAVES = [leaf(1, "typeStyle", ".display", kind="member", arg=0, line=20),
              leaf(1, "typeStyle", "FontSize.displayS", kind="member", arg=1, line=20),
              leaf(1, "typeStyle", "TypeWeight.semibold", label="weight", kind="member", arg=2, line=20),
              leaf(1, "typeStyle", "Self.lineHeight", label="lineHeight", kind="member", arg=3, line=20),
              leaf(2, "lineLimit", "1", line=20)]

    def test_font_arguments_map_and_line_height_row(self):
        a = origins.props(self.src(line=20, leaves=self.LEAVES))
        self.assertEqual(a["lineRow"], "lineHeight")
        self.assertEqual(self.row(a, "font")["value"], ".display")
        self.assertEqual(self.row(a, "size")["value"], "FontSize.displayS")
        self.assertEqual(self.row(a, "weight")["value"], "TypeWeight.semibold")
        self.assertEqual(self.row(a, "lineHeight")["value"], "Self.lineHeight")
        self.assertEqual(self.row(a, "font")["via"], "typeStyle")
        self.assertNotIn("lineSpacing", [p["prop"] for p in a["props"]])

    def test_padding_set_by_the_modifier_worked_out_from_line_height(self):
        a = origins.props(self.src(line=20, leaves=self.LEAVES))
        r = self.row(a, "padding")
        self.assertEqual(r["origin"]["text"], "Set by `typeStyle()` · used 106 times")
        self.assertEqual(r["hint"], "worked out by `typeStyle` from Line height")
        self.assertTrue(r["readOnly"])


class InsideAStyle(Base):
    def test_button_rows_from_its_style_with_a_branch(self):
        manifest = {"DS/CompactButtonStyle.swift:22:13": {"path": STYLE, "line": 22, "column": 13, "name": "label"}}
        t = [{"kind": "ternary", "fixed": "size == .small"}]
        style = [leaf(1, "frame", "22", label="height", suffix="/t", parents=t, line=24),
                 leaf(1, "frame", "28", label="height", suffix="/e", parents=t, line=24),
                 leaf(2, "padding", "Space.s", kind="member", line=25)]
        a = origins.props(self.src(name="Button", manifest=manifest,
                                   under=[{"key": "DS/CompactButtonStyle.swift:22:13", "depth": 1}],
                                   leaves_at=lambda rel, line, col: style if rel == STYLE else None))
        h = self.row(a, "height")
        self.assertEqual(h["origin"]["text"], "In `CompactButtonStyle` · CompactButtonStyle.swift:24 · used 5 times")
        self.assertEqual(len(h["branches"]), 2)
        self.assertTrue(h["readOnly"])
        p = self.row(a, "padding")
        self.assertEqual(p["origin"]["kind"], "metric")
        self.assertEqual(p["origin"]["text"], "`Space.s` · Space.swift:5 · used 40 times")

    def test_a_deeper_view_doesnt_set_the_box(self):
        manifest = {"a": {"path": STYLE, "line": 22, "column": 13, "name": "HStack"},
                    "b": {"path": STYLE, "line": 23, "column": 17, "name": "Text"}}
        leaves = {22: [leaf(1, "foregroundStyle", ".textMuted", kind="member", line=22)],
                  23: [leaf(1, "padding", "4", line=23), leaf(2, "foregroundStyle", ".accent", kind="member", line=23)]}
        a = origins.props(self.src(name="Button", manifest=manifest,
                                   under=[{"key": "a", "depth": 1}, {"key": "b", "depth": 2}],
                                   leaves_at=lambda rel, line, col: leaves.get(line)))
        self.assertEqual(self.row(a, "padding")["set"], "unset")
        self.assertEqual(self.row(a, "colour")["value"], ".textMuted")

    def test_counting_uses_while_the_index_is_built(self):
        manifest = {"a": {"path": STYLE, "line": 22, "column": 13, "name": "HStack"}}
        empty = {"names": {}, "files": {STYLE: REPORT["files"][STYLE]}}
        src = self.src(name="Button", manifest=manifest, under=[{"key": "a", "depth": 1}], report=empty,
                       leaves_at=lambda rel, line, col: [leaf(1, "padding", "4", line=22)])
        src.index.report = {}  # not built yet; the owner still comes from the fake's candidates
        src.index.origin_candidates = lambda rel, line, end=None: {
            "inside": [{"what": "buttonStyle", "name": "CompactButtonStyle", "range": [20, 34]}], "used": []}
        a = origins.props(src)
        self.assertTrue(a["counting"])
        self.assertEqual(self.row(a, "padding")["origin"]["text"], origins.O_COUNTING)


class InsideALabel(Base):
    def test_label_traced_by_syntax(self):
        # #11's gap: `Button(action:) { label }` — the label's HStack has no layer under the Button. The member is traced
        # by syntax, its tag found in the manifest, its padding a metric.
        manifest = {"DS/PickerRow.swift:10:9": {"path": ROW, "line": 10, "column": 9, "name": "Button"},
                    "DS/PickerRow.swift:15:9": {"path": ROW, "line": 15, "column": 9, "name": "HStack"},
                    "DS/PickerRow.swift:16:13": {"path": ROW, "line": 16, "column": 13, "name": "Text"}}
        leaves = {15: [leaf(1, "HStack", "4", label="spacing", line=15),
                       leaf(2, "padding", "InsetRowMetrics.verticalPadding", kind="member", line=18)]}
        src = self.src(rel=ROW, line=10, column=9, name="Button", key="DS/PickerRow.swift:10:9", manifest=manifest,
                       leaves_at=lambda rel, line, col: leaves.get(line))
        self.assertEqual([k for k, _ in origins.label_tags(src)], ["DS/PickerRow.swift:15:9", "DS/PickerRow.swift:16:13"])
        a = origins.props(src)
        p = self.row(a, "padding")
        self.assertEqual(p["origin"]["kind"], "metric")
        self.assertEqual(p["origin"]["text"], "`InsetRowMetrics.verticalPadding` · PickerRow.swift:4 · used 3 times")
        self.assertTrue(p["readOnly"])

    def test_extent_ends_at_the_chain(self):
        lines = ROW_SWIFT.split("\n")
        self.assertEqual(origins.extent(lines, 10, 9), 11)
        self.assertEqual(origins.member_range(lines, "label"), (14, 19))


class Unset(Base):
    def test_inherited_font_and_system_default(self):
        env = {"font": {"key": "font", "text": ".body", "setAt": "default", "where": "above",
                        "value": {"points": 13, "family": "SF Pro"}},
               "foreground": {"key": "foreground", "text": "#FFFFFF", "setAt": "X/Shell.swift:9:5", "where": "above",
                              "value": {"hex": "#FFFFFF"}}}
        manifest = {"X/Shell.swift:9:5": {"path": SHELL, "line": 9, "column": 5, "name": "VStack"}}
        a = origins.props(self.src(env=env, manifest=manifest, rect=[0, 0, 120.5, 17]))
        f = self.row(a, "size")
        self.assertEqual((f["value"], f["origin"]["text"]), ("13", origins.O_DEFAULT_SYSTEM))
        c = self.row(a, "colour")
        self.assertEqual((c["value"], c["origin"]["text"]), ("#FFFFFF", "Inherited: `foreground` is set at PanelFrame.swift:9"))
        self.assertEqual(self.row(a, "width")["value"], "120.5 pt, measured")
        self.assertEqual(self.row(a, "opacity")["value"], "1")
        for p in a["props"]:
            self.assertTrue(p["readOnly"], p["prop"])

    def test_below_macos_26_size_has_no_points_but_keeps_its_origin(self):
        """Step 13 (fog triage): below macOS 26 `Font.resolve(in:)` doesn't exist, so the tap's points are null. The unset
        Size row then shows no number (never "0") and its origin line still says where the font is set."""
        note = "the points need macOS 26 (Font.resolve(in:)); this Mac runs an older macOS"
        env = {"font": {"key": "font", "text": ".body", "setAt": "X/Shell.swift:9:5", "where": "above",
                        "value": {"points": None, "pointsNote": note}}}
        manifest = {"X/Shell.swift:9:5": {"path": SHELL, "line": 9, "column": 5, "name": "VStack"}}
        a = origins.props(self.src(env=env, manifest=manifest))
        s = self.row(a, "size")
        self.assertEqual(s["value"], origins.V_DEFAULT)
        self.assertEqual(s["origin"]["text"], "Inherited: `font` is set at PanelFrame.swift:9")
        env["font"].update(setAt="default", where="above")
        s = self.row(origins.props(self.src(env=env, manifest=manifest)), "size")
        self.assertEqual((s["value"], s["origin"]["text"]), (origins.V_DEFAULT, origins.O_DEFAULT_SYSTEM))

    def test_no_runtime_says_default(self):
        a = origins.props(self.src(env=None))
        r = self.row(a, "font")
        self.assertEqual((r["value"], r["origin"]["kind"]), (origins.V_DEFAULT, "unknown"))
        self.assertFalse(a["taps"])
        self.assertNotIn("text", r["origin"])

    def test_an_app_built_without_the_taps_says_it_cant_trace(self):
        """Step 13: an app that crashed with the taps built in runs without them; its inherited rows say so."""
        src = self.src(env=None)
        src.untraced = True
        a = origins.props(src)
        r = self.row(a, "font")
        self.assertEqual((r["value"], r["origin"]["kind"], r["origin"]["text"]),
                         (origins.V_DEFAULT, "unknown", origins.O_UNTRACED))
        self.assertFalse(a["taps"])

    def test_set_inside_names_the_owner(self):
        env = {"font": {"key": "font", "text": ".caption", "setAt": "DS/CompactButtonStyle.swift:22:13", "where": "inside",
                        "value": {"requested": {"name": "caption", "size": 11}}}}
        manifest = {"DS/CompactButtonStyle.swift:22:13": {"path": STYLE, "line": 22, "column": 13, "name": "label"}}
        a = origins.props(self.src(name="Button", env=env, manifest=manifest))
        r = self.row(a, "font")
        self.assertEqual(r["origin"]["text"], "In `CompactButtonStyle` · CompactButtonStyle.swift:22 · used 5 times")
        self.assertEqual(r["value"], "caption")


class WritesNothing(Base):
    def test_no_row_outside_the_line_is_editable(self):
        lf = leaf(1, "padding", "8")
        a = origins.props(self.src(leaves=[lf], env={}))
        self.assertEqual([p["prop"] for p in a["props"] if not p["readOnly"]], ["padding"])


class WhatClaudeIsTold(Base):
    """Slice 7 step 9 (7a): the selection line's custom modifiers, and "Ask Claude…" from a row with its origin."""
    SEL = {"path": PAGE, "line": 20, "name": "Text"}
    NEW = "[new]"

    def test_styled_by_names_the_modifier_and_its_declaration(self):
        mods = origins.styled_by(self.src(line=20, leaves=CustomModifier.LEAVES))
        self.assertEqual([(m["name"], m["path"], m["line"], m["params"]) for m in mods], [("typeStyle", TYPE, 38, True)])
        self.assertEqual(origins.styled_text(mods), f", styled by `typeStyle(…)` (`{TYPE}:38`)")
        self.assertEqual(origins.styled_text([]), "")
        a = origins.props(self.src(line=20, leaves=CustomModifier.LEAVES))
        self.assertEqual([m["name"] for m in a["styledBy"]], ["typeStyle"])

    def test_a_modifier_set_row_says_who_sets_it_and_why_it_is_read_only(self):
        a = origins.props(self.src(line=20, leaves=CustomModifier.LEAVES))
        text = origins.ask_row(self.row(a, "padding"), self.SEL, self.NEW)
        self.assertIn(f"It's set by `typeStyle()` (`{TYPE}:38`), used 106 times. ", text)
        self.assertIn("The panel can't change it here: worked out by `typeStyle` from Line height. ", text)
        self.assertTrue(text.endswith("Change it to: [new]"))

    def test_a_line_row(self):
        a = origins.props(self.src(leaves=[leaf(1, "padding", "8")]))
        text = origins.ask_row(self.row(a, "padding"), {"path": PAGE, "line": 10, "name": "Text"}, self.NEW)
        self.assertEqual(text, f"Change the padding of this Text (`{PAGE}:10`). It's `8` now. It's set on this view's own "
                               f"line, `{PAGE}:10`. Change it to: [new]")

    def test_default_of_a_key_names_its_declaration(self):
        row = {"label": "Padding", "value": "gutter", "origin": {"kind": "default", "key": "contentMargin",
                                                                 "default": "Space.gutter"}}
        text = origins.ask_row(row, self.SEL, self.NEW, decl=f"{DS}/ContentGutter.swift:6")
        self.assertIn(f"It's the default of `contentMargin` (`Space.gutter`), declared at `{DS}/ContentGutter.swift:6`. ",
                      text)

    def test_inherited_unset_and_unknown(self):
        here = f"{PAGE}:20"
        self.assertEqual(origins.origin_sentence({"kind": "above", "key": "contentMargin", "path": SHELL, "line": 47}, here),
                         f"It's inherited: `contentMargin` is set at `{SHELL}:47`. ")
        self.assertEqual(origins.origin_sentence({"kind": "above", "key": "font"}, here),
                         "It's inherited, and the panel can't tell from where. ")
        self.assertEqual(origins.origin_sentence({"kind": "default"}, here), "Nothing sets it; it's the system's default. ")
        self.assertEqual(origins.origin_sentence({"kind": "measured"}, here),
                         "Nothing sets it; the panel measured it on screen. ")
        row = {"label": "Width", "set": "unset", "value": "20 pt, measured", "origin": {"kind": "measured"}}
        self.assertIn("It's 20 pt, measured now.", origins.ask_row(row, self.SEL, self.NEW))

    def test_an_unset_row_with_no_value_says_none(self):
        a = origins.props(self.src(leaves=[leaf(1, "padding", "8")]))
        text = origins.ask_row(self.row(a, "background"), {"path": PAGE, "line": 10, "name": "Text"}, self.NEW)
        self.assertIn("(`app/Page.swift:10`). It has none now. Nothing sets it; it's the system's default. ", text)
        self.assertNotIn("Default now", origins.ask_row({"label": "Gap", "set": "unset", "value": "Default",
                                                         "origin": {"kind": "default"}}, self.SEL, self.NEW))

    def test_cant_find_the_line_lists_the_candidate_places(self):
        o = {"kind": "inside", "owner": "PickerRow", "candidates": [{"path": ROW, "line": 15}, {"path": ROW, "line": 18}]}
        self.assertEqual(origins.origin_sentence(o, "x"),
                         f"It's set inside `PickerRow`, but the panel can't find the line. It may be at `{ROW}:15`, "
                         f"`{ROW}:18`. ")

    def test_inside_a_style_with_branches_and_many_places(self):
        row = {"label": "Height", "value": "a / b", "origin": {"kind": "inside", "what": "buttonStyle",
                                                               "owner": "CompactButtonStyle", "path": STYLE, "line": 26,
                                                               "uses": 9},
               "branches": [{"text": "Size.small", "branch": "then"}, {"text": "Size.regular", "branch": "else"}]}
        text = origins.ask_row(row, self.SEL, self.NEW)
        self.assertIn(f"It's set inside `CompactButtonStyle` (`{STYLE}:26`), used 9 times. ", text)
        self.assertIn("It differs by branch: `Size.small` (then), `Size.regular` (else). ", text)
        places = [f"a.swift:{i}" for i in range(8)] + ["a.swift:7"]
        metric = {"kind": "metric", "name": "Space.s", "path": f"{DS}/Space.swift", "line": 5, "uses": 8}
        self.assertIn("(`a.swift:0`, `a.swift:1`, `a.swift:2`, `a.swift:3`, `a.swift:4`, and 3 more)",
                      origins.origin_sentence(metric, "x", places))

    def test_padding_sides_each_with_its_origin(self):
        row = {"label": "Padding", "value": "horizontal gutter · top Metrics.scrollTop",
               "origin": {"kind": "line", "path": PAGE, "line": 35},
               "sides": [{"edges": "horizontal", "value": "gutter", "origin": {"text": "Default of `contentMargin`"}},
                         {"edges": "top", "value": "Metrics.scrollTop", "origin": {}}]}
        self.assertIn("Per side: horizontal `gutter` (Default of `contentMargin`); top `Metrics.scrollTop`. ",
                      origins.ask_row(row, self.SEL, self.NEW))


if __name__ == "__main__":
    unittest.main()


class PageWords(Base):
    """Step 10: the page draws the property rows with words the helper sends (`ui`), since `page.js` holds no draft string
    (its round is done). Every `ui.<name>` the page reads is in the answer."""

    def test_answer_carries_the_page_words(self):
        a = origins.props(self.src(leaves=[leaf(1, "padding", "8")]))
        self.assertEqual(set(a["ui"]), {"more", "ask", "go", "when", "forCases", "readSide"})
        self.assertEqual(a["ui"]["readSide"], origins.R_READ_SIDE)
        self.assertIn("{n}", a["ui"]["more"])

    def test_page_reads_only_words_it_is_sent(self):
        import re  # noqa: PLC0415
        js = (Path(origins.__file__).resolve().parents[1] / "page" / "page.js").read_text()
        read = set(re.findall(r"\bui\.(\w+)", js)) | set(re.findall(r"\bP\.ui\.(\w+)", js))
        self.assertTrue(read)
        # slice 7 steps 7–8: `ui.reset` comes with the inserts, `ui.close` with the origin edits
        self.assertLessEqual(read, set(origins.UI) | {"reset"} | set(origin_edits.UI))
