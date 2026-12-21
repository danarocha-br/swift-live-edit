"""Slice 7 step 12 (Maccy): the selection heading's words for a Text. The runtime's `textPreview` and `short`, compiled
with a few Texts and run; a literal is a localized key, which reflects as `key: (key: <words>, hasFormatting: …)`."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[2] / "plugins/live-edit/runtime/LiveEditInspector.swift"


def method(src: str, head: str) -> str:
    i = src.index(head)
    return src[i:src.index("\n        }\n", i) + 10]


@unittest.skipUnless(shutil.which("xcrun"), "needs Xcode")
class TextPreview(unittest.TestCase):
    def test_words_of_literals_keys_and_verbatim_texts(self):
        src = RUNTIME.read_text()
        funcs = "\n".join(method(src, h).replace("private static func", "static func") for h in (
            "        private static func short(", "        private static func compact(", "        static func textPreview("))
        main = ("import SwiftUI\nenum R {\n" + funcs + "\n}\nlet name = \"Plain\"\n"
                "for t in [Text(\"Maccy\"), Text(verbatim: \"Hello\"), Text(name), Text(\"Archive instead\"),\n"
                "          Text(\"A very long title that goes on for more than forty characters\")] {\n"
                "    print(R.textPreview(R.short(t)) ?? \"nil\")\n}\n")
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "main.swift").write_text(main)
            r = subprocess.run(["xcrun", "swiftc", "-swift-version", "5", "main.swift", "-o", "t"], cwd=d,
                               capture_output=True, text=True, timeout=600)
            self.assertEqual(r.returncode, 0, r.stderr)
            out = subprocess.run([str(Path(d) / "t")], capture_output=True, text=True, timeout=60).stdout.splitlines()
        self.assertEqual(out, ['"Maccy"', '"Hello"', '"Plain"', '"Archive instead"',
                               '"A very long title that goes on for more "'])


if __name__ == "__main__":
    unittest.main()
