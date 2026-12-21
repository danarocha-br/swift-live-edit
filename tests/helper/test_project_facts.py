"""Plan 10 step 3: the project facts come from Xcode's own build settings (`xcodebuild -showBuildSettings -json`).

Most tests hand the reader canned output in the shape Xcode 27 prints, so nothing here depends on a project that builds.
One class runs the real `xcodebuild -showBuildSettings` on the sample app (it builds nothing, and takes about 2 s).
"""
from __future__ import annotations

import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from helper import buildsettings, config as C
from helper.config import Config, DataSection
from helper.reasons import Refusal

PBX = """// !$*UTF8*$!
{
	objects = {
		AAAAAAAAAAAAAAAAAAAAAAA1 /* PBXFileSystemSynchronizedRootGroup */ = {
			isa = PBXFileSystemSynchronizedRootGroup;
			path = App;
			sourceTree = "<group>";
		};
		AAAAAAAAAAAAAAAAAAAAAAA2 /* Local.xcconfig */ = {isa = PBXFileReference; path = Local.xcconfig; sourceTree = "<group>"; };
	};
}
"""


def target(name="App", *, bundle="org.example.App", sandbox="NO", entitlements=None, platforms="macosx",
           product="application", product_name=None, module=None):
    """One entry of `xcodebuild -showBuildSettings -json -alltargets`, with the keys the reader uses and a few it ignores."""
    settings = {
        "PRODUCT_TYPE": f"com.apple.product-type.{product}", "PRODUCT_BUNDLE_IDENTIFIER": bundle,
        "ENABLE_APP_SANDBOX": sandbox, "SUPPORTED_PLATFORMS": platforms, "TARGET_NAME": name,
        "PRODUCT_NAME": product_name or name, "PRODUCT_MODULE_NAME": module or (product_name or name).replace(" ", "_"),
        "PLATFORM_NAME": "macosx", "CONFIGURATION": "Debug", "SDKROOT": "/Xcode/MacOSX.sdk",
    }
    if entitlements is not None:
        settings["CODE_SIGN_ENTITLEMENTS"] = entitlements
    return {"action": "build", "target": name, "buildSettings": settings}


class Runner:
    """A stand-in for `subprocess.run` that prints what the test says and remembers the commands."""

    def __init__(self, targets=None, returncode=0, stdout=None, stderr=""):
        self.calls = []
        self.targets = targets
        self.returncode, self.stderr = returncode, stderr
        self.stdout = stdout

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        out = self.stdout if self.stdout is not None else json.dumps(self.targets)
        return SimpleNamespace(returncode=self.returncode, stdout=out, stderr=self.stderr)


class Project(unittest.TestCase):
    """A scratch clone with a project file, and a config that keeps no data."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / "App.xcodeproj").mkdir()
        (self.root / "App.xcodeproj/project.pbxproj").write_text(PBX)
        (self.root / "App").mkdir()

    def config(self, scheme=None, data=None):
        return Config(root=self.root, schema=1, entry_points=[], data=data or DataSection(none=True), scheme=scheme)

    def facts(self, targets, scheme=None, data=None, **kw):
        run = Runner(targets)
        kw.setdefault("run", run)
        return C.project_facts(self.config(scheme, data), **kw), run


class Reading(Project):
    def test_the_command_is_one_argv_for_every_target_of_the_project_on_the_mac(self):
        facts, run = self.facts([target()])
        argv, kw = run.calls[0]
        self.assertEqual(argv[0], "/usr/bin/xcodebuild")
        self.assertEqual(argv[argv.index("-project") + 1], str(self.root / "App.xcodeproj"))
        for item in ("-showBuildSettings", "-json", "-alltargets"):
            self.assertIn(item, argv)
        self.assertEqual(argv[argv.index("-configuration") + 1], "Debug")
        self.assertEqual(argv[argv.index("-sdk") + 1], "macosx")
        self.assertIsInstance(argv, list)
        self.assertIsNotNone(kw.get("timeout"))

    def test_the_real_values_replace_the_dollar_signs(self):
        facts, _ = self.facts([target("Tidepool Mac", bundle="com.example.tidepool", product_name="Tidepool")])
        self.assertEqual(facts.bundle_id, "com.example.tidepool")
        self.assertEqual(facts.app_module, "Tidepool")
        self.assertEqual(facts.product_name, "Tidepool")
        self.assertEqual(facts.target_name, "Tidepool Mac")
        self.assertEqual(facts.platforms, ["macosx"])

    def test_a_module_name_is_read_not_guessed_from_the_target(self):
        facts, _ = self.facts([target("My App", module="My_App")])
        self.assertEqual(facts.app_module, "My_App")

    def test_the_layout_still_comes_from_the_project_file(self):
        facts, _ = self.facts([target()])
        self.assertEqual(facts.app_folders, ["App"])
        self.assertEqual(facts.project, "App.xcodeproj")
        self.assertFalse(facts.classic)

    def test_a_container_path_is_built_from_the_resolved_bundle_id(self):
        data = DataSection(none=False, folder="Maccy", file="Storage.sqlite", base="container")
        self.facts([target(bundle="org.p0deje.Maccy")], data=data)
        self.assertEqual(data.bundle_id, "org.p0deje.Maccy")

    def test_a_bundle_id_that_is_still_not_a_plain_name_is_refused(self):
        data = DataSection(none=False, folder="X", file="x.sqlite", base="container")
        with self.assertRaises(Refusal) as cm:
            self.facts([target(bundle="$(PRODUCT_BUNDLE_IDENTIFIER_BASE).app")], data=data)
        self.assertEqual(cm.exception.id, "data-bad-bundle-id")


class Sandbox(Project):
    def ent(self, **keys):
        (self.root / "App.entitlements").write_bytes(plistlib.dumps(keys))

    def test_the_build_setting_alone_turns_it_on(self):
        """Xcode 27's Mac templates: no entitlements file at all."""
        facts, _ = self.facts([target(sandbox="YES")])
        self.assertTrue(facts.sandboxed)
        self.assertIsNone(facts.entitlements)

    def test_the_entitlements_file_alone_turns_it_on(self):
        """Maccy: the setting says NO, and the file says yes."""
        self.ent(**{"com.apple.security.app-sandbox": True})
        facts, _ = self.facts([target(sandbox="NO", entitlements="App.entitlements")])
        self.assertTrue(facts.sandboxed)
        self.assertEqual(facts.entitlements, "App.entitlements")

    def test_neither_means_not_sandboxed(self):
        self.ent(**{"com.apple.security.network.client": True})
        facts, _ = self.facts([target(sandbox="NO", entitlements="App.entitlements")])
        self.assertFalse(facts.sandboxed)

    def test_a_file_that_is_missing_or_unreadable_is_not_taken_as_sandboxed(self):
        facts, _ = self.facts([target(entitlements="Nowhere.entitlements")])
        self.assertFalse(facts.sandboxed)
        (self.root / "Bad.entitlements").write_text("not a plist")
        facts, _ = self.facts([target(entitlements="Bad.entitlements")])
        self.assertFalse(facts.sandboxed)

    def test_a_file_outside_the_clone_is_not_read(self):
        outside = self.root.parent / "outside.entitlements"
        outside.write_bytes(plistlib.dumps({"com.apple.security.app-sandbox": True}))
        self.addCleanup(outside.unlink)
        facts, _ = self.facts([target(entitlements="../outside.entitlements")])
        self.assertFalse(facts.sandboxed)

    def test_the_setting_and_a_file_that_says_no_still_count_as_sandboxed(self):
        """Wrong the other way costs a copy that can't reach its own files; wrong this way only costs a sandbox turned off."""
        self.ent(**{"com.apple.security.app-sandbox": False})
        facts, _ = self.facts([target(sandbox="YES", entitlements="App.entitlements")])
        self.assertTrue(facts.sandboxed)


class AppGroups(Project):
    """Plan 10 step 5, Q8: the entitlements' App Groups, read with the sandbox, and refused for an app on the private home
    folder. SwiftData keeps a store with no path of its own in the first group's folder, which the private home doesn't move."""

    ORDINARY = dict(none=False, file="default.store", base="container", redirect="home")

    def ent(self, **keys):
        (self.root / "App.entitlements").write_bytes(plistlib.dumps(keys))

    def check(self, facts, **data):
        cfg = Config(root=self.root, schema=1, entry_points=[], data=DataSection(**(data or self.ORDINARY)))
        C.check_app_groups(cfg, facts)

    def test_the_groups_are_read(self):
        self.ent(**{C.APP_GROUPS_KEY: ["group.org.example.App", "TEAM.group.other"]})
        facts, _ = self.facts([target(entitlements="App.entitlements")])
        self.assertEqual(facts.app_groups, ["group.org.example.App", "TEAM.group.other"])

    def test_no_file_and_a_file_without_groups_have_none(self):
        self.assertEqual(self.facts([target()])[0].app_groups, [])
        self.ent(**{"com.apple.security.app-sandbox": True})
        self.assertEqual(self.facts([target(entitlements="App.entitlements")])[0].app_groups, [])

    def test_a_file_that_cant_be_read_is_unknown(self):
        self.assertIsNone(self.facts([target(entitlements="Nowhere.entitlements")])[0].app_groups)
        (self.root / "Bad.entitlements").write_text("not a plist")
        self.assertIsNone(self.facts([target(entitlements="Bad.entitlements")])[0].app_groups)
        self.ent(**{C.APP_GROUPS_KEY: "group.not.a.list"})
        self.assertIsNone(self.facts([target(entitlements="App.entitlements")])[0].app_groups)

    def test_a_group_on_the_private_home_folder_is_refused(self):
        self.ent(**{C.APP_GROUPS_KEY: ["group.org.example.App"]})
        facts, _ = self.facts([target(entitlements="App.entitlements")])
        with self.assertRaises(Refusal) as cm:
            self.check(facts)
        self.assertEqual(cm.exception.id, "app-group-entitlement")
        self.assertEqual(cm.exception.sentence,
                         "`App.entitlements` gives the app the App Group `group.org.example.App`, and SwiftData keeps a store "
                         "with no path of its own in that group's folder, which a run on a private copy can't move. So I "
                         "can't run this app yet: ask Claude whether the app still needs the App Group.")

    def test_an_unreadable_file_on_the_private_home_folder_is_refused(self):
        facts, _ = self.facts([target(entitlements="Nowhere.entitlements")])
        with self.assertRaises(Refusal) as cm:
            self.check(facts)
        self.assertEqual(cm.exception.id, "entitlements-unreadable")
        self.assertEqual(cm.exception.sentence,
                         "The project names `Nowhere.entitlements` as the app's entitlements, but I couldn't read its App "
                         "Groups, so I can't tell whether the app keeps its data in one. Fix the file or its path in Xcode, "
                         "then run /swift-live-edit:run again.")

    def test_no_group_on_the_private_home_folder_passes(self):
        self.ent(**{"com.apple.security.app-sandbox": True})
        self.check(self.facts([target(entitlements="App.entitlements")])[0])
        self.check(self.facts([target()])[0])

    def test_an_app_that_gives_swiftdata_a_path_is_not_asked(self):
        """With `data.folder` the app builds its store's URL itself, so SwiftData's default (the group's folder) isn't it.
        An App Group the code uses for it is the scan's case 6."""
        self.ent(**{C.APP_GROUPS_KEY: ["group.org.example.App"]})
        facts, _ = self.facts([target(entitlements="App.entitlements")])
        self.check(facts, **{**self.ORDINARY, "folder": "App"})
        facts.app_groups = None
        self.check(facts, **{**self.ORDINARY, "folder": "App"})

    def test_apps_with_their_own_redirect_are_not_asked(self):
        """Today's configs (Tidepool, Maccy) keep off their data with their own entries; an App Group there is theirs."""
        self.ent(**{C.APP_GROUPS_KEY: ["group.org.example.App"]})
        facts, _ = self.facts([target(entitlements="App.entitlements")])
        self.check(facts, none=False, folder="App", file="App.sqlite")
        self.check(facts, none=True)
        facts.app_groups = None
        self.check(facts, none=False, folder="App", file="App.sqlite")


class WhichTarget(Project):
    def test_the_iphone_target_is_not_the_mac_app(self):
        facts, _ = self.facts([target("Phone", platforms="iphoneos iphonesimulator", bundle="org.example.phone"),
                               target("Desktop", bundle="org.example.desktop")])
        self.assertEqual(facts.target_name, "Desktop")
        self.assertEqual(facts.bundle_id, "org.example.desktop")

    def test_a_multiplatform_target_counts_as_a_mac_app(self):
        facts, _ = self.facts([target("Both", platforms="iphoneos iphonesimulator macosx xros")])
        self.assertEqual(facts.target_name, "Both")
        self.assertEqual(facts.platforms, ["iphoneos", "iphonesimulator", "macosx", "xros"])

    def test_tests_and_extensions_are_not_apps(self):
        facts, _ = self.facts([target("AppTests", product="bundle.unit-test"), target("Widget", product="app-extension"),
                               target("App")])
        self.assertEqual(facts.target_name, "App")

    def test_the_same_target_listed_twice_is_one(self):
        facts, _ = self.facts([target("App"), target("AppTests", product="bundle.unit-test"), target("App")])
        self.assertEqual(facts.target_name, "App")

    def test_no_mac_app_is_refused(self):
        with self.assertRaises(Refusal) as cm:
            self.facts([target("Phone", platforms="iphoneos iphonesimulator")])
        self.assertEqual(cm.exception.id, "project-no-app")
        self.assertEqual(cm.exception.sentence,
                         "`App.xcodeproj` has no app for the Mac: `Phone` builds for iOS. Swift Live Edit edits SwiftUI Mac apps: "
                         "add a Mac destination to the target in Xcode, or start Claude in a Mac app's folder.")

    def test_no_target_at_all_says_so(self):
        with self.assertRaises(Refusal) as cm:
            self.facts([])
        self.assertEqual(cm.exception.id, "project-no-app")
        self.assertEqual(cm.exception.sentence,
                         "`App.xcodeproj` has no application target, so there's no Mac app to run. Start Claude in the folder "
                         "of your Mac app's project.")

    def test_an_iphone_project_says_mac_with_the_mac_sdk_so_it_is_asked_without(self):
        """Seen with Xcode 27: `-sdk macosx` answers `macosx` for a target whose SDK is `iphoneos`."""
        with (self.root / "App.xcodeproj/project.pbxproj").open("a") as f:
            f.write("\nSDKROOT = iphoneos;\n")
        asked = []

        def run(argv, **kw):
            asked.append("-sdk" in argv)
            platforms = "macosx" if "-sdk" in argv else "iphoneos iphonesimulator"
            return Runner([target("Phone", platforms=platforms)])(argv, **kw)

        with self.assertRaises(Refusal) as cm:
            C.project_facts(self.config(), run=run)
        self.assertEqual((cm.exception.id, asked), ("project-no-app", [True, False]))
        self.assertIn("`Phone` builds for iOS", cm.exception.sentence)

        # When the second question fails, the first answer stands and isn't kept.
        def half(argv, **kw):
            return Runner([target("Phone")] if "-sdk" in argv else None, returncode=int("-sdk" not in argv))(argv, **kw)

        cache = buildsettings.Cache(self.root / "kept.json")
        self.assertEqual(C.project_facts(self.config(), cache=cache, run=half).target_name, "Phone")
        self.assertFalse((self.root / "kept.json").exists())

    def test_several_mac_apps_are_refused_and_named(self):
        with self.assertRaises(Refusal) as cm:
            self.facts([target("Beta"), target("Alpha"), target("AlphaTests", product="bundle.unit-test")])
        self.assertEqual(cm.exception.id, "project-several-apps")
        self.assertEqual(cm.exception.sentence,
                         "`App.xcodeproj` has more than one Mac app: Alpha, Beta. Name the one to run as `scheme` in "
                         "`live-edit.json`.")

    def test_a_scheme_named_like_one_of_them_picks_it(self):
        facts, _ = self.facts([target("Beta"), target("Alpha")], scheme="Beta")
        self.assertEqual(facts.target_name, "Beta")

    def test_a_shared_scheme_file_picks_the_target_it_builds(self):
        schemes = self.root / "App.xcodeproj/xcshareddata/xcschemes"
        schemes.mkdir(parents=True)
        (schemes / "Run Beta.xcscheme").write_text(
            '<Scheme><BuildAction><BuildActionEntries><BuildActionEntry buildForRunning = "YES">'
            '<BuildableReference BlueprintName = "Beta" BuildableName = "Beta.app"/></BuildActionEntry>'
            '</BuildActionEntries></BuildAction></Scheme>')
        facts, _ = self.facts([target("Alpha"), target("Beta")], scheme="Run Beta")
        self.assertEqual(facts.target_name, "Beta")

    def test_a_scheme_that_names_none_of_them_does_not_help(self):
        with self.assertRaises(Refusal) as cm:
            self.facts([target("Alpha"), target("Beta")], scheme="Gamma")
        self.assertEqual(cm.exception.id, "project-several-apps")


class Scope(Project):
    """The scan's scope needs no build settings, and is the same as `project_facts`' for every kind of project."""

    def test_a_synchronized_project(self):
        facts, run = self.facts([target()])
        self.assertEqual(C.scope_of(self.config()), C.default_scope(facts))
        self.assertEqual(C.scope_of(self.config()), ["App/**"])

    def test_a_classic_project_takes_the_folder_named_like_its_app(self):
        """Maccy: no synchronized folders, so the folder beside the project named like the app target is the app's."""
        (self.root / "App.xcodeproj/project.pbxproj").write_text("""{
	objects = {
		AAAAAAAAAAAAAAAAAAAAAAA1 /* Maccy */ = {
			isa = PBXNativeTarget;
			name = Maccy;
			productType = "com.apple.product-type.application";
		};
	};
}
""")
        (self.root / "Maccy").mkdir()
        facts, run = self.facts([target("Maccy")])
        self.assertTrue(facts.classic)
        self.assertEqual(C.scope_of(self.config()), C.default_scope(facts))
        self.assertEqual(C.scope_of(self.config()), ["Maccy/**"])
        self.assertEqual(run.calls[0][0][0], "/usr/bin/xcodebuild")  # project_facts asked; scope_of did not (no run given)


class Failing(Project):
    def refusal(self, run):
        with self.assertRaises(Refusal) as cm:
            C.project_facts(self.config(), run=run)
        return cm.exception

    def test_a_failed_run_is_a_refusal_with_what_xcode_said(self):
        r = self.refusal(Runner(returncode=65, stdout="", stderr="xcodebuild: error: The project is damaged.\n"))
        self.assertEqual(r.id, "project-settings-unreadable")
        self.assertEqual(r.sentence, "Xcode couldn't read the build settings of `App.xcodeproj`: xcodebuild: error: The "
                         "project is damaged. Open the project in Xcode and see what it says there.")

    def test_the_result_bundle_note_isnt_taken_for_the_error(self):
        # Flipbook at 94c8724 (plan 10 step 14): Xcode 27 can't resolve its packages, and the note comes first.
        stderr = ("2026-12-20 12:13:24.994 xcodebuild[20322:22032985] Writing error result bundle to "
                  "/var/folders/xx/T/ResultBundle_2026-20-12_12-13-0024.xcresult\n"
                  "xcodebuild: error: Could not resolve package dependencies:\n"
                  "  target 'FlipbookDesignSystemTests' has overlapping sources: /x/GlassPanel.swift\n\n")
        r = self.refusal(Runner(returncode=74, stdout="", stderr=stderr))
        self.assertEqual(r.sentence, "Xcode couldn't read the build settings of `App.xcodeproj`: xcodebuild: error: Could "
                         "not resolve package dependencies: target 'FlipbookDesignSystemTests' has overlapping sources: "
                         "/x/GlassPanel.swift. Open the project in Xcode and see what it says there.")
        self.assertNotIn("result bundle", r.sentence)

    def test_a_long_complaint_is_cut_with_an_ellipsis(self):
        r = self.refusal(Runner(returncode=1, stdout="", stderr="xcodebuild: error: " + "x" * 400 + "\n"))
        self.assertIn("x…", r.sentence)
        self.assertNotIn("x….", r.sentence)
        self.assertTrue(r.sentence.endswith("Open the project in Xcode and see what it says there."))

    def test_with_no_error_line_the_first_other_line_is_said(self):
        stderr = "2026-12-20 xcodebuild[1:2] Writing error result bundle to /tmp/R.xcresult\nSomething else went wrong\n"
        self.assertIn("Something else went wrong.", self.refusal(Runner(returncode=1, stdout="", stderr=stderr)).sentence)

    def test_output_that_isnt_json_is_the_same_refusal(self):
        self.assertEqual(self.refusal(Runner(stdout="warning: nothing\n")).id, "project-settings-unreadable")

    def test_a_missing_or_stuck_xcodebuild_is_the_same_refusal(self):
        def gone(argv, **kw):
            raise FileNotFoundError(argv[0])

        def stuck(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 1)

        self.assertEqual(self.refusal(gone).id, "project-settings-unreadable")
        self.assertEqual(self.refusal(stuck).id, "project-settings-unreadable")

    def test_bytes_that_arent_text_are_the_same_refusal(self):
        def garbled(argv, **kw):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

        self.assertEqual(self.refusal(garbled).id, "project-settings-unreadable")

    def test_the_error_line_is_quoted_not_a_warning_before_it(self):
        r = self.refusal(Runner(returncode=65, stdout="", stderr="warning: a thing\nxcodebuild: error: The project is damaged.\n"))
        self.assertIn("xcodebuild: error: The project is damaged.", r.sentence)
        self.assertNotIn("a thing", r.sentence)

    def test_a_failure_is_not_remembered(self):
        cache = buildsettings.Cache(self.root / "cache.json")
        with self.assertRaises(Refusal):
            C.project_facts(self.config(), cache=cache, run=Runner(returncode=1, stdout=""))
        self.assertFalse((self.root / "cache.json").exists())
        facts = C.project_facts(self.config(), cache=cache, run=Runner([target()]))
        self.assertEqual(facts.target_name, "App")


class Remembering(Project):
    def setUp(self):
        super().setUp()
        self.cache = buildsettings.Cache(self.root.parent / f"{self.root.name}-cache" / "project-facts.json")
        self.addCleanup(shutil.rmtree, self.cache.path.parent, True)

    def read(self, targets=None, **kw):
        run = Runner(targets if targets is not None else [target()])
        facts = C.project_facts(self.config(), cache=self.cache, run=run, **kw)
        return facts, len(run.calls)

    def test_the_second_read_asks_xcode_nothing(self):
        first, n1 = self.read()
        second, n2 = self.read()
        self.assertEqual((n1, n2), (1, 0))
        self.assertEqual(first, second)

    def test_a_new_cache_object_reads_the_file_a_helper_restart_would(self):
        self.read()
        self.cache = buildsettings.Cache(self.cache.path)
        _, n = self.read()
        self.assertEqual(n, 0)

    def test_a_changed_project_file_asks_again(self):
        self.read()
        pbx = self.root / "App.xcodeproj/project.pbxproj"
        st = pbx.stat()
        os.utime(pbx, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        _, n = self.read([target(sandbox="YES")])
        self.assertEqual(n, 1)
        facts, n = self.read()
        self.assertEqual(n, 0)
        self.assertTrue(facts.sandboxed)

    def test_a_changed_xcconfig_the_project_names_asks_again(self):
        (self.root / "config").mkdir()
        xc = self.root / "config/Local.xcconfig"
        xc.write_text("ENABLE_APP_SANDBOX = NO\n")
        self.read()
        xc.write_text("ENABLE_APP_SANDBOX = YES\n")
        os.utime(xc, ns=(1, xc.stat().st_mtime_ns + 5_000_000_000))
        _, n = self.read([target(sandbox="YES")])
        self.assertEqual(n, 1)

    def test_a_different_clone_never_reads_anothers_answer(self):
        self.read()
        other = self.cache.path.parent / "other.json"
        shutil.copy(self.cache.path, other)
        data = json.loads(other.read_text())
        data["key"]["project"] = "/somewhere/else/App.xcodeproj"
        other.write_text(json.dumps(data))
        run = Runner([target()])
        C.project_facts(self.config(), cache=buildsettings.Cache(other), run=run)
        self.assertEqual(len(run.calls), 1)

    def test_a_file_that_is_damaged_or_from_another_format_is_asked_again(self):
        self.read()
        self.cache.path.write_text("{not json")
        _, n = self.read()
        self.assertEqual(n, 1)
        data = json.loads(self.cache.path.read_text())
        data["key"]["format"] = 0
        self.cache.path.write_text(json.dumps(data))
        _, n = self.read()
        self.assertEqual(n, 1)

    def test_the_entitlements_file_is_read_every_time_not_remembered(self):
        (self.root / "App.entitlements").write_bytes(plistlib.dumps({"com.apple.security.app-sandbox": False}))
        t = [target(entitlements="App.entitlements")]
        facts, _ = self.read(t)
        self.assertFalse(facts.sandboxed)
        (self.root / "App.entitlements").write_bytes(plistlib.dumps({"com.apple.security.app-sandbox": True}))
        facts, n = self.read(t)
        self.assertEqual(n, 0)
        self.assertTrue(facts.sandboxed)

    def test_the_file_is_private_and_made_the_way_the_caller_says(self):
        made = []
        cache = buildsettings.Cache(self.cache.path, before_write=made.append)
        C.project_facts(self.config(), cache=cache, run=Runner([target()]))
        self.assertEqual(made, [self.cache.path])
        self.assertEqual(self.cache.path.stat().st_mode & 0o777, 0o600)

    def test_it_keeps_only_what_the_reader_uses(self):
        self.read()
        text = self.cache.path.read_text()
        self.assertNotIn("SDKROOT", text)
        self.assertNotIn("/Xcode/", text)

    def test_a_cache_that_cant_be_written_is_no_reason_to_refuse(self):
        self.cache = buildsettings.Cache(Path("/dev/null/nope/project-facts.json"))
        facts, n = self.read()
        self.assertEqual((facts.target_name, n), ("App", 1))


class ReviewFindings(Project):
    """Found by the PR's review (17 Dec): each one a way for a start to act on the wrong app or a stale answer."""

    def scheme(self, name, run, also=()):
        d = self.root / "App.xcodeproj/xcshareddata/xcschemes"
        d.mkdir(parents=True, exist_ok=True)
        refs = "".join(f'<BuildableReference BlueprintName = "{n}" BuildableName = "{n}.app"/>' for n in also)
        (d / f"{name}.xcscheme").write_text(
            f'<Scheme><BuildAction>{refs}</BuildAction><TestAction>{refs}</TestAction>'
            f'<LaunchAction><BuildableProductRunnable><BuildableReference BlueprintName = "{run}" '
            f'BuildableName = "{run}.app"/></BuildableProductRunnable></LaunchAction></Scheme>')

    def test_a_scheme_that_runs_one_app_but_names_another_for_tests_picks_the_one_it_runs(self):
        self.scheme("RunAlpha", "Alpha", also=("Alpha", "Beta"))
        facts, _ = self.facts([target("Alpha"), target("Beta")], scheme="RunAlpha")
        self.assertEqual(facts.target_name, "Alpha")

    def test_a_scheme_file_that_runs_none_of_them_still_falls_back_to_the_one_it_builds(self):
        self.scheme("Old", "Gone", also=("Beta",))
        facts, _ = self.facts([target("Alpha"), target("Beta")], scheme="Old")
        self.assertEqual(facts.target_name, "Beta")

    def test_the_app_is_named_for_the_target_the_module_is_the_swift_module(self):
        """Working copies of the data live under the app's name. A module that differs from the target must not move them."""
        facts, _ = self.facts([target("Desktop", product_name="Desk Top", module="AppCore")])
        self.assertEqual((facts.target_name, facts.app_name, facts.app_module, facts.product_name),
                         ("Desktop", "Desktop", "AppCore", "Desk Top"))
        facts, _ = self.facts([target("My App")])
        self.assertEqual(facts.app_name, "My_App")

    def test_the_app_name_is_what_it_was_before_the_settings_came_from_xcode(self):
        from helper import setup
        facts, _ = self.facts([target("Desktop", module="AppCore")])
        self.assertEqual(setup.Context(None, self.root, self.config(), facts).app_id, "Desktop")

    def test_the_scan_follows_the_selected_app_in_a_classic_project(self):
        (self.root / "App.xcodeproj/project.pbxproj").write_text("""{
	objects = {
		AAAAAAAAAAAAAAAAAAAAAAA1 /* Alpha */ = {
			isa = PBXNativeTarget;
			name = Alpha;
			productType = "com.apple.product-type.application";
		};
		AAAAAAAAAAAAAAAAAAAAAAA2 /* Beta */ = {
			isa = PBXNativeTarget;
			name = Beta;
			productType = "com.apple.product-type.application";
		};
	};
}
""")
        (self.root / "Alpha").mkdir()
        (self.root / "Beta").mkdir()
        self.assertEqual(C.scope_of(self.config(scheme="Beta")), ["Beta/**"])
        self.assertEqual(C.scope_of(self.config(scheme="Alpha")), ["Alpha/**"])
        self.scheme("RunBeta", "Beta", also=("Alpha", "Beta"))
        self.assertEqual(C.scope_of(self.config(scheme="RunBeta")), ["Beta/**"])
        facts, run = self.facts([target("Alpha"), target("Beta")], scheme="RunBeta")
        self.assertEqual(C.scope_of(self.config(scheme="RunBeta")), C.default_scope(facts))

    def test_a_configuration_in_an_excluded_or_deep_folder_is_in_the_key(self):
        """`build/` is skipped by the walk and a seventh folder is too deep for it; the project's own groups lead to both."""
        for where in ("build/cfg", "a/b/c/d/e/f"):
            with self.subTest(where=where):
                folder = self.root / where
                folder.mkdir(parents=True)
                xc = folder / "Local.xcconfig"
                xc.write_text("ENABLE_APP_SANDBOX = NO\n")
                path = "/".join(["."] * 0 + where.split("/"))
                groups = "".join(f'\t\tBBBBBBBBBBBBBBBBBBBBBBB{i} = {{\n\t\t\tisa = PBXGroup;\n\t\t\tchildren = (\n'
                                 f'\t\t\t\t{"BBBBBBBBBBBBBBBBBBBBBBB" + str(i + 1) if i < len(where.split("/")) - 1 else "CCCCCCCCCCCCCCCCCCCCCCC1"},\n'
                                 f'\t\t\t);\n\t\t\tpath = {part};\n\t\t\tsourceTree = "<group>";\n\t\t}};\n'
                                 for i, part in enumerate(where.split("/")))
                (self.root / "App.xcodeproj/project.pbxproj").write_text(
                    "{\n\tobjects = {\n" + groups +
                    '\t\tCCCCCCCCCCCCCCCCCCCCCCC1 /* Local.xcconfig */ = {isa = PBXFileReference; path = Local.xcconfig; '
                    'sourceTree = "<group>"; };\n\t};\n}\n')
                before = buildsettings.key_for(self.root / "App.xcodeproj", self.root)
                self.assertEqual(list(before["configs"]), [f"{where}/Local.xcconfig"])
                xc.write_text("ENABLE_APP_SANDBOX = YES\n")
                os.utime(xc, ns=(1, xc.stat().st_mtime_ns + 5_000_000_000))
                self.assertNotEqual(buildsettings.key_for(self.root / "App.xcodeproj", self.root), before)
                shutil.rmtree(self.root / where.split("/")[0])

    def test_a_reference_that_cant_be_followed_is_still_found_by_the_walk(self):
        (self.root / "config").mkdir()
        (self.root / "config/Local.xcconfig").write_text("X = 1\n")
        key = buildsettings.key_for(self.root / "App.xcodeproj", self.root)  # PBX: a bare reference, in no group
        self.assertEqual(list(key["configs"]), ["config/Local.xcconfig"])


class Offline(Project):
    """A restart that finds an app still running asks Xcode nothing."""

    def setUp(self):
        super().setUp()
        self.cache = buildsettings.Cache(self.root.parent / f"{self.root.name}-cache" / "project-facts.json")
        self.addCleanup(shutil.rmtree, self.cache.path.parent, True)

    def test_it_reuses_what_was_kept_even_when_the_project_has_changed_since(self):
        C.project_facts(self.config(), cache=self.cache, run=Runner([target(bundle="org.example.kept")]))
        pbx = self.root / "App.xcodeproj/project.pbxproj"
        st = pbx.stat()
        os.utime(pbx, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        run = Runner([target(bundle="org.example.other")])
        facts = C.project_facts(self.config(), cache=self.cache, run=run, offline=True)
        self.assertEqual((facts.bundle_id, len(run.calls)), ("org.example.kept", 0))

    def test_with_nothing_kept_it_is_a_refusal_not_a_question(self):
        run = Runner([target()])
        with self.assertRaises(Refusal) as cm:
            C.project_facts(self.config(), cache=self.cache, run=run, offline=True)
        self.assertEqual(cm.exception.id, "project-settings-unreadable")
        self.assertEqual(run.calls, [])


class BuiltProduct(unittest.TestCase):
    """`build.product` finds the app that was just built by its product name, not by the Swift module."""

    def app(self, products, name, exe=None):
        d = products / f"{name}.app/Contents"
        (d / "MacOS").mkdir(parents=True)
        with open(d / "Info.plist", "wb") as f:
            plistlib.dump({"CFBundleExecutable": exe or name}, f)

    def setUp(self):
        from helper import build
        self.build = build
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dd = Path(tmp.name)
        self.products = self.dd / "Build/Products/Debug"

    def test_the_product_name_wins_over_another_app_left_in_the_folder(self):
        self.app(self.products, "Alpha")
        self.app(self.products, "Beta")
        self.assertEqual(self.build.product(self.dd, "Beta").app.name, "Beta.app")

    def test_a_single_app_is_taken_whatever_its_name(self):
        self.app(self.products, "Odd Name")
        self.assertEqual(self.build.product(self.dd, "Beta").app.name, "Odd Name.app")

    def test_several_apps_none_of_them_the_one_wanted_is_a_failure_not_a_guess(self):
        self.app(self.products, "Alpha")
        self.app(self.products, "Gamma")
        with self.assertRaises(self.build.BuildFailed) as cm:
            self.build.product(self.dd, "Beta")
        self.assertIn("no Beta.app", str(cm.exception))

    def test_nothing_built_is_a_failure(self):
        self.products.mkdir(parents=True)
        with self.assertRaises(self.build.BuildFailed):
            self.build.product(self.dd, "Beta")


class SetupPaths(unittest.TestCase):
    def test_the_cache_location_is_one_of_the_shared_paths(self):
        from helper.paths import Paths
        paths = Paths(home=Path("/h"), plugin_data=Path("/p"))
        wt = Path("/clone")
        self.assertEqual(paths.facts_cache(wt), paths.worktree_dir(wt) / "project-facts.json")


class SetupContext(unittest.TestCase):
    """`setup.context` keeps the answer in the worktree's own state folder, recorded in the ledger first."""

    def test_the_cache_sits_in_the_worktree_folder_and_is_in_the_ledger(self):
        from helper import setup
        from helper.ledger import Ledger
        from helper.paths import Paths

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        worktree = root / "clone"
        (worktree / "App.xcodeproj").mkdir(parents=True)
        (worktree / "App.xcodeproj/project.pbxproj").write_text(PBX)
        (worktree / "App").mkdir()
        (worktree / "live-edit.json").write_text(json.dumps({"schema": 1, "data": "none", "entryPoints": [
            {"template": "reload-start", "file": "App/A.swift", "anchor": "x"}]}))
        paths = Paths(home=root / "home", plugin_data=root / "pdata")
        run = Runner([target()])
        ctx = setup.context(paths, worktree, run=run)
        self.assertEqual(ctx.facts.target_name, "App")
        cache = paths.worktree_dir(worktree) / "project-facts.json"
        self.assertTrue(cache.is_file())
        self.assertTrue(Ledger(paths).live(cache))
        setup.context(paths, worktree, run=run)
        self.assertEqual(len(run.calls), 1)


@unittest.skipUnless(shutil.which("xcodebuild") and Path("/usr/bin/xcodebuild").exists(), "needs Xcode")
class RealXcode(unittest.TestCase):
    """The sample app, through the real `xcodebuild -showBuildSettings`: it builds nothing and opens nothing."""

    def facts(self, variant=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = sample_app.make(variant, Path(tmp.name) / "app")
        cfg = Config(root=root, schema=1, entry_points=[], data=DataSection(none=True))
        return C.project_facts(cfg)

    def test_the_sample_app_reads_as_sandboxed(self):
        facts = self.facts()
        self.assertTrue(facts.sandboxed)
        self.assertEqual(facts.bundle_id, "dev.live-edit.ordinary")
        self.assertEqual(facts.app_module, "Ordinary")
        self.assertEqual(facts.platforms, ["macosx"])

    def test_the_sandbox_off_variant_does_not(self):
        facts = self.facts("sandbox-off")
        self.assertFalse(facts.sandboxed)

    def test_the_app_group_variant_is_refused_on_the_private_home_folder(self):
        facts = self.facts("app-group")
        self.assertEqual(facts.app_groups, [sample_app.APP_GROUP])
        cfg = Config(root=Path("/nowhere"), schema=1, entry_points=[],
                     data=DataSection(none=False, file="default.store", base="container", redirect="home"))
        with self.assertRaises(Refusal) as cm:
            C.check_app_groups(cfg, facts)
        self.assertEqual(cm.exception.id, "app-group-entitlement")


if __name__ == "__main__":
    unittest.main()
