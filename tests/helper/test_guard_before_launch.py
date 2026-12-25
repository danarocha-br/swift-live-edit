"""Plan 10 step 5, the helper's half.

- Rule 57: before each launch of an app on the private home folder, the copy's App file holds the guard, or nothing is
  launched. Checked through the real generator on the sample app, and with stand-ins for what can go wrong.
- Every copy's project says `-interposable` (plan 10 step 6, finding 1), and the build's own command is unchanged.
"""
from __future__ import annotations

import difflib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from helper import build, config as C, setup
from helper.config import Config, DataSection
from helper.reasons import Refusal

GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"
HOME = DataSection(none=False, file="default.store", base="container", redirect="home")


def ctx_for(base: Path, data: DataSection, worktree: Path | None = None) -> SimpleNamespace:
    cfg = Config(root=worktree or base / "wt", schema=1, entry_points=[], data=data)
    return SimpleNamespace(config=cfg, worktree=cfg.root, copy=base / "copy", gen_state=base / "gen", paths=None)


class StandIns(unittest.TestCase):
    """What the check does with each answer, with a stand-in generator."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base / "gen").mkdir()
        (self.base / "copy/App").mkdir(parents=True)
        self.ctx = ctx_for(self.base, HOME)
        self.app = "App/MyApp.swift"
        (self.base / "copy" / self.app).write_text(
            "import SwiftUI\n\n@main\nstruct MyApp: App {" + setup.GUARD_DECLARATION + " ... }()\n"
            "    var body: some Scene { WindowGroup { Text(\"a\") } }\n}\n")
        self.state(appFile=self.app)
        self.answer = {"ok": True, "app": {"file": self.app, "type": "MyApp", "line": 4, "guardLine": 4}}
        self.calls = []

    def state(self, **keys):
        (self.base / "gen/gen-state.json").write_text(json.dumps(keys))

    def run_gen(self, argv, **kw):
        self.calls.append(argv)
        return SimpleNamespace(returncode=0 if self.answer.get("ok") else 1, stdout=json.dumps(self.answer) + "\n", stderr="")

    def check(self):
        with mock.patch.object(setup.subprocess, "run", self.run_gen):
            return setup.check_guard(self.ctx, gen=Path("/gen"))

    def refused(self) -> str:
        with self.assertRaises(Refusal) as cm:
            self.check()
        self.assertEqual(cm.exception.id, "guard-missing")
        self.assertTrue(cm.exception.sentence.startswith("I didn't launch the app: the guard that keeps it off its real data "
                                                         "isn't in the copy ("))
        self.assertTrue(cm.exception.sentence.endswith("). Run /swift-live-edit:run again to make the copy anew."))
        return cm.exception.sentence

    def test_the_guard_on_the_app_structs_brace_line_passes(self):
        self.assertEqual(self.check(), {"guard": f"{self.app}:4"})
        self.assertEqual(self.calls, [["/gen", "survey", str(self.base / "wt"), "--options", str(self.base / "gen/options.json")]])

    def test_the_line_is_read_in_the_copy(self):
        """The clone's App file never holds the guard: what is checked is the copy, which is what was built."""
        (self.base / "wt/App").mkdir(parents=True)
        plain = "import SwiftUI\n\n@main\nstruct MyApp: App {\n}\n"
        (self.base / "wt" / self.app).write_text(plain)
        self.assertEqual(self.check(), {"guard": f"{self.app}:4"})
        (self.base / "copy" / self.app).write_text(plain)
        self.assertIn("line 4 has no guard", self.refused())

    def test_apps_with_their_own_redirect_are_not_checked(self):
        self.ctx = ctx_for(self.base, DataSection(none=False, folder="App", file="App.sqlite"))
        self.assertEqual(self.check(), {})
        self.ctx = ctx_for(self.base, DataSection(none=True))
        self.assertEqual(self.check(), {})
        self.assertEqual(self.calls, [])

    def test_no_app_file_recorded(self):
        self.state(appFile=None)
        self.assertIn("(no App file recorded)", self.refused())
        self.assertEqual(self.calls, [])

    def test_no_state_at_all(self):
        (self.base / "gen/gen-state.json").unlink()
        self.assertIn("(no App file recorded)", self.refused())

    def test_a_line_without_the_guard(self):
        (self.base / "copy" / self.app).write_text("@main\nstruct MyApp: App {\n}\n")
        self.answer["app"]["guardLine"] = 2
        self.assertIn(f"(`{self.app}` line 2 has no guard)", self.refused())

    def test_the_guard_on_another_line(self):
        self.answer["app"]["guardLine"] = 5
        self.assertIn("line 5 has no guard", self.refused())

    def test_a_line_past_the_end(self):
        self.answer["app"]["guardLine"] = 99
        self.assertIn("line 99 has no guard", self.refused())

    def test_the_app_in_another_file(self):
        self.answer["app"]["file"] = "App/Other.swift"
        self.assertIn(f"(the copy's App struct isn't in `{self.app}`)", self.refused())

    def test_the_survey_fails(self):
        self.answer = {"ok": False, "id": "no-app", "error": "…"}
        self.assertIn("App struct isn't in", self.refused())

    def test_the_survey_finds_no_app(self):
        self.answer = {"ok": True, "app": None}
        self.refused()

    def test_a_survey_that_times_out_still_says_why(self):
        def stuck(argv, **kw):
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        with mock.patch.object(setup.subprocess, "run", stuck):
            with self.assertRaises(Refusal) as cm:
                setup.check_guard(self.ctx, gen=Path("/gen"))
        self.assertEqual(cm.exception.id, "guard-missing")
        self.assertIn("(the check couldn't read the app: TimeoutExpired)", cm.exception.sentence)

    def test_a_generator_that_cant_be_built_still_says_why(self):
        def broken(paths, ledger=None):
            raise build.BuildFailed("swift build failed")
        with mock.patch.object(setup.build, "ensure_generator", broken):
            with self.assertRaises(Refusal) as cm:
                setup.check_guard(self.ctx)
        self.assertIn("(the check couldn't read the app: BuildFailed)", cm.exception.sentence)

    def test_a_copy_without_the_app_file(self):
        (self.base / "copy" / self.app).unlink()
        self.assertIn("(the check couldn't read the app: FileNotFoundError)", self.refused())


class GuardText(unittest.TestCase):
    """The helper looks for the generator's own guard: if either side changes alone, every launch would be refused."""

    def test_the_declaration_is_the_generators(self):
        swift = (Path(build.__file__).resolve().parents[1] / "generator/Sources/LiveEditGenCore/AppShape.swift").read_text()
        guard = swift[swift.index("let guardText ="):]
        self.assertIn(f'" {setup.GUARD_DECLARATION} let __leSet', guard[:400])


class LaunchOrder(unittest.TestCase):
    """The check comes before anything is started: a refusal leaves no process and no data line behind."""

    def test_a_missing_guard_launches_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "gen").mkdir()
            ctx = ctx_for(Path(d), HOME)
            with mock.patch.object(setup.appctl, "running", lambda paths: False), \
                    mock.patch.object(setup.appctl, "launch") as launch, \
                    mock.patch.object(setup.build, "product") as product:
                with self.assertRaises(Refusal) as cm:
                    setup.launch(ctx, None, {"mode": "copy", "folder": d})
            self.assertEqual(cm.exception.id, "guard-missing")
            launch.assert_not_called()
            product.assert_not_called()


@unittest.skipUnless(Path("/usr/bin/swift").exists(), "needs the Swift toolchain")
class RealGenerator(unittest.TestCase):
    """The sample app through the real `all` with `"redirect": "home"` and no entry points, then the check."""

    @classmethod
    def setUpClass(cls):
        if not GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(GEN.parents[2])], check=True, capture_output=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        real = sample_app.make(None, base / "wt")
        subprocess.run(["git", "init", "-q", "-b", "main", str(real)], check=True)  # the generator lists files with git
        subprocess.run(["git", "-C", str(real), "add", "-A"], check=True)
        (base / "gen").mkdir()
        self.ctx = ctx_for(base, HOME, worktree=real)
        facts = C.ProjectFacts("Ordinary.xcodeproj", "Ordinary", ["Ordinary"], [])
        opts = C.gen_options(self.ctx.config, facts, build.RUNTIME_SRC)
        self.assertEqual((opts["redirect"], opts["entryPoints"]), ("home", []))
        (base / "gen/options.json").write_text(json.dumps(opts))
        r = subprocess.run([str(GEN), "all", str(real), str(base / "copy"), str(base / "gen"), "--options",
                            str(base / "gen/options.json")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.app = json.loads((base / "gen/gen-state.json").read_text())["appFile"]

    def test_the_generated_copy_passes(self):
        out = setup.check_guard(self.ctx, gen=GEN)
        self.assertEqual(self.app, sample_app.APP)
        self.assertRegex(out["guard"], rf"^{sample_app.APP}:\d+$")
        line = int(out["guard"].rsplit(":", 1)[1])
        self.assertIn("struct OrdinaryApp: App {", (self.ctx.copy / self.app).read_text().split("\n")[line - 1])

    def test_a_copy_without_the_guard_is_refused(self):
        """As if the copy's App file had been written untagged: the App struct is there, its guard isn't."""
        path = self.ctx.copy / self.app
        text = path.read_text()
        start = text.index(setup.GUARD_DECLARATION)
        end = text.index("}()", start) + len("}()")
        path.write_text(text[:start] + text[end:])
        with self.assertRaises(Refusal) as cm:
            setup.check_guard(self.ctx, gen=GEN)
        self.assertEqual(cm.exception.id, "guard-missing")
        self.assertIn("has no guard", cm.exception.sentence)


class Interposable(unittest.TestCase):
    """Plan 10 step 6, finding 1: on an Xcode 27 project the prime failed until the copy's project said `-interposable`.
    Every copy's project says it now, not only a classic one's."""

    def generate(self, classic: bool, target_name: str | None) -> tuple[list, dict]:
        marked = []
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            (base / "gen").mkdir()
            (base / "state").mkdir()
            ctx = SimpleNamespace(worktree=base / "wt", wt=base / "state", copy=base / "copy", gen_state=base / "gen",
                                  paths=None, config=None,
                                  facts=SimpleNamespace(classic=classic, target_name=target_name, project="A.xcodeproj",
                                                        app_module="A"))
            ok = SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "runtime": {"module": "Kit"}}) + "\n", stderr="")
            with mock.patch.object(setup.build, "ensure_generator", lambda paths, ledger=None: Path("/gen")), \
                    mock.patch.object(setup.envkeys, "keys_for", lambda **kw: []), \
                    mock.patch.object(setup.config, "gen_options", lambda cfg, facts, runtime: {}), \
                    mock.patch.object(setup.subprocess, "run", lambda argv, **kw: ok), \
                    mock.patch.object(setup, "swift_files", lambda ctx: []), \
                    mock.patch.object(setup.build, "mark_interposable",
                                      lambda copy, project, target: marked.append((project, target)) or {"interposable": "added"}):
                out = setup.generate(ctx, None)
        return marked, out

    def test_a_project_with_synchronized_folders_is_marked(self):
        marked, out = self.generate(classic=False, target_name="Ordinary")
        self.assertEqual(marked, [("A.xcodeproj", "Ordinary")])
        self.assertEqual(out["interposable"], "added")

    def test_a_classic_project_still_is(self):
        self.assertEqual(self.generate(classic=True, target_name="Maccy")[0], [("A.xcodeproj", "Maccy")])

    def test_no_target_name_marks_nothing(self):
        marked, out = self.generate(classic=False, target_name=None)
        self.assertEqual(marked, [])
        self.assertNotIn("interposable", out)

    def test_the_sample_apps_project_is_marked_in_its_debug_configuration(self):
        """The real Xcode 27 project file: only the app target's Debug `OTHER_LDFLAGS` gains the flag."""
        with tempfile.TemporaryDirectory() as d:
            copy = sample_app.make(None, Path(d) / "copy")
            pbx = copy / sample_app.PROJECT
            before = pbx.read_text()
            self.assertNotIn("-interposable", before)
            self.assertEqual(build.mark_interposable(copy, "Ordinary.xcodeproj", "Ordinary"), {"interposable": "added"})
            self.assertEqual(build.mark_interposable(copy, "Ordinary.xcodeproj", "Ordinary"), {"interposable": "already"})
            after = pbx.read_text()
            self.assertEqual(after.count("-interposable"), 1)
            diff = list(difflib.ndiff(before.split("\n"), after.split("\n")))
            self.assertEqual([l for l in diff if l.startswith("- ")], [])
            self.assertEqual([l[2:].strip() for l in diff if l.startswith("+ ")],
                             ["OTHER_LDFLAGS = (", '"$(inherited)",', '"-Xlinker",', '"-interposable",', ");"])


class BuildCommand(unittest.TestCase):
    """The build's own command is as it was for Tidepool and Maccy: the flag in the project file adds nothing to it."""

    def test_tidepool(self):
        with mock.patch.object(build, "host_arch", lambda: "arm64"):
            argv = build.xcodebuild_argv("app/Tidepool.xcodeproj", "Tidepool", Path("/dd"), sandbox_off=False)
        self.assertEqual(argv, [
            "/usr/bin/xcodebuild", "build", "-project", "app/Tidepool.xcodeproj", "-scheme", "Tidepool", "-configuration",
            "Debug", "-destination", "platform=macOS,arch=arm64", "-derivedDataPath", "/dd", "CODE_SIGN_IDENTITY=-",
            "DEVELOPMENT_TEAM=", "CODE_SIGN_STYLE=Manual", "ENABLE_HARDENED_RUNTIME=NO", "EMIT_FRONTEND_COMMAND_LINES=YES",
            "OTHER_LDFLAGS=-Xlinker -interposable"])

    def test_maccy(self):
        with mock.patch.object(build, "host_arch", lambda: "arm64"):
            argv = build.xcodebuild_argv("Maccy.xcodeproj", "Maccy", Path("/dd"), sandbox_off=True)
        self.assertEqual(argv, [
            "/usr/bin/xcodebuild", "build", "-project", "Maccy.xcodeproj", "-scheme", "Maccy", "-configuration",
            "Debug", "-destination", "platform=macOS,arch=arm64", "-derivedDataPath", "/dd", "CODE_SIGN_IDENTITY=-",
            "DEVELOPMENT_TEAM=", "CODE_SIGN_STYLE=Manual", "ENABLE_HARDENED_RUNTIME=NO", "EMIT_FRONTEND_COMMAND_LINES=YES",
            "OTHER_LDFLAGS=-Xlinker -interposable", "ENABLE_APP_SANDBOX=NO", "CODE_SIGN_ENTITLEMENTS="])


if __name__ == "__main__":
    unittest.main()
