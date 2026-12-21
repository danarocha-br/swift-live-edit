"""Slice 9 step 5 (#37 Q4): ⌥↓ on a type declared in its caller's own file lands on that type's body, and ⌥↑ retraces it.
The runtime's answers from a harness compiled with the runtime and run offscreen."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build

HARNESS = Path(__file__).resolve().parent.parent / "fixtures" / "walk-definition" / "main.swift"

MANIFEST = {
    "App/Today.swift:4:13": ("VStack", "Screen.body"),
    "App/Today.swift:5:17": ("ActivityRow", "Screen.body"),
    "App/Today.swift:6:17": ("Badge", "Screen.body"),
    "App/Today.swift:24:9": ("HStack", "ActivityRow.body"),
    "App/Today.swift:25:17": ("Text", "ActivityRow.body"),
    "Kit/Badge.swift:3:27": ("Text", "Badge.body"),
}


def entry(key, name, enclosing):
    path, line, col = key.rsplit(":", 2)
    return {"key": key, "path": path, "line": int(line), "column": int(col), "name": name, "enclosing": enclosing,
            "excerpt": "", "modifiers": [], "clips": False, "decoration": False}


class WalkDefinitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        exe = base / "harness"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "WalkDefinitionHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, build.RUNTIME_SRC.glob("*.swift"))),
                            str(HARNESS), "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        manifest = base / "manifest.json"
        manifest.write_text(json.dumps({k: entry(k, *v) for k, v in MANIFEST.items()}))
        out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "LIVE_EDIT_MANIFEST": str(manifest)})
        if out.returncode != 0:
            raise AssertionError("the harness failed:\n" + out.stderr[-3000:])
        cls.out = json.loads(out.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_down_on_a_row_declared_in_its_callers_file_lands_on_its_body(self):
        self.assertEqual(self.out["row"]["down"], "App/Today.swift:24:9", self.out)

    def test_up_retraces_it(self):
        self.assertEqual(self.out["row"]["up"], "App/Today.swift:5:17", self.out)
        self.assertEqual(self.out["row"]["downAgain"], "App/Today.swift:24:9", self.out)

    def test_a_component_from_another_file_goes_in_and_back_as_before(self):
        self.assertEqual(self.out["badge"], {"down": "Kit/Badge.swift:3:27", "up": "App/Today.swift:6:17",
                                             "downAgain": "Kit/Badge.swift:3:27"})


if __name__ == "__main__":
    unittest.main()
