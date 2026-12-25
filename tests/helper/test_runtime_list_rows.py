"""A `List`'s rows are laid out after the root's tag tree is collected, so the inspector kept a row's old
rectangle (the outline 4 pt off after an Undo). Read from a harness compiled with the runtime and run offscreen: after each
change, the tags' x of every row is SwiftUI's own, and the row's tag still has its values. Offscreen, what fails every time
without the fix is the first reload, whose rows are missing; the old place itself needs a window on screen."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build

HARNESS = Path(__file__).resolve().parent.parent / "fixtures" / "list-rows" / "main.swift"


@unittest.skipIf(os.environ.get("LIVE_EDIT_SKIP_SWIFT") == "1", "needs Xcode's swiftc (LIVE_EDIT_SKIP_SWIFT=1 skips)")
class RuntimeListRowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        base = Path(cls.tmp.name)
        exe = base / "harness"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "ListRowsHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, build.RUNTIME_SRC.glob("*.swift"))),
                            str(HARNESS), "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        manifest = base / "manifest.json"
        manifest.write_text("{}")
        bridge = base / "bridge"
        bridge.mkdir()
        out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=90,
                             env={**os.environ, "LIVE_EDIT_MANIFEST": str(manifest), "LIVE_EDIT_BRIDGE_DIR": str(bridge)})
        if out.returncode != 0:
            raise AssertionError("the harness failed:\n" + out.stderr[-3000:])
        cls.steps = json.loads(out.stdout.strip().splitlines()[-1])

    def changes(self):
        found = [step for step in self.steps if "tags" in step]
        self.assertEqual(len(found), 9)
        return found

    def test_every_row_is_where_swiftui_put_it(self):
        for step in self.changes():
            with self.subTest(step["change"]):
                self.assertEqual(len(step["real"]), 4)
                self.assertEqual(step["tags"], step["real"])

    def test_the_changes_moved_the_rows(self):
        self.assertGreater(len({step["real"][0] for step in self.changes()}), 5)

    def test_a_row_keeps_what_its_tag_saw(self):
        # A tree that comes too early lacks the row's new tag, whose values must still be there for the next tree.
        for step in self.changes():
            with self.subTest(step["change"]):
                self.assertTrue(any(line.startswith("Text") for line in step["saw"]), step["saw"])

    def test_a_still_app_is_not_asked_again(self):
        self.assertEqual(self.steps[-1]["trees"][-1], 0)

    def test_old_tags_are_let_go(self):
        # Every change runs all 19 tags or most of them: only the last ones may still be kept.
        last = self.steps[-1]
        self.assertGreater(last["live"], 0)
        self.assertLess(last["kept"], 3 * last["live"])


if __name__ == "__main__":
    unittest.main()
