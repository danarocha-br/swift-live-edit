"""Which scheme the build uses (`build.find_scheme`), and plan 10 step 8: a project made by Xcode today shares none."""
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build
from helper.reasons import Refusal


class FindScheme(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = Path(self.tmp.name) / "App.xcodeproj"
        self.project.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def share(self, *names):
        d = self.project / "xcshareddata" / "xcschemes"
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / f"{n}.xcscheme").write_text("<Scheme/>")

    def test_the_config_wins(self):
        self.share("App", "Other")
        self.assertEqual(build.find_scheme(self.project, "Other", "Target"), "Other")

    def test_the_shared_scheme_named_for_the_project(self):
        self.share("App", "Other")
        self.assertEqual(build.find_scheme(self.project, None, "Target"), "App")

    def test_the_only_shared_scheme(self):
        self.share("Only")
        self.assertEqual(build.find_scheme(self.project, None, "Target"), "Only")

    def test_none_shared_builds_the_app_targets_own_scheme(self):
        self.assertEqual(build.find_scheme(self.project, None, "Ordinary"), "Ordinary")

    def test_none_shared_and_no_target_is_refused(self):
        with self.assertRaises(Refusal) as c:
            build.find_scheme(self.project, None)
        self.assertEqual(c.exception.id, "scheme-ambiguous")

    def test_several_shared_and_none_for_the_project_is_refused(self):
        self.share("A", "B")
        with self.assertRaises(Refusal) as c:
            build.find_scheme(self.project, None, "Target")
        self.assertEqual(c.exception.id, "scheme-ambiguous")


if __name__ == "__main__":
    unittest.main()
