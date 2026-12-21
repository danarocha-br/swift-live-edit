"""Plan 10 step 11: how `swift-live-edit start`'s answer tells the skill that a repair could fix it."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401  the plugin on sys.path
from helper import build, config, reasons, setup


SKILL = Path(__file__).resolve().parents[2] / "plugins/live-edit/skills/run/SKILL.md"


def failed(reason_id: str) -> dict:
    """A start that failed in setup: the refusal is in the row, as `failed_row` and `run_setup` put it."""
    return {"ok": False, "error": "no", "refusal": {"id": reason_id}, "steps": []}


class RepairMark(unittest.TestCase):
    def test_an_entry_that_no_longer_matches_is_marked(self):
        for reason_id in ("anchor-changed", "redirect-anchor-changed", "window-not-found", "several-windows", "no-window",
                          "data-none-contradicted", "scheme-ambiguous", "scheme-missing", "project-ambiguous",
                          "project-missing", "project-several-apps", "copy-extra-missing"):
            with self.subTest(reason_id):
                self.assertIs(reasons.mark_repair(failed(reason_id))["repair"], True)

    def test_the_skill_says_what_to_change_for_each(self):
        repair = SKILL.read_text().split("\n## Repair\n")[1].split("\n## ")[0]
        for reason_id in sorted(reasons.REPAIRABLE):
            with self.subTest(reason_id):
                self.assertIn(f"`{reason_id}`", repair)

    def test_other_refusals_are_left_alone(self):
        for reply in (failed("app-group"), failed("config-bad"), failed("redirect-uncovered"),
                      {"ok": False, "id": "config-missing"}, {"ok": False, "error": "boom"}, {"ok": True, "steps": []}):
            with self.subTest(reply):
                self.assertEqual(reasons.mark_repair(dict(reply)), reply)

    def test_a_start_with_no_data_file_names_the_file_that_was_looked_for(self):
        reply = {"ok": True, "steps": [{"step": "read config"},
                                       {"step": "copy data", "mode": "no-file", "missing": "/x/default.store"}]}
        self.assertEqual(reasons.mark_repair(reply)["noDataFile"], "/x/default.store")
        self.assertNotIn("noDataFile", reasons.mark_repair({"ok": True, "steps": [{"step": "copy data", "mode": "copy"}]}))
        reused = {"ok": True, "steps": [{"step": "copy data", "mode": "copy", "sourceGone": "/x/default.store"}]}
        self.assertEqual(reasons.mark_repair(reused)["noDataFile"], "/x/default.store")


class GoneEntries(unittest.TestCase):
    """A project or a scheme that `live-edit.json` names and that isn't there any more is a refusal a repair can fix."""

    def test_a_named_project_that_is_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(reasons.Refusal) as said:
                config.find_project(SimpleNamespace(root=Path(folder), project="Old.xcodeproj"))
        self.assertEqual(said.exception.id, "project-missing")
        self.assertEqual(said.exception.sentence, "`live-edit.json` names the project `Old.xcodeproj`, and there's no "
                         "project at that path. Update `project` in `live-edit.json`.")

    def build(self, error: str):
        ctx = SimpleNamespace(worktree=Path("/w"), copy=Path("/c"), derived_data=Path("/d"),
                              facts=SimpleNamespace(project="App.xcodeproj", target_name="App", sandboxed=False),
                              config=SimpleNamespace(scheme="Old"),
                              paths=SimpleNamespace(commands_dir=lambda _: Path("/l")))
        with mock.patch.object(build, "build", side_effect=build.BuildFailed(error)):
            setup.do_build(ctx, "setup", False)

    def test_a_named_scheme_that_is_gone(self):
        with self.assertRaises(reasons.Refusal) as said:
            self.build('xcodebuild: error: The project named "App" does not contain a scheme named "Old". The -list ...')
        self.assertEqual(said.exception.id, "scheme-missing")
        self.assertEqual(said.exception.sentence, "`live-edit.json` names the scheme `Old`, and `App.xcodeproj` has no "
                         "scheme by that name. Update `scheme` in `live-edit.json`.")

    def test_any_other_build_error_stays_one(self):
        with self.assertRaises(build.BuildFailed):
            self.build("A.swift:1: error: nope")

    def check(self, listed: str, files=(), folder_of=("xcshareddata",), fails=None) -> mock.MagicMock:
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder) / "App.xcodeproj"
            schemes = project.joinpath(*folder_of, "xcschemes")
            schemes.mkdir(parents=True)
            for name in files:
                (schemes / f"{name}.xcscheme").touch()
            with mock.patch.object(build.subprocess, "run", return_value=SimpleNamespace(stdout=listed),
                                   side_effect=fails) as run:
                build.check_scheme(project, "App.xcodeproj", "Old")
        return run

    def test_a_scheme_with_no_file_is_asked_of_xcodebuild(self):
        with self.assertRaises(reasons.Refusal) as said:
            self.check('{"project": {"schemes": ["New"]}}')
        self.assertEqual(said.exception.id, "scheme-missing")

    def test_a_scheme_that_is_there_passes(self):
        self.check("", files=("Old",)).assert_not_called()  # its file says so
        self.check('{"project": {"schemes": ["Old"]}}')  # one xcodebuild makes on demand
        self.check("xcodebuild: error")  # not told: the build says so itself
        self.check("", fails=build.subprocess.TimeoutExpired("xcodebuild", 1))
        self.check("", fails=OSError("no xcodebuild"))

    def test_a_scheme_file_of_another_user_does_not_count(self):
        with self.assertRaises(reasons.Refusal):
            self.check('{"project": {"schemes": ["New"]}}', files=("Old",), folder_of=("xcuserdata", "x.xcuserdatad"))


if __name__ == "__main__":
    unittest.main()
