"""A scheme's name is anything Xcode takes, spaces and hyphens included, and it reaches `xcodebuild` as one
argument of its own."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build, config, onboard
from helper.reasons import Refusal

# Each was tried with Xcode 27's `xcodebuild -showBuildSettings -scheme`.
NAMES = ["My App", "my-app", "-lead", "App (Dev)", "Ünï", "it's", 'q"uote', "a;b", "$(HOME)", "a&b", "a:b", "a\\b"]
NOT_NAMES = ["", "a/b", "../x", "a\nb", "a\tb", "a\0b", "a\u2028b", "\ud800", "x" * 247, "é" * 124, 3, ["App"]]


class SchemeNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "App.xcodeproj"

    def parse(self, scheme):
        import json
        return config.parse(self.root, json.dumps({"schema": 1, "data": "none", "scheme": scheme}).encode())

    def share(self, *names):
        d = self.project / "xcshareddata" / "xcschemes"
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / f"{n}.xcscheme").write_text("<Scheme/>")

    def test_the_config_takes_a_name_as_it_is(self):
        for name in [*NAMES, "x" * 246]:
            with self.subTest(name):
                self.assertEqual(self.parse(name).scheme, name)

    def test_what_cant_be_a_schemes_name_is_refused(self):
        for bad in NOT_NAMES:
            with self.subTest(bad=bad):
                with self.assertRaises(Refusal) as c:
                    self.parse(bad)
                self.assertEqual(c.exception.id, "config-bad")
                self.assertIn("`scheme` must be a scheme's name", c.exception.sentence)

    def test_it_is_one_argument_of_xcodebuild(self):
        for name in NAMES:
            with self.subTest(name):
                scheme = build.find_scheme(self.project, self.parse(name).scheme)
                argv = build.xcodebuild_argv("App.xcodeproj", scheme, self.root / "dd")
                self.assertEqual(argv[argv.index("-scheme") + 1], name)
                self.assertEqual(argv.count(name), 1)

    def test_a_shared_one_passes_the_check_before_a_start(self):
        self.share(*NAMES)
        for name in NAMES:
            with self.subTest(name):
                build.check_scheme(self.project, "App.xcodeproj", self.parse(name).scheme)  # no refusal, no `xcodebuild`

    def test_onboard_offers_only_what_the_config_takes(self):
        self.share("My App", "my-app", "tab\there")
        self.assertEqual(onboard._shared_schemes(self.project), ["My App", "my-app"])


if __name__ == "__main__":
    unittest.main()
