"""Plan 10 step 13: every limit in the plan's §1.2 is in both the plugin's README and the spec.

The public copy has no `docs/`, so only the README is checked there.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "plugins" / "live-edit" / "README.md"
PLAN = ROOT / "docs" / "plan-slice-10.md"
SPEC = ROOT / "docs" / "spec.md"

# The plan's "What" column, and the words the README says it in. None: not something the plugin does or doesn't do
# (publishing it was work left out of the slice), so only the spec records it.
IN_README = {
    "Apps with no Xcode project (a Swift package alone)": "**No Xcode project** (a Swift package alone)",
    "Apps that keep data in an App Group folder": "**Data in an App Group folder:**",
    "Files elsewhere on the Mac that the app's database points to, by path or bookmark":
        "**Files your database points to are the real ones.**",
    "`MenuBarExtra` windows, and a second or a Settings window":
        "A second window, the Settings window and `MenuBarExtra` windows can't be inspected.",
    "`DocumentGroup` apps": "**A document app** (`DocumentGroup`)",
    "Files other than the database": "Other files the app keeps start empty.",
    "Real data for apps on the private home folder": "Real data isn't offered for an app on a private home folder",
    "Moving Tidepool and Maccy to the private home folder": "An app with them stays on them",
    "Publishing the plugin: a new repo with fresh history, a licence, a root README, CI": None,
}
# Step 13's own two, which the plan's §1.2 doesn't list.
ALSO_IN_README = (
    "An unsandboxed app shares its settings (UserDefaults)",
    "starts with default settings",
    "It can't see a path built at run time",
    "a library that ships without source",
)


def unwrap(text: str) -> str:
    """Without the line breaks a wrapped paragraph puts between words."""
    return " ".join(text.split())


def section(text: str, heading: str) -> str:
    """From `heading` to the next heading."""
    start = text.index(f"\n{heading}")
    end = re.compile(r"\n#{2,3} ").search(text, start + len(heading) + 1)
    return text[start:end.start() if end else len(text)]


class Limits(unittest.TestCase):
    def test_readme_says_every_limit(self):
        readme = unwrap(README.read_text())
        for phrase in [*filter(None, IN_README.values()), *ALSO_IN_README]:
            self.assertIn(phrase, readme)

    @unittest.skipUnless(PLAN.is_file() and SPEC.is_file(), "no docs/ in this copy")
    def test_spec_has_every_row_of_the_plan(self):
        rows = re.findall(r"^\| (.+?) \|", section(PLAN.read_text(), "### 1.2 Out of scope"), re.M)
        rows = [r for r in rows if r != "What" and set(r) != {"-"}]
        self.assertEqual(rows, list(IN_README), "§1.2 changed: give each of its limits a sentence in the README")
        spec = section(SPEC.read_text(), "### 1.10 Which apps work")
        for row in rows:
            self.assertIn(f"\n| {row} |", spec)


if __name__ == "__main__":
    unittest.main()
