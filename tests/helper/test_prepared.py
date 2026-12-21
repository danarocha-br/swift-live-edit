"""Plan 5 step 7 (T9): the prepared requests' drafts. They only fill the page's box; sending is the Send click (rule 29)."""
import unittest

from tests.helper import support  # noqa: F401
from helper import asks

SEL = {"path": "packages/x/Sources/A/PersonRow.swift", "line": 12, "column": 9, "name": "Text"}
TYPES = [{"name": "Space", "family": "spacing", "values": {"s1": 4, "s2": 8, "s3": 12}},
         {"name": "Radius", "family": "radius", "values": {"sm": 12}},
         {"name": "FontSize", "family": "fontSize", "values": {"body": 14}}]


class PreparedTests(unittest.TestCase):
    def test_add_has_the_short_list_and_other(self):
        self.assertEqual(asks.ADD_ITEMS, ["padding", "frame", "font", "foreground", "background", "corner radius", "opacity",
                                          "line limit", "other"])
        for item in asks.ADD_ITEMS:
            text = asks.prepared(f"add:{item}", SEL, token_types=TYPES, colours=[{"name": ".textMuted"}])
            self.assertIn("`packages/x/Sources/A/PersonRow.swift:12`", text)
        self.assertEqual(asks.prepared("add:line limit", SEL),
                         "Add `.lineLimit(1)` to this Text (`packages/x/Sources/A/PersonRow.swift:12`), so a long text stays "
                         "on one line.")
        self.assertIn(".padding(Space.s2)", asks.prepared("add:padding", SEL, token_types=TYPES))
        self.assertIn(".padding(8)", asks.prepared("add:padding", SEL))  # an app with no tokens
        self.assertIn(".foregroundStyle(.textMuted)", asks.prepared("add:foreground", SEL, colours=[{"name": ".textMuted"}]))
        self.assertTrue(asks.prepared("add:other", SEL).endswith(": "))
        with self.assertRaises(ValueError):
            asks.prepared("add:shadow", SEL)

    def test_new_colour_change_token_and_interpolated(self):
        self.assertIn("(`.black` at `packages/x/Sources/A/PersonRow.swift:14`)",
                      asks.prepared("new-colour", SEL, {"label": "Background", "old": ".black", "line": 14}))
        t = asks.prepared("change-token", SEL, {"old": "Space.s4"},
                          info={"value": "16", "uses": 92, "definedIn": "Tokens.swift", "line": 97})
        self.assertIn("`Space.s4`'s own value from 16 to", t)
        self.assertIn("used 92 times", t)
        self.assertIn("couldn't count", asks.prepared("change-token", SEL, {"old": "Space.s4"}, info={"uses": None}))
        self.assertIn("`\"Due \\(row.title)\"`", asks.prepared("interpolated", SEL, {"old": '"Due \\(row.title)"', "line": 12}))


class OnlyThisUseTests(unittest.TestCase):
    """Plan 5 step 17 (U6 in part): "Only this use…" on a value that isn't a parameter drafts a request for a new one."""

    def test_the_request_names_the_parameter_type_default_and_call_site(self):
        row = {"label": "Padding", "modifier": "padding", "old": "Space.s2", "line": 14, "readOnly": False}
        text = asks.prepared("only-this-use", SEL, row, info={"type": "PersonRow", "where": "App/Clients.swift:40"})
        self.assertEqual(text, "Add a parameter `padding` to `PersonRow` (default `Space.s2`, so every other use stays as it "
                               "is), and pass [write the new value here] at `App/Clients.swift:40` only, for this padding (`Space.s2` at "
                               "`packages/x/Sources/A/PersonRow.swift:14`).")

    def test_parameter_names(self):
        self.assertEqual(asks.param_name({"modifier": "padding", "argLabel": None}), "padding")
        self.assertEqual(asks.param_name({"modifier": "frame", "argLabel": "minHeight"}), "minHeight")
        self.assertEqual(asks.param_name({"modifier": "foregroundStyle"}), "foregroundStyle")
        self.assertEqual(asks.param_name({"modifier": "clipShape", "argLabel": "cornerRadius"}), "clipShape")
        self.assertEqual(asks.param_name({"modifier": "Text", "family": "text"}), "text")
        self.assertEqual(asks.param_name({"modifier": "Image", "argLabel": "systemName"}), "systemName")
        self.assertEqual(asks.param_name({"modifier": "font", "argLabel": "size"}), "size")
        self.assertEqual(asks.param_name({}), "value")


if __name__ == "__main__":
    unittest.main()
