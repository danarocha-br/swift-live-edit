"""Slice 7 step 4 (#10, #11): custom modifiers in the pick and the layers tree. The helper's map, and the runtime's answers
from a harness compiled with the runtime and run offscreen, with and without the map."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build, index as index_mod

HARNESS = Path(__file__).resolve().parent.parent / "fixtures" / "modifier-pick" / "main.swift"

MANIFEST = {
    "App/Root.swift:1:1": "VStack",
    "Kit/ComposerBar.swift:178:9": "Text",
    "Kit/LineHeight.swift:42:16": "font",
    "App/Home.swift:20:13": "Text",
    "Kit/Card.swift:12:9": "padding",
    "Kit/Card.swift:12:30": "RoundedRectangle",
}


def entry(key, name):
    path, line, col = key.rsplit(":", 2)
    return {"key": key, "path": path, "line": int(line), "column": int(col), "name": name, "enclosing": "", "excerpt": "",
            "modifiers": [], "clips": False, "decoration": False}


class MapTests(unittest.TestCase):
    REPORT = {"ok": True, "files": {
        "packages/ds/Sources/DesignSystem/support/LineHeight.swift": {"modifiers": [{"name": "typeStyle", "body": [40, 45]}]},
        "packages/ds/Sources/DesignSystem/Card.swift": {"modifiers": [{"name": "card", "body": [10, 14]},
                                                                       {"name": "Pill", "body": [30, 32]}]},
        "App/Home.swift": {"components": [{"name": "Home"}]},
        "App/Ext.swift": {"modifiers": [{"name": "glow", "body": [3, 5]}]},
    }}

    def test_body_lines_by_the_tags_file_key(self):
        self.assertEqual(index_mod.modifier_map(self.REPORT, "Tidepool"), {
            "Tidepool/Ext.swift": [[3, 5]],
            "DesignSystem/Card.swift": [[10, 14], [30, 32]],
            "DesignSystem/LineHeight.swift": [[40, 45]],
        })

    def test_written_only_when_it_changes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "modifiers.json"
            self.assertTrue(index_mod.write_modifier_map(path, self.REPORT, "App"))
            self.assertFalse(index_mod.write_modifier_map(path, self.REPORT, "App"))
            self.assertFalse(index_mod.write_modifier_map(path, {"ok": False}, "App"))
            self.assertIn("DesignSystem/LineHeight.swift", json.loads(path.read_text()))

    def test_a_start_while_one_runs_runs_once_more_after_it(self):
        idx = index_mod.Index(lambda: None, Path("/nonexistent"), Path("/nonexistent"))
        gate = threading.Event()
        runs = []

        def refresh():
            runs.append(1)
            gate.wait(2)
            return {"ok": True}
        idx.refresh = refresh
        seen = []
        idx.after = seen.append
        idx.start()
        time.sleep(0.05)
        idx.start()
        idx.start()
        gate.set()
        for _ in range(100):
            if idx._thread is None:
                break
            time.sleep(0.02)
        self.assertEqual((len(runs), len(seen)), (2, 2))


class RuntimePickTests(unittest.TestCase):
    """Request #8's shape: a Text styled by a modifier whose body is tagged, and a modifier that draws a background."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        exe = base / "harness"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "ModifierPickHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, build.RUNTIME_SRC.glob("*.swift"))),
                            str(HARNESS), "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        manifest = base / "manifest.json"
        manifest.write_text(json.dumps({k: entry(k, n) for k, n in MANIFEST.items()}))
        mods = base / "modifiers.json"
        mods.write_text(json.dumps({"Kit/LineHeight.swift": [[40, 45]], "Kit/Card.swift": [[10, 14]]}))

        def run(with_map):
            env = {**os.environ, "LIVE_EDIT_MANIFEST": str(manifest)}
            if with_map:
                env["LIVE_EDIT_MODIFIERS"] = str(mods)
            out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, env=env)
            if out.returncode != 0:
                raise AssertionError("the harness failed:\n" + out.stderr[-3000:])
            return json.loads(out.stdout.strip().splitlines()[-1])
        cls.before = run(False)
        cls.after = run(True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def picks(self, out, key):
        return [line for line in out["column"] if line.split(" ")[1] == key]

    def test_without_the_map_the_text_is_picked_inside_the_modifier(self):
        self.assertTrue(self.picks(self.before, "Kit/LineHeight.swift:42:16"), self.before["column"])

    def test_with_it_the_call_site_text_is_picked(self):
        self.assertFalse(self.picks(self.after, "Kit/LineHeight.swift:42:16"), self.after["column"])
        lifted = [line for line in self.after["column"] if "| Kit/LineHeight.swift:42:16 |" in line]
        self.assertTrue(lifted)
        for line in lifted:
            self.assertTrue(line.split(" ")[1] == "Kit/ComposerBar.swift:178:9", line)

    def test_a_shape_the_modifier_draws_selects_the_call_site(self):
        self.assertTrue(self.picks(self.before, "Kit/Card.swift:12:30") or self.picks(self.before, "Kit/Card.swift:12:9"),
                        self.before["column"])
        self.assertFalse([line for line in self.after["column"] if line.split(" ")[1].startswith("Kit/Card.swift")])
        self.assertTrue(self.picks(self.after, "App/Home.swift:20:13"))

    def test_points_off_the_modifiers_pick_as_before(self):
        for b, a in zip(self.before["column"], self.after["column"]):
            if "Kit/LineHeight" in b or "Kit/Card" in b:
                continue
            self.assertEqual(b, a.replace(" | - |", " | - |"))

    def test_modifier_layers_are_not_rows(self):
        self.assertTrue([r for r in self.before["rows"] if "Kit/LineHeight.swift:42:16" in r], self.before["rows"])
        self.assertEqual([r for r in self.after["rows"] if "LineHeight" in r or "Card.swift" in r], [])
        self.assertIn("Kit/ComposerBar.swift:178:9", " ".join(self.after["rows"]))

    def test_up_from_a_modifier_layer_skips_the_modifiers_own_layers(self):
        self.assertEqual(self.after["upFromShape"], "App/Home.swift:20:13")


if __name__ == "__main__":
    unittest.main()
