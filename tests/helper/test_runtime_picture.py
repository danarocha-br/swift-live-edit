"""Slice 8 step 15 (#16, #20): the runtime's lines for the In the app picture, read from a harness compiled with the runtime
and run offscreen. The shot answers `scale` and `points`; every layer in `state` has `visible`, its rect clipped by its
clipping ancestors and the window's content, or null when nothing of it shows; `state` has the window's size in points."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build

HARNESS = Path(__file__).resolve().parent.parent / "fixtures" / "picture" / "main.swift"

MANIFEST = {
    "App/Pic.swift:1:1": ("VStack", False),
    "App/Pic.swift:2:5": ("Text", False),
    "App/Pic.swift:4:5": ("VStack", True),
    "App/Pic.swift:5:9": ("Color", False),
    "App/Pic.swift:6:9": ("Color", False),
}


def entry(key, name, clips):
    path, line, col = key.rsplit(":", 2)
    return {"key": key, "path": path, "line": int(line), "column": int(col), "name": name, "enclosing": "", "excerpt": "",
            "modifiers": [], "clips": clips, "decoration": False}


@unittest.skipIf(os.environ.get("LIVE_EDIT_SKIP_SWIFT") == "1", "needs Xcode's swiftc (LIVE_EDIT_SKIP_SWIFT=1 skips)")
class RuntimePictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        exe = base / "harness"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "PictureHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, build.RUNTIME_SRC.glob("*.swift"))),
                            str(HARNESS), "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        manifest = base / "manifest.json"
        manifest.write_text(json.dumps({k: entry(k, n, c) for k, (n, c) in MANIFEST.items()}))
        cls.png = base / "shot.png"
        bridge = base / "bridge"
        bridge.mkdir()
        out = subprocess.run([str(exe), str(cls.png)], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "LIVE_EDIT_MANIFEST": str(manifest), "LIVE_EDIT_BRIDGE_DIR": str(bridge)})
        if out.returncode != 0:
            raise AssertionError("the harness failed:\n" + out.stderr[-3000:])
        cls.out = json.loads(out.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def layer(self, key):
        return self.out["layers"][key]

    def test_state_has_the_window_size_in_points(self):
        self.assertEqual(self.out["windowSize"], [400, 260])

    def test_a_shot_answers_scale_and_points(self):
        shot = self.out["shot"]
        self.assertTrue(shot["ok"], shot)
        self.assertEqual(shot["scale"], self.out["backingScale"])
        self.assertEqual(shot["points"], [400, 260])
        self.assertEqual((shot["width"], shot["height"]), (400 * shot["scale"], 260 * shot["scale"]))

    def test_a_view_wholly_inside_shows_its_whole_rect(self):
        # The clipping box's first child is 100 pt tall in a 50 pt box: its top half shows.
        red = self.layer("App/Pic.swift:5:9")
        self.assertEqual(red["rect"][3], 100)
        self.assertEqual(red["visible"][3], 50)
        self.assertEqual(red["visible"][:3], red["rect"][:3])

    def test_a_view_past_the_window_edge_is_clipped_to_the_window(self):
        top = self.layer("App/Pic.swift:2:5")
        x, y, w, h = top["visible"]
        self.assertLess(top["rect"][1], 0, top)  # the 300 pt root is centred in the 260 pt window
        self.assertEqual(y, 0)
        self.assertLess(h, top["rect"][3])
        self.assertLessEqual(x + w, 400)

    def test_a_view_wholly_clipped_has_null_visible(self):
        blue = self.layer("App/Pic.swift:6:9")
        self.assertTrue(blue["hasVisible"])
        self.assertIsNone(blue["visible"])
        self.assertEqual(blue["rect"][3], 100)


if __name__ == "__main__":
    unittest.main()
