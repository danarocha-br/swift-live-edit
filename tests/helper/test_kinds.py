"""Slice 7 step 5: element kinds, their fixed rows, and a line's leaves mapped to rows (map #7)."""
import unittest

from tests.helper import support  # noqa: F401
from helper import kinds


def leaf(i, modifier, text, label=None, family=None, kind="literal", arg=0, suffix=""):
    return {"id": f"@{i}.{modifier}.{arg}{suffix}", "modifier": modifier, "label": label, "family": family, "text": text,
            "kind": kind, "line": 10, "column": 5, "parents": []}


TYPESTYLE = [{"name": "role", "type": "FontRole"}, {"name": "size", "type": "CGFloat"},
             {"label": "weight", "name": "weight", "type": "Font.Weight"},
             {"label": "lineHeight", "name": "lineHeight", "type": "CGFloat"}]


class KindOf(unittest.TestCase):
    def test_kinds(self):
        for name, kind in [("Text", "text"), ("Label", "text"), ("Image", "image"), ("HStack", "stack"),
                           ("LazyVGrid", "stack"), ("RoundedRectangle", "shape"), ("Button", "control"),
                           ("Toggle", "control"), ("SnapshotHeader", "component"), ("PillPicker<Item>", "component"),
                           ("ForEach", "view"), ("Spacer", "view"), ("", "view"), (None, "view")]:
            self.assertEqual(kinds.kind_of(name), kind, name)


class PropsFor(unittest.TestCase):
    def test_text_rows_in_order_with_every_kind_rows(self):
        rows = kinds.props_for("text")
        always = [p for p, more in rows if not more]
        self.assertEqual(always, ["font", "size", "weight", "colour", "lineSpacing", "alignment", "lineLimit",
                                  "padding", "width", "height", "background"])
        more = [p for p, more in rows if more]
        self.assertEqual(more[:6], ["tracking", "design", "italic", "case", "truncation", "shrink"])
        self.assertIn("opacity", more)
        self.assertIn("clipRadius", more)

    def test_line_row_is_line_height_where_the_code_takes_one(self):
        rows = [p for p, _ in kinds.props_for("text", "lineHeight")]
        self.assertIn("lineHeight", rows)
        self.assertNotIn("lineSpacing", rows)
        self.assertEqual(kinds.PROPS["lineHeight"].label, "Line height")
        self.assertEqual(kinds.PROPS["lineSpacing"].label, "Line spacing")

    def test_every_kind_has_padding_size_and_background(self):
        for kind in kinds.KINDS:
            rows = [p for p, more in kinds.props_for(kind) if not more]
            for p in kinds.EVERY:
                self.assertIn(p, rows, kind)

    def test_no_row_twice(self):
        for kind in kinds.KINDS:
            rows = [p for p, _ in kinds.props_for(kind)]
            self.assertEqual(len(rows), len(set(rows)), kind)

    def test_every_row_has_a_group(self):
        for pid, p in kinds.PROPS.items():
            self.assertIn(p.group, ("Text", "Layout", "Appearance"), pid)


class PropOf(unittest.TestCase):
    def test_modifiers(self):
        self.assertEqual(kinds.prop_of(leaf(0, "font", "12", family="fontSize")), "size")
        self.assertEqual(kinds.prop_of(leaf(0, "font", ".semibold", family="weight")), "weight")
        self.assertEqual(kinds.prop_of(leaf(0, "font", ".body", family="textStyle")), "font")
        self.assertEqual(kinds.prop_of(leaf(0, "frame", "22", label="height")), "height")
        self.assertEqual(kinds.prop_of(leaf(0, "frame", ".infinity", label="maxWidth")), "width")
        self.assertIsNone(kinds.prop_of(leaf(0, "frame", ".leading", label="alignment")))
        self.assertEqual(kinds.prop_of(leaf(0, "padding", "8")), "padding")
        self.assertEqual(kinds.prop_of(leaf(0, "HStack", "4", label="spacing")), "gap")
        self.assertEqual(kinds.prop_of(leaf(0, "RoundedRectangle", "6", label="cornerRadius")), "radius")
        self.assertEqual(kinds.prop_of(leaf(0, "foregroundStyle", ".textMuted")), "colour")
        self.assertEqual(kinds.prop_of(leaf(0, "foregroundStyle", ".accent"), "shape"), "fill")
        self.assertIsNone(kinds.prop_of(leaf(0, "typeStyle", ".display")))
        self.assertEqual(kinds.prop_of(leaf(0, "background", ".surface")), "background")
        self.assertIsNone(kinds.prop_of(leaf(0, "background", "Capsule()", label="in")))
        self.assertIsNone(kinds.prop_of(leaf(0, "SnapshotHeader", "title", label="title")))


class FontArgs(unittest.TestCase):
    def test_type_style_arguments_by_type_and_label(self):
        leaves = [leaf(1, "typeStyle", ".display", kind="member", arg=0),
                  leaf(1, "typeStyle", "FontSize.displayS", kind="member", arg=1),
                  leaf(1, "typeStyle", "TypeWeight.semibold", label="weight", kind="member", arg=2),
                  leaf(1, "typeStyle", "Self.lineHeight", label="lineHeight", kind="member", arg=3),
                  leaf(2, "lineLimit", "1")]
        got = kinds.font_args(TYPESTYLE, leaves, "typeStyle")
        self.assertEqual({k: [lf["text"] for lf in v] for k, v in got.items()},
                         {"font": [".display"], "size": ["FontSize.displayS"], "weight": ["TypeWeight.semibold"],
                          "lineHeight": ["Self.lineHeight"]})

    def test_a_ternary_argument_stays_one_row(self):
        leaves = [leaf(1, "typeStyle", ".body", arg=0),
                  leaf(1, "typeStyle", "12", arg=1, suffix="/t"), leaf(1, "typeStyle", "14", arg=1, suffix="/e")]
        got = kinds.font_args(TYPESTYLE, leaves, "typeStyle")
        self.assertEqual([lf["text"] for lf in got["size"]], ["12", "14"])

    def test_defaulted_argument_left_out(self):
        leaves = [leaf(1, "typeStyle", ".body", arg=0), leaf(1, "typeStyle", "16", label="lineHeight", arg=1)]
        got = kinds.font_args(TYPESTYLE, leaves, "typeStyle")
        self.assertEqual(sorted(got), ["font", "lineHeight"])

    def test_takes_line_height(self):
        self.assertTrue(kinds.takes_line_height(TYPESTYLE))
        self.assertFalse(kinds.takes_line_height([{"label": "weight", "name": "weight", "type": "Font.Weight"}]))


if __name__ == "__main__":
    unittest.main()
