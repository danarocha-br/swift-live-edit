"""Plan 7 step 3 (#6): the environment taps. The helper's half (the custom keys' readers, the staged runtime, the dev route)
and the runtime's `env` answers, from a harness compiled with the runtime and run offscreen (no app)."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import build, envkeys

HARNESS = Path(__file__).resolve().parent.parent / "fixtures" / "env-taps" / "main.swift"


class KeyListTests(unittest.TestCase):
    def test_key_paths_are_normalized(self):
        self.assertEqual(envkeys.normalize("contentMargin"), "contentMargin")
        self.assertEqual(envkeys.normalize("\\.contentMargin"), "contentMargin")
        self.assertEqual(envkeys.normalize("\\EnvironmentValues.contentMargin"), "contentMargin")
        self.assertEqual(envkeys.normalize(" `default` "), "default")
        for bad in ("", "a.b", "\\.a.b", "1x", "x y", "x;y", 'x"', "env.x)"):
            self.assertIsNone(envkeys.normalize(bad), bad)

    def test_clean_keeps_order_and_drops_repeats(self):
        self.assertEqual(envkeys.clean(["b", "\\.a", "b", "bad key", "a"]), ["b", "a"])

    def test_the_input_is_the_environment_variable(self):
        self.assertEqual(envkeys.keys_for({"LIVE_EDIT_ENV_KEYS": "contentMargin, \\.panelNavigator  x.y"}),
                         ["contentMargin", "panelNavigator"])
        self.assertEqual(envkeys.keys_for({}), [])


class IndexKeyTests(unittest.TestCase):
    """The keys from step 2's index: declared in the runtime module's folder, and not private or fileprivate."""
    GEN = Path(__file__).resolve().parents[2] / "plugins/live-edit/generator/.build/release/live-edit-gen"

    def setUp(self):
        from types import SimpleNamespace
        if not self.GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(self.GEN.parents[2])], check=True, capture_output=True)
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "repo"
        ds = self.root / "ds/Sources/DesignSystem"
        (ds / "panel").mkdir(parents=True)
        (self.root / "kit/Sources/Feature").mkdir(parents=True)
        (ds / "panel/Gutter.swift").write_text(
            "import SwiftUI\nextension EnvironmentValues {\n    @Entry public var contentMargin: CGFloat = Space.gutter\n"
            "    @Entry fileprivate var tabOffset: CGFloat = 0\n    @Entry var fillProgress = 1.0\n}\n")
        (ds / "panel/Navigator.swift").write_text(
            "import SwiftUI\nextension EnvironmentValues {\n    @Entry public var navigator: Navigator?\n}\n")
        (self.root / "kit/Sources/Feature/Ribbon.swift").write_text(
            "import SwiftUI\nextension EnvironmentValues {\n    @Entry public var highlight: Set<UUID> = []\n}\n")
        subprocess.run(["/usr/bin/git", "-C", str(self.root), "init", "-q"], check=True)
        gen_state = base / "gen"
        gen_state.mkdir()
        self.ctx = SimpleNamespace(worktree=self.root, gen_state=gen_state, paths=SimpleNamespace(state=base / "state"))

    def tearDown(self):
        self.tmp.cleanup()

    def place_runtime(self):
        (self.ctx.gen_state / "gen-state.json").write_text(json.dumps(
            {"runtime": {"module": "DesignSystem", "folder": "ds/Sources/DesignSystem/LiveEditRuntime"}}))

    def test_none_before_the_runtime_is_placed(self):
        self.assertEqual(envkeys.keys_for({}, ctx=self.ctx, gen=lambda: self.GEN), [])

    def test_the_runtime_modules_readable_keys_in_declaration_order(self):
        self.place_runtime()
        self.assertEqual(envkeys.runtime_module_folder(self.ctx.gen_state), "ds/Sources/DesignSystem")
        self.assertEqual(envkeys.keys_for({}, ctx=self.ctx, gen=lambda: self.GEN),
                         ["contentMargin", "fillProgress", "navigator"])

    def test_the_input_still_overrides_the_index(self):
        self.place_runtime()
        self.assertEqual(envkeys.keys_for({"LIVE_EDIT_ENV_KEYS": "highlight"}, ctx=self.ctx, gen=lambda: self.GEN),
                         ["highlight"])

    def test_a_failed_index_gives_no_keys(self):
        self.place_runtime()
        self.assertEqual(envkeys.keys_for({}, ctx=self.ctx, gen=lambda: Path("/usr/bin/false")), [])


class GenerateTests(unittest.TestCase):
    """A first setup: the runtime module is known only after the generator ran once, so `generate` asks for the keys again
    and generates once more with their readers."""

    def setUp(self):
        from types import SimpleNamespace
        from helper import setup
        self.setup = setup
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "gen").mkdir()
        (base / "state").mkdir()
        self.ctx = SimpleNamespace(worktree=base / "wt", wt=base / "state", copy=base / "copy", gen_state=base / "gen", paths=None,
                                   config=None, facts=SimpleNamespace(classic=False, target_name=None))
        self.saved = (setup.build.ensure_generator, setup.envkeys.keys_for, setup.config.gen_options, setup.subprocess.run,
                      setup.swift_files)
        self.answers = [[], ["contentMargin"]]
        self.runs = []
        setup.build.ensure_generator = lambda paths, ledger=None: Path("/gen")
        setup.envkeys.keys_for = lambda environ=None, ctx=None, gen=None: self.answers.pop(0) if len(self.answers) > 1 \
            else self.answers[0]
        setup.config.gen_options = lambda cfg, facts, runtime: {"runtimeSource": str(runtime)}

        def run(argv, **kw):
            self.runs.append((argv[1], json.loads(Path(argv[-1]).read_text())["runtimeSource"]))
            return SimpleNamespace(returncode=0, stdout=json.dumps({"ok": True, "runtime": {}}) + "\n", stderr="")
        setup.subprocess.run = run
        setup.swift_files = lambda ctx: []  # it asks git, by the same `run`

    def tearDown(self):
        (self.setup.build.ensure_generator, self.setup.envkeys.keys_for, self.setup.config.gen_options,
         self.setup.subprocess.run, self.setup.swift_files) = self.saved
        self.tmp.cleanup()

    def test_keys_known_only_after_the_first_run_generate_again_with_the_staged_runtime(self):
        out = self.setup.generate(self.ctx, None)
        staged = str(self.ctx.gen_state / "runtime")
        self.assertEqual(self.runs, [("scan", str(build.RUNTIME_SRC)), ("all", str(build.RUNTIME_SRC)), ("all", staged)])
        self.assertEqual(out["envKeys"], ["contentMargin"])
        self.assertIn("env.contentMargin", (self.ctx.gen_state / "runtime" / envkeys.FILE).read_text())

    def test_the_same_keys_run_once(self):
        self.answers = [["contentMargin"]]
        self.setup.generate(self.ctx, None)
        self.assertEqual([r[0] for r in self.runs], ["scan", "all"])

    def test_the_tree_is_read_again_right_before_each_pass_that_copies_it(self):
        """A save during a Rebuild: what the build has is the tree the last pass copied (`Edits.tree_before_copy`)."""
        def before_copy(ctx):
            self.assertIs(ctx, self.ctx)
            self.assertTrue((ctx.gen_state / "options.json").exists())  # it says which files are in scope
            self.runs.append(("read", None))
        self.setup.generate(self.ctx, None, before_copy)
        self.assertEqual([r[0] for r in self.runs], ["scan", "read", "all", "read", "all"])


class SourceTests(unittest.TestCase):
    def test_no_keys_gives_the_runtimes_own_default_file(self):
        self.assertEqual(envkeys.swift_source([]), (build.RUNTIME_SRC / envkeys.FILE).read_text())

    def test_one_reader_per_key(self):
        text = envkeys.swift_source(["contentMargin", "\\.panelNavigator"])
        self.assertIn('nonisolated static let names: [String] = ["contentMargin", "panelNavigator"]', text)
        self.assertIn('"contentMargin": env.contentMargin as Any,', text)
        self.assertIn('"panelNavigator": env.panelNavigator as Any,', text)
        self.assertIn("#if DEBUG", text)

    def test_fingerprint_is_none_without_keys(self):
        self.assertIsNone(envkeys.fingerprint([]))
        self.assertIsNone(envkeys.fingerprint(["not a key"]))
        self.assertNotEqual(envkeys.fingerprint(["a"]), envkeys.fingerprint(["b"]))


class StageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = Path(self.tmp.name) / "runtime"

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_staged_folder_is_the_runtime_with_the_keys_file_written(self):
        self.dest.mkdir()
        (self.dest / "Gone.swift").write_text("// a runtime file since removed\n")
        envkeys.stage_runtime(build.RUNTIME_SRC, self.dest, ["contentMargin"])
        names = sorted(p.name for p in self.dest.glob("*.swift"))
        self.assertEqual(names, sorted(p.name for p in build.RUNTIME_SRC.glob("*.swift")))
        for p in build.RUNTIME_SRC.glob("*.swift"):
            if p.name != envkeys.FILE:
                self.assertEqual((self.dest / p.name).read_bytes(), p.read_bytes(), p.name)
        self.assertEqual((self.dest / envkeys.FILE).read_text(), envkeys.swift_source(["contentMargin"]))

    def test_an_unchanged_file_is_not_written_again(self):
        envkeys.stage_runtime(build.RUNTIME_SRC, self.dest, ["contentMargin"])
        f = self.dest / envkeys.FILE
        os.utime(f, (1, 1))
        envkeys.stage_runtime(build.RUNTIME_SRC, self.dest, ["contentMargin"])
        self.assertEqual(f.stat().st_mtime, 1)


class NoTapsTests(unittest.TestCase):
    """Slice 7 step 13: an app that crashed at launch with the taps built in is built once more without them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_staged_without_taps_the_view_tag_is_the_notaps_one(self):
        dest = self.root / "rt"
        envkeys.stage_runtime(build.RUNTIME_SRC, dest, [], taps=False)
        self.assertEqual((dest / envkeys.SRC_FILE).read_bytes(),
                         (build.RUNTIME_SRC / envkeys.NOTAPS / envkeys.SRC_FILE).read_bytes())
        self.assertEqual((dest / envkeys.FILE).read_text(), envkeys.swift_source([]))
        self.assertEqual(sorted(p.name for p in dest.glob("*.swift")),
                         sorted(p.name for p in build.RUNTIME_SRC.glob("*.swift")))
        envkeys.stage_runtime(build.RUNTIME_SRC, dest, [], taps=True)  # and back, when the file is removed
        self.assertEqual((dest / envkeys.SRC_FILE).read_bytes(), (build.RUNTIME_SRC / envkeys.SRC_FILE).read_bytes())

    def test_the_notaps_file_changes_the_runtime_key(self):
        self.assertTrue((build.RUNTIME_SRC / envkeys.NOTAPS / envkeys.SRC_FILE).is_file())
        before = build.runtime_key()
        f = build.RUNTIME_SRC / envkeys.NOTAPS / envkeys.SRC_FILE
        text = f.read_bytes()
        try:
            f.write_bytes(text + b"// x\n")
            self.assertNotEqual(build.runtime_key(), before)
        finally:
            f.write_bytes(text)

    def test_the_state_is_remembered_for_the_worktree(self):
        self.assertIsNone(envkeys.taps_off(self.root))
        rec = envkeys.set_taps_off(self.root, 11, "proof")
        self.assertEqual((rec["signal"], rec["failedStep"]), ("SIGSEGV", "proof"))
        self.assertEqual(envkeys.taps_off(self.root)["signal"], "SIGSEGV")

    def test_only_a_crash_counts(self):
        from types import SimpleNamespace
        from helper import datacheck
        proc = lambda rc, pid=1: SimpleNamespace(pid=pid, poll=lambda: rc)  # noqa: E731
        self.assertEqual(envkeys.crashed(proc(-11)), 11)
        self.assertEqual(envkeys.crashed(proc(-10)), 10)
        self.assertEqual(envkeys.crashed(proc(-5)), 5)
        for rc in (None, 0, 1, -15, -9):  # running, quit, failed, our TERM, a KILL
            self.assertIsNone(envkeys.crashed(proc(rc)), rc)
        self.assertIsNone(envkeys.crashed(None))
        datacheck.REAPED[424242] = -11  # reaped by process_alive: Popen then reads 0
        try:
            self.assertEqual(envkeys.crashed(proc(0, 424242)), 11)
        finally:
            del datacheck.REAPED[424242]

    def test_process_alive_keeps_the_signal_of_a_child_it_reaps(self):
        from helper import datacheck
        p = subprocess.Popen(["/bin/sh", "-c", "kill -SEGV $$"])
        import time
        for _ in range(250):  # a call can see the zombie before it can reap it; a later call reaps it
            datacheck.process_alive(p.pid)
            if p.pid in datacheck.REAPED:
                break
            time.sleep(0.02)
        self.assertEqual(datacheck.REAPED.get(p.pid), -11)
        self.assertEqual(envkeys.crashed(p), 11)
        del datacheck.REAPED[p.pid]

    def _setup_with(self, rows):
        """`setup.setup` over a fake `_setup` that returns `rows` in turn."""
        from helper import setup as setup_mod
        from types import SimpleNamespace
        calls = []
        paths = SimpleNamespace(worktree_dir=lambda wt: self.root)

        def fake(paths_, worktree, **kw):
            calls.append(envkeys.taps_off(self.root))
            return rows[len(calls) - 1]
        orig = setup_mod._setup
        setup_mod._setup = fake
        try:
            row, app = setup_mod.setup(paths, Path("/wt"), say=lambda s: None)
        finally:
            setup_mod._setup = orig
        return row, app, calls

    def test_a_crash_at_launch_with_taps_builds_once_more_without_them(self):
        from types import SimpleNamespace
        crashed = SimpleNamespace(pid=7, poll=lambda: -11)
        first = ({"ok": False, "error": "proof: no edit reached the screen", "steps": [{"step": "launch"}]},
                 {"pid": 7, "process": crashed})
        second = ({"ok": True, "error": None, "steps": [{"step": "build"}]}, {"pid": 8})
        row, app, calls = self._setup_with([first, second])
        self.assertEqual(calls, [None, envkeys.taps_off(self.root)])
        self.assertTrue(row["ok"])
        self.assertEqual(app["pid"], 8)
        self.assertEqual([s["step"] for s in row["steps"]], ["launch", "taps off", "build"])
        self.assertEqual((row["tapsOff"]["signal"], row["tapsOff"]["failedStep"]), ("SIGSEGV", "proof"))

    def test_no_second_try_without_a_crash_or_when_already_without_taps(self):
        from types import SimpleNamespace
        quit_ = ({"ok": False, "error": "connect: x", "steps": []}, {"pid": 7, "process": SimpleNamespace(pid=7, poll=lambda: 0)})
        self.assertEqual(len(self._setup_with([quit_])[2]), 1)
        self.assertIsNone(envkeys.taps_off(self.root))
        envkeys.set_taps_off(self.root, 11, "proof")
        crash = ({"ok": False, "error": "proof: x", "steps": []}, {"pid": 7, "process": SimpleNamespace(pid=7, poll=lambda: -11)})
        self.assertEqual(len(self._setup_with([crash])[2]), 1)

    def test_a_fingerprint_differing_only_in_envTaps_is_stale(self):
        from types import SimpleNamespace
        from helper import setup
        base = {"branch": "main", "head": "abc", "derivedData": "/dd", "xcode": "Xcode 16.0",
                "injectionNext": {"short": "2.0.2"}, "generator": "src-g", "runtime": "src-r",
                "envKeys": None, "envTaps": "off", "config": "c"}
        (self.root / "trust.json").write_text(json.dumps(base))
        ctx = SimpleNamespace(wt=self.root, paths=SimpleNamespace(run_dir=self.root))
        setup.injection.pid_file(ctx.paths).write_text(json.dumps({"pid": 1, "log": str(setup.injection_log(ctx))}))
        saved = (setup.fingerprint, setup.injection.ours)
        setup.injection.ours = lambda paths: 1
        try:
            setup.fingerprint = lambda ctx: base
            self.assertEqual(setup.stale_reasons(ctx), [])
            setup.fingerprint = lambda ctx: {**base, "envTaps": "on"}
            self.assertEqual(setup.stale_reasons(ctx), ["envTaps"])
        finally:
            setup.fingerprint, setup.injection.ours = saved


class PortTests(unittest.TestCase):
    """Step 13: the second pass after a crash starts InjectionNext only once its port can be bound again."""

    def test_port_free_is_a_bind_test(self):
        import socket
        from helper import injection
        held = socket.socket()
        held.bind(("127.0.0.1", 0))
        held.listen()
        saved = injection.PORT
        injection.PORT = held.getsockname()[1]
        try:
            self.assertFalse(injection.port_free())
            self.assertIsNone(injection.wait_port_free(0.6))
            held.close()
            self.assertTrue(injection.port_free())
            self.assertEqual(injection.wait_port_free(1), 0.0)
        finally:
            injection.PORT = saved
            held.close()


@unittest.skipUnless(shutil.which("xcrun") and os.environ.get("LIVE_EDIT_SKIP_SWIFT") != "1",
                     "needs Xcode's swiftc (LIVE_EDIT_SKIP_SWIFT=1 skips)")
class NoTapsRuntimeTests(unittest.TestCase):
    """The runtime staged without the taps, compiled and run offscreen: no layer around the tag, and `env` says why."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        rt = envkeys.stage_runtime(build.RUNTIME_SRC, Path(cls.tmp.name) / "rt", [], taps=False)
        exe = Path(cls.tmp.name) / "harness"
        harness = HARNESS.parent.parent / "env-taps-off" / "main.swift"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "EnvTapsOffHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, rt.glob("*.swift"))), str(harness),
                            "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        if run.returncode != 0:
            raise AssertionError("the harness failed:\n" + run.stderr[-3000:])
        cls.out = json.loads(run.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_no_layer_around_the_tag(self):
        # `__designTimeSelection`'s own identifier modifier, and nothing around it.
        self.assertTrue(self.out["type"].startswith("ModifiedContent<Text, _IdentifiedModifier<"), self.out["type"])
        self.assertNotIn("LiveEditEnvTap", self.out["type"])

    def test_env_says_the_taps_are_not_built_in(self):
        self.assertEqual((self.out["built"], self.out["tapsOn"]), (False, False))
        self.assertEqual(self.out["env"]["built"], False)
        self.assertFalse(self.out["env"]["ok"])


@unittest.skipUnless(shutil.which("xcrun") and os.environ.get("LIVE_EDIT_SKIP_SWIFT") != "1",
                     "needs Xcode's swiftc (LIVE_EDIT_SKIP_SWIFT=1 skips)")
class RuntimeAnswerTests(unittest.TestCase):
    """The runtime's own files, `LiveEditEnvKeys.swift` staged for this fixture's `contentMargin`, and a harness view tree
    like request #8's: a Text styled by a custom modifier whose tagged body sets the font, under a tag that writes
    `contentMargin` 12, next to a page that inherits the key's default, 20."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        rt = envkeys.stage_runtime(build.RUNTIME_SRC, Path(cls.tmp.name) / "rt", ["contentMargin"])
        exe = Path(cls.tmp.name) / "harness"
        r = subprocess.run(["xcrun", "swiftc", "-swift-version", "6", "-D", "DEBUG", "-module-name", "EnvTapsHarness",
                            "-target", "arm64-apple-macos14", *sorted(map(str, rt.glob("*.swift"))), str(HARNESS),
                            "-o", str(exe)], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise AssertionError("the harness did not compile:\n" + r.stderr[-3000:])
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
        if run.returncode != 0:
            raise AssertionError("the harness failed:\n" + run.stderr[-3000:])
        cls.out = json.loads(run.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_font_set_in_a_custom_modifiers_body_is_found_inside_the_selection(self):
        a = self.out["dockFont"]
        self.assertEqual((a["setAt"], a["where"]), ("Kit/LineHeight.swift:42:16", "inside"))
        if self.out["pointsAvailable"]:
            self.assertEqual((a["value"]["points"], a["value"]["weight"]), (17, "semibold"))
        self.assertEqual(self.out["dockLineSpacing"]["text"], "3.0")
        self.assertEqual(self.out["dockLineSpacing"]["setAt"], "Kit/LineHeight.swift:42:16")

    def test_a_custom_key_written_above_names_that_tag(self):
        a = self.out["dockGutter"]
        self.assertEqual((a["text"], a["setAt"], a["where"]), ("12.0", "App/PanelFrame.swift:38:9", "above"))
        self.assertEqual(a["by"], "contentMargin = 12.0")
        self.assertEqual([r["inherits"] for r in a["chain"]], ["12.0", "20.0", "20.0"])  # the shell tag inherits 20; its own chain writes 12

    def test_a_custom_key_set_nowhere_is_its_default(self):
        a = self.out["pageGutter"]
        self.assertEqual((a["text"], a["setAt"], a["value"]["number"]), ("20.0", "default", 20))

    def test_a_texts_own_font_is_the_selections(self):
        a = self.out["plainFont"]
        self.assertEqual((a["setAt"], a["where"], a["by"]), ("Kit/Plain.swift:5:9", "selection", "Text.font"))

    def test_the_foreground_swatch_gives_the_exact_colour(self):
        a = self.out["dockForeground"]
        self.assertEqual((a["value"]["hex"], a["value"]["rgba"][3], a["setAt"]), ("#339966", 255, "Kit/ComposerBar.swift:178:9"))
        self.assertEqual(self.out["all"]["keys"]["foreground"]["setAt"], "default")

    def test_a_face_that_isnt_installed_reports_what_was_asked_for(self):
        v = self.out["missingFont"]["value"]
        self.assertEqual(v["requested"], {"name": "No Such Face", "size": 24, "weight": "semibold"})
        if self.out["pointsAvailable"]:
            self.assertTrue(v["fallback"])
            self.assertIn("24 pt semibold No Such Face (drawn as", v["text"])
        self.assertEqual(self.out["dockFont"]["value"]["requested"], {"size": 17, "weight": "semibold"})
        self.assertNotIn("fallback", self.out["dockFont"]["value"])

    def test_a_write_on_the_root_tag(self):
        self.assertEqual(self.out["dockAlignment"]["setAt"], "App/Root.swift:1:1")
        self.assertEqual(self.out["pageControlSize"]["setAt"], "default")

    def test_below_macos_26_the_points_are_absent_and_said_so(self):
        v = self.out["oldMacFont"]["value"]
        self.assertIsNone(v["points"])
        self.assertIn("macOS 26", v["pointsNote"])
        self.assertNotIn("weight", v)
        self.assertEqual(v["requested"], {"size": 17, "weight": "semibold"})

    def test_every_key_at_once_and_the_refusals(self):
        self.assertEqual(sorted(self.out["all"]["keys"]),
                         sorted(["font", "lineSpacing", "multilineTextAlignment", "controlSize", "foreground",
                                 "contentMargin"]))
        self.assertFalse(self.out["unknown"]["ok"])
        self.assertIn("contentMargin", self.out["unknown"]["keys"])
        self.assertFalse(self.out["off"]["ok"])
        self.assertGreaterEqual(self.out["tapped"], 6)


if __name__ == "__main__":
    unittest.main()
