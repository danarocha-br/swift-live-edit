"""Plan 10 step 9: `swift-live-edit onboard`, the proposal.

Each variant of step 2's sample app, read by Xcode and by the real generator, against a scratch home: what is proposed, or
why the app can't run, and that the folder is as it was. The generator is the one `swift build -c release` made.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support
from tests.helper import sample_app
from helper import config, datamode, edits, onboard, setup
from helper.paths import Paths
from helper.reasons import Refusal

GEN = support.PLUGIN_ROOT / "generator/.build/release/live-edit-gen"
CLI = support.PLUGIN_ROOT / "bin/swift-live-edit"
CONTAINER = "~/Library/Containers/dev.live-edit.ordinary/Data/Library/Application Support"
ORDINARY = {"schema": 1, "data": {"redirect": "home", "base": "container", "file": "default.store"}}


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["/usr/bin/git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          capture_output=True, text=True, check=True).stdout


def files(folder: Path) -> dict:
    """Every file outside `.git`, ignored ones too, with its bytes."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and ".git" not in p.relative_to(folder).parts}


NEEDS = (GEN.is_file() and Path("/usr/bin/xcodebuild").exists(), "needs Xcode and a built generator")


class Scratched(unittest.TestCase):
    """A scratch home and a scratch app, and `onboard` checked to write nothing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(os.path.realpath(tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.paths = Paths(home=self.home, plugin_data=self.home / "plugin-data")
        patch = mock.patch.object(onboard.build, "ensure_generator", lambda paths, ledger=None: GEN)
        patch.start()
        self.addCleanup(patch.stop)

    def app(self, variant: str | None = None, edit=None) -> Path:
        folder = sample_app.make(variant, self.base / "app")
        if edit:
            edit(folder)
        git(folder, "init", "-q")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "the app")
        self.before = files(folder)
        return folder

    def propose(self, folder: Path, candidate=None) -> dict:
        """One `onboard`, and the folder as it was after it: nothing written, not even `live-edit.json` (rule 59)."""
        if isinstance(candidate, dict):
            candidate = json.dumps(candidate)
        with mock.patch.object(onboard.build, "build", side_effect=AssertionError("onboard built the app")):
            out = onboard.propose(folder, candidate, paths=self.paths)
        self.assertEqual(git(folder, "status", "--porcelain"), "")
        self.assertEqual(files(folder), self.before)
        return out

    def proposed(self, folder: Path, candidate=None) -> dict:
        out = self.propose(folder, candidate)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["questions"], [])
        self.assertIsNotNone(out["config"])
        return out

    def refused(self, folder: Path, candidate=None) -> str:
        out = self.propose(folder, candidate)
        self.assertFalse(out["ok"], out)
        self.assertNotIn("config", out)
        self.assertTrue(out["sentence"])
        return out["id"]


@unittest.skipUnless(*NEEDS)
class Onboard(Scratched):
    def test_the_app_as_it_is(self):
        folder = self.app()
        out = self.proposed(folder)
        self.assertEqual(out["config"], ORDINARY)
        self.assertEqual(json.loads(out["text"]), ORDINARY)
        summary = out["summary"]
        self.assertEqual(summary["app"], {"name": "Ordinary", "target": "Ordinary",
                                          "bundleId": "dev.live-edit.ordinary", "sandboxed": True})
        self.assertEqual({k: summary["window"][k] for k in ("root", "file")},
                         {"root": "ContentView", "file": "Ordinary/OrdinaryApp.swift"})
        self.assertEqual(summary["database"], {"path": f"{CONTAINER}/default.store", "exists": False})
        self.assertEqual(summary["startsEmpty"], [
            f"There's no database at `{CONTAINER}/default.store` yet, so the app starts empty.",
            onboard.COPIED, onboard.SETTINGS])
        self.assertEqual(summary["shared"], ["Keychain"])
        self.assertEqual((summary["icloud"], summary["icloudNote"]), ([], None))
        self.assertEqual((summary["realFiles"], summary["realFilesNote"]), ([], None))
        # The same answer for the file as it would be written.
        self.assertEqual(self.propose(folder, out["text"]), out)

    def test_a_database_that_is_there_is_never_opened(self):
        """Rule 60: only asked whether it's there. An unreadable file answers the same as any."""
        real = self.home / CONTAINER[2:] / "default.store"
        real.parent.mkdir(parents=True)
        real.write_bytes(b"not a database")
        real.chmod(0)
        self.addCleanup(real.chmod, 0o600)
        summary = self.proposed(self.app())["summary"]
        self.assertEqual(summary["database"]["exists"], True)
        self.assertEqual(summary["startsEmpty"], [onboard.COPIED, onboard.SETTINGS])

    def test_sandbox_off(self):
        out = self.proposed(self.app("sandbox-off"))
        self.assertEqual(out["config"], {"schema": 1, "data": {"redirect": "home", "file": "default.store"}})
        self.assertEqual(out["summary"]["database"]["path"], "~/Library/Application Support/default.store")
        self.assertEqual(out["summary"]["shared"], ["UserDefaults", "Keychain", "any permission you granted it"])
        self.assertNotIn(onboard.SETTINGS, out["summary"]["startsEmpty"])

    def test_core_data(self):
        out = self.proposed(self.app("core-data"))
        self.assertEqual(out["config"]["data"], {"redirect": "home", "base": "container", "folder": "Ordinary",
                                                 "file": "Ordinary.sqlite"})
        self.assertEqual(out["summary"]["icloud"], [])

    def test_icloud_is_named_by_its_file(self):
        def cloud(folder):
            path = folder / "Ordinary/Persistence.swift"
            path.write_text(path.read_text().replace("NSPersistentContainer", "NSPersistentCloudKitContainer"))

        out = self.proposed(self.app("core-data", edit=cloud))
        self.assertEqual(out["config"]["data"]["file"], "Ordinary.sqlite")
        self.assertEqual(out["summary"]["icloud"], ["icloud (Ordinary/Persistence.swift)"])
        self.assertEqual(out["summary"]["icloudNote"],
                         "The app syncs its data with iCloud, so a copy can't protect it: the first start waits until you "
                         "press `Start anyway` on the inspector page (`/swift-live-edit:inspector` opens it).")

    def test_two_windows_asks_which(self):
        folder = self.app("two-windows")
        out = self.propose(folder)
        self.assertEqual((out["ok"], out["config"]), (True, None))
        [question] = out["questions"]
        self.assertEqual(question["id"], "window")
        self.assertEqual([c["label"] for c in question["choices"]], ["ContentView", "PinnedNotesView"])
        self.assertEqual(out["partial"], ORDINARY)
        self.assertEqual(out["summary"]["database"]["path"], f"{CONTAINER}/default.store")
        answered = self.proposed(folder, {**out["partial"], **question["choices"][1]["set"]})
        self.assertEqual(answered["summary"]["window"]["root"], "PinnedNotesView")
        # Without an answer it's asked again, never shown as a proposal.
        again = self.propose(folder, out["partial"])
        self.assertEqual((again["config"], [q["id"] for q in again["questions"]]), (None, ["window"]))

    def test_app_group(self):
        self.assertEqual(self.refused(self.app("app-group")), "app-group")

    def test_document_group(self):
        self.assertEqual(self.refused(self.app("document-group")), "document-group")

    def test_custom_panel(self):
        folder = self.app("custom-panel")
        handed = self.propose(folder)  # not a refusal: handed to Claude with what was found (Q10)
        self.assertEqual((handed["ok"], handed["config"], handed["partial"]), (True, None, ORDINARY))
        [question] = handed["questions"]
        self.assertEqual((question["id"], question["choices"]), ("entry-points", []))
        self.assertEqual(question["look"], [{"file": "Ordinary/AppDelegate.swift", "line": 7, "what": ": NSPanel"},
                                            {"file": "Ordinary/AppDelegate.swift", "line": 10, "what": "NSPanel(…)"}])
        self.assertEqual(question["sentence"], (
            "`Ordinary` has no `WindowGroup` or `Window` Swift Live Edit can hook by itself: the code has a window or panel of its own "
            "(`Ordinary/AppDelegate.swift` line 7, `Ordinary/AppDelegate.swift` line 10), and its app delegate is `AppDelegate`. Read that code and add "
            "`entryPoints` for the window you want to edit (`reload-start` and `attach-window`)."))
        self.assertEqual(handed["summary"]["database"]["path"], f"{CONTAINER}/default.store")
        # Passed back with nothing added, it asks again.
        self.assertEqual(self.propose(folder, handed["partial"]), handed)
        delegate = "Ordinary/AppDelegate.swift"
        candidate = {**ORDINARY, "entryPoints": [
            {"template": "reload-start", "file": delegate,
             "anchor": "let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 380),"},
            {"template": "attach-window", "file": delegate,
             "anchor": "panel.contentView = NSHostingView(rootView: ContentView().modelContainer("
                       "OrdinaryApp.sharedModelContainer))", "args": {"window": "panel"}},
        ]}
        out = self.proposed(folder, candidate)
        self.assertEqual(out["config"], candidate)
        self.assertEqual(out["summary"]["window"], {"entryPoints": [delegate]})
        # An anchor that isn't there is refused here, as the start would.
        candidate["entryPoints"][1]["anchor"] = "panel.contentView = nil"
        self.assertEqual(self.refused(folder, candidate), "anchor-changed")

    def test_what_a_start_refuses_a_candidate_is_refused_for(self):
        folder = self.app()
        self.assertEqual(self.refused(folder, "{"), "config-bad")
        self.assertEqual(self.refused(folder, {"schema": 1, "data": "none"}), "data-none-contradicted")
        self.assertEqual(self.refused(folder, {**ORDINARY, "window": "Nope"}), "window-not-found")
        self.assertEqual(self.refused(folder, {**ORDINARY, "scheme": "a/b"}), "config-bad")

    def test_a_database_in_a_place_it_cant_work_out_is_asked_about(self):
        def elsewhere(folder):
            path = folder / sample_app.APP
            old = "ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)"
            path.write_text(path.read_text().replace(old, "ModelConfiguration(schema: schema, url: AppPaths.database)"))

        folder = self.app(edit=elsewhere)
        out = self.propose(folder)
        self.assertEqual((out["ok"], out["config"]), (True, None))
        [question] = out["questions"]
        self.assertEqual(question["id"], "database")
        self.assertEqual(question["look"][0]["file"], sample_app.APP)
        self.assertNotIn("data", out["partial"])
        self.assertIsNone(out["summary"]["database"])

    def test_no_database_is_none_only_when_nothing_could_keep_one(self):
        """A run with "none" has no private home, so anything that could keep data is a question."""
        def no_database(folder):
            for path in (folder / "Ordinary").glob("*.swift"):
                path.unlink()
            (folder / sample_app.APP).write_text(
                "import SwiftUI\n\n@main\nstruct OrdinaryApp: App {\n    var body: some Scene {\n        WindowGroup {\n"
                "            ContentView()\n        }\n    }\n}\n")
            (folder / "Ordinary/ContentView.swift").write_text(
                # The packages stay linked, so the app still imports `Design`: else the runtime has no module to go in.
                "import Design\nimport SwiftUI\n\nstruct ContentView: View {\n    var body: some View { Text(\"a\") }\n}\n")

        def writing(code):
            def edit(folder):
                no_database(folder)
                (folder / "Ordinary/Keep.swift").write_text(code)
            return edit

        out = self.proposed(self.app(edit=no_database))
        self.assertEqual(out["config"], {"schema": 1, "data": "none"})
        self.assertIsNone(out["summary"]["database"])
        self.assertIn("The file below says this app keeps no data files, so a run makes no copy and doesn't keep the app "
                      "away from your files.", out["summary"]["lines"])
        for code, named in (
            ('import RealmSwift\n', "RealmSwift"),
            ('import Sparkle\n', "Sparkle"),
            ('import Foundation\nlet p = ("~/.notes.json" as NSString).expandingTildeInPath\n', "reads or writes files"),
        ):
            with self.subTest(named):
                shutil.rmtree(self.base / "app")
                out = self.propose(self.app(edit=writing(code)))
                self.assertEqual((out["ok"], out["config"]), (True, None), out)
                [question] = out["questions"]
                self.assertIn(named, question["sentence"])
        for code, said in (
            ('import Foundation\nlet p = ("~/.notes.json" as NSString).expandingTildeInPath\n',
             "`Ordinary/Keep.swift` line 2 reads or writes files"),
            ("import Mystery\n", "`Ordinary/Keep.swift` imports Mystery, which I don't know"),
        ):
            with self.subTest(said):
                shutil.rmtree(self.base / "app")
                [question] = self.propose(self.app(edit=writing(code)))["questions"]
                self.assertEqual(question["sentence"],
                                 f"I found no database, but {said}. Does the app keep its data in a file, and where?")

    def test_a_cache_never_stands_in_for_a_database_that_wasnt_seen_opening(self):
        def cache_only(folder):
            path = folder / sample_app.APP
            text = path.read_text().replace("try ModelContainer(for: schema, configurations: [modelConfiguration])",
                                            "try keep(modelConfiguration)")
            path.write_text(text.replace("ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)", "makeOne()"))
            (folder / "Ordinary/Thumbs.swift").write_text(
                "import GRDB\nimport Foundation\nlet thumbs = try? DatabaseQueue(path: URL.applicationSupportDirectory"
                '.appending(path: "thumbs.sqlite").path)\n')

        # `all` isn't reached: GRDB needn't be a package of the project for the code to be read.
        out = self.propose(self.app(edit=cache_only))
        self.assertEqual((out["ok"], out["config"]), (True, None), out)
        [question] = out["questions"]
        self.assertIn("SwiftData", question["sentence"])
        self.assertEqual([c["label"] for c in question["choices"]], ["thumbs.sqlite"])

    def test_the_project_and_app_questions_can_be_answered(self):
        def second_project(folder):
            shutil.copytree(folder / "Ordinary.xcodeproj", folder / "Other.xcodeproj")

        folder = self.app(edit=second_project)
        out = self.propose(folder)
        [question] = out["questions"]
        self.assertEqual((question["id"], out["partial"]), ("project", {"schema": 1}))
        chosen = next(c for c in question["choices"] if c["label"] == "Ordinary.xcodeproj")
        answered = self.proposed(folder, {**out["partial"], **chosen["set"]})
        self.assertEqual(answered["config"], {**ORDINARY, "project": "Ordinary.xcodeproj"})

    def test_bookmarks_and_file_panels_are_named(self):
        def picker(folder):
            (folder / "Ordinary/Pick.swift").write_text(
                "import AppKit\n\nfunc pick() -> Data? {\n    let panel = NSOpenPanel()\n    panel.runModal()\n"
                "    return try? panel.url?.bookmarkData()\n}\n")

        summary = self.proposed(self.app(edit=picker))["summary"]
        self.assertEqual([(u["file"], u["line"], u["what"]) for u in summary["realFiles"]],
                         [("Ordinary/Pick.swift", 4, "NSOpenPanel"), ("Ordinary/Pick.swift", 6, "bookmarkData")])
        self.assertEqual(summary["realFilesNote"], "Files the app remembers, or that you open in it, are your real ones.")


def link_product(folder: Path, name: str) -> None:
    """The app target links the local package's product `name`, as Xcode writes it."""
    path = folder / sample_app.PROJECT
    record = "B2B2B2B2B2B2B2B2B2B2B2B2"
    text = path.read_text()
    text = text.replace("packageProductDependencies = (\n", f"packageProductDependencies = (\n\t\t\t\t{record} /* {name} */,\n")
    text = text.replace("/* Begin XCBuildConfiguration section */", f"""/* Begin XCSwiftPackageProductDependency section */
		{record} /* {name} */ = {{
			isa = XCSwiftPackageProductDependency;
			productName = {name};
		}};
/* End XCSwiftPackageProductDependency section */

/* Begin XCBuildConfiguration section */""")
    path.write_text(text)


STORE = "ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)"


def store_at(url: str, extra: str = ""):
    """The sample's database, kept at `url` instead of SwiftData's default place."""
    def edit(folder):
        path = folder / sample_app.APP
        path.write_text(path.read_text().replace(STORE, f"ModelConfiguration(schema: schema, url: {url})") + extra)

    return edit


def line_of(folder: Path, rel: str, text: str) -> int:
    return next(n for n, line in enumerate((folder / rel).read_text().splitlines(), 1) if text in line)


class ReloadGuard(Scratched):
    def test_a_database_no_redirect_moves_holds_a_reload_in_its_own_words(self):
        """A reload reaches no other layer: the sentence is the refusal's, not "couldn't read the changed files". Outside
        the home folder (plan 10 step 10) or inside it with no `dataRedirect` entry moving it."""
        for kind, said in (
                ("database-outside-home",
                 "The code keeps a database outside your home folder (`A.swift` line 1, in the temporary folder). …"),
                ("database-not-redirected",
                 "The code opens a database in your home folder that no `dataRedirect` entry moves (`A.swift` line 1, "
                 "in `Documents/a.sqlite`). …")):
            with self.subTest(kind):
                report = json.dumps({"ok": False, "id": kind, "error": said, "matches": []})
                guard = SimpleNamespace(gen=lambda: GEN, guard_log=[], last_guard_ms=0)
                ctx = SimpleNamespace(config=SimpleNamespace(entry_points=[]), worktree=Path("/wt"), copy=Path("/copy"),
                                      gen_state=Path("/gen"))
                with mock.patch.object(edits.subprocess, "run",
                                       lambda *a, **k: SimpleNamespace(returncode=0, stdout=report, stderr="")):
                    held = edits.Edits.data_guard(guard, ctx, ["A.swift"])
                self.assertEqual((held["id"], held["reason"]), (kind, said))


def two_schemes(folder: Path, names=("OrdinaryDev", "OrdinaryNightly")) -> None:
    """Two shared schemes, neither named for the project, both running the app."""
    project = (folder / sample_app.PROJECT).read_text()
    target = re.search(r"(\w+) /\* Ordinary \*/ = \{\n\t\t\tisa = PBXNativeTarget;", project).group(1)
    for name in names:
        scheme = folder / "Ordinary.xcodeproj/xcshareddata/xcschemes" / f"{name}.xcscheme"
        scheme.parent.mkdir(parents=True, exist_ok=True)
        scheme.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<Scheme version="1.7">\n'
            '   <LaunchAction buildConfiguration="Debug">\n      <BuildableProductRunnable>\n'
            f'         <BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{target}" '
            'BuildableName="Ordinary.app" BlueprintName="Ordinary" ReferencedContainer="container:Ordinary.xcodeproj">\n'
            '         </BuildableReference>\n      </BuildableProductRunnable>\n   </LaunchAction>\n</Scheme>\n')


PANEL_ENTRIES = [
    {"template": "reload-start", "file": "Ordinary/AppDelegate.swift",
     "anchor": "let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 560, height: 380),"},
    {"template": "attach-window", "file": "Ordinary/AppDelegate.swift", "anchor": "panel.makeKeyAndOrderFront(nil)",
     "args": {"window": "panel"}},
]


@unittest.skipUnless(*NEEDS)
class Conversation(Scratched):
    """Plan 10 step 11: what `/swift-live-edit:run` asks of `onboard`, one question at a time and again for a repair."""

    def answered(self, out: dict, **set_) -> dict:
        """The next `onboard`, with the first question's answer put into `partial`, as the skill does it."""
        return self.propose(self.folder, {**out["partial"], **set_})

    def asked(self, out: dict) -> str:
        self.assertEqual((out["ok"], out["config"]), (True, None), out)
        return out["questions"][0]["id"]

    def test_the_summary_in_plain_lines(self):
        out = self.proposed(self.app())
        self.assertEqual(out["summary"]["lines"], [
            "The window you edit: `ContentView` (`Ordinary/OrdinaryApp.swift`).",
            f"There's no database at `{CONTAINER}/default.store` yet, so the app starts empty.",
            onboard.COPIED,
            onboard.SETTINGS,
            "Shared with your real app: Keychain.",
            onboard.UNCOMMITTED,
        ])

    def test_a_database_that_is_there_is_named_as_copied(self):
        real = self.home / CONTAINER[2:] / "default.store"
        real.parent.mkdir(parents=True)
        real.write_bytes(b"")
        lines = self.proposed(self.app())["summary"]["lines"]
        self.assertEqual(lines[1], f"The app runs on a copy of `{CONTAINER}/default.store`.")

    def test_real_files_and_no_database_are_said(self):
        def picker(folder):
            (folder / "Ordinary/Pick.swift").write_text(
                "import AppKit\n\nfunc pick() {\n    NSOpenPanel().runModal()\n}\n")

        lines = self.proposed(self.app(edit=picker))["summary"]["lines"]
        self.assertIn("Files the app remembers, or that you open in it, are your real ones. See `Ordinary/Pick.swift` line 4 "
                      "(`NSOpenPanel`).", lines)

    def test_a_handed_off_window_is_named_by_its_file(self):
        folder = self.app("custom-panel")
        out = self.proposed(folder, {**ORDINARY, "entryPoints": PANEL_ENTRIES})
        self.assertEqual(out["summary"]["lines"][0],
                         "The window you edit is the one `entryPoints` names, in `Ordinary/AppDelegate.swift`.")

    def test_a_question_left_after_the_database_is_settled_is_asked_not_refused(self):
        def both(folder):
            sample_app.VARIANTS["two-windows"](folder)
            two_schemes(folder)

        self.folder = self.app(edit=both)
        out = self.propose(self.folder)
        self.assertEqual([q["id"] for q in out["questions"]], ["scheme", "window"])
        out = self.answered(out, **out["questions"][0]["choices"][0]["set"])
        self.assertEqual(self.asked(out), "window")
        self.assertEqual(out["partial"]["scheme"], "OrdinaryDev")
        out = self.answered(out, **out["questions"][0]["choices"][0]["set"])
        self.assertEqual((out["ok"], out["questions"]), (True, []), out)
        self.assertEqual(out["config"], {**ORDINARY, "scheme": "OrdinaryDev", "window": "ContentView"})

    def test_a_scheme_with_a_space_or_a_hyphen_is_offered_and_taken(self):
        """What `onboard` offers, a start reads."""
        self.folder = self.app(edit=lambda folder: two_schemes(folder, ("My App", "my-app")))
        out = self.propose(self.folder)
        offered = [c["set"]["scheme"] for c in out["questions"][0]["choices"]]
        self.assertEqual(offered, ["My App", "my-app"])
        for name in offered:
            with self.subTest(name):
                done = self.answered(out, scheme=name)
                self.assertEqual((done["ok"], done["questions"]), (True, []), done)
                self.assertEqual(done["config"]["scheme"], name)
                self.assertEqual(config.parse(self.folder, done["text"].encode()).scheme, name)

    def test_the_entry_points_question_is_asked_after_the_database_one(self):
        def unread(folder):
            sample_app.VARIANTS["custom-panel"](folder)
            (folder / "Ordinary/Cache.swift").write_text("import RealmSwift\n")

        self.folder = self.app(edit=unread)
        out = self.propose(self.folder)
        self.assertEqual([q["id"] for q in out["questions"]], ["database", "entry-points"])
        out = self.answered(out, data=ORDINARY["data"])
        self.assertEqual(self.asked(out), "entry-points")
        out = self.answered(out, entryPoints=PANEL_ENTRIES)
        self.assertEqual((out["ok"], out["questions"]), (True, []), out)

    def test_a_renamed_scheme_does_not_pass_as_a_candidate(self):
        """A repair is checked this way, so it can't save a scheme that's gone."""
        folder = self.app()
        self.assertEqual(self.refused(folder, {**ORDINARY, "scheme": "Old"}), "scheme-missing")
        self.assertNotIn("scheme", self.propose(folder, {"schema": 1, "scheme": "Old"})["config"])  # none is shared
        self.assertEqual(self.propose(folder, {**ORDINARY, "scheme": "Ordinary"})["questions"], [])

    def test_a_gone_scheme_is_not_replaced_by_the_one_shared_scheme_of_another_target(self):
        def share_another(folder: Path) -> None:
            schemes = next(folder.glob("*.xcodeproj")) / "xcshareddata" / "xcschemes"
            schemes.mkdir(parents=True)
            (schemes / "Other.xcscheme").write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n<Scheme version="1.7"></Scheme>\n')

        folder = self.app(edit=share_another)
        proposed = self.propose(folder, {"schema": 1, "scheme": "Old"})
        self.assertEqual((proposed["questions"], proposed["config"]["scheme"]), ([], "Ordinary"))

    def test_a_renamed_window_is_repaired_by_asking_again_without_it(self):
        """The repair: the file minus the entry that no longer matches, checked like any candidate."""
        folder = self.app("two-windows")
        old = {**ORDINARY, "window": "OldName"}
        self.assertEqual(self.refused(folder, old), "window-not-found")
        out = self.propose(folder, {k: v for k, v in old.items() if k != "window"})
        self.assertEqual(self.asked(out), "window")
        self.assertEqual([c["label"] for c in out["questions"][0]["choices"]], ["ContentView", "PinnedNotesView"])
        self.assertEqual(out["partial"], ORDINARY)


@unittest.skipUnless(*NEEDS)
class Refusals(Scratched):
    """Plan 10 step 10: each app that can't run is refused with its own sentence, which says what was found and what to do,
    before anything is built or written."""

    def sentence(self, folder: Path, reason: str, candidate=None) -> str:
        out = self.propose(folder, candidate)
        self.assertEqual((out["ok"], out.get("id")), (False, reason), out)
        self.assertNotIn("config", out)
        self.assertFalse(self.paths.copies.exists())
        self.assertFalse(self.paths.dev_dir(folder).exists())
        return out["sentence"]

    def test_no_xcode_project(self):
        folder = self.base / "app"
        shutil.copytree(sample_app.REFUSALS / "swift-package", folder)
        git(folder, "init", "-q")
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "the package")
        self.before = files(folder)
        with mock.patch.object(onboard.build, "ensure_generator", side_effect=AssertionError("built the generator")):
            said = self.sentence(folder, "no-xcode-project")
            self.assertEqual(said, (
                "I found no Xcode project (`.xcodeproj`) in this folder or one below it, only `Package.swift`. Swift Live Edit builds "
                "your app from its Xcode project: start Claude in the folder that has it, or make one for the app in Xcode."))
            # The same for a config that's already written.
            self.assertEqual(self.sentence(folder, "no-xcode-project", ORDINARY), said)

    def test_no_mac_app(self):
        folder = self.app("ios-only")
        with mock.patch.object(onboard.build, "ensure_generator", side_effect=AssertionError("built the generator")):
            self.assertEqual(self.sentence(folder, "project-no-app"), (
                "`Ordinary.xcodeproj` has no app for the Mac: `Ordinary` builds for iOS. Swift Live Edit edits SwiftUI Mac apps: add "
                "a Mac destination to the target in Xcode, or start Claude in a Mac app's folder."))

    def test_an_app_group_the_code_uses(self):
        folder = self.app("app-group")
        line = line_of(folder, sample_app.APP, sample_app.APP_GROUP)
        self.assertEqual(self.sentence(folder, "app-group"), self.app_group_said(
            sample_app.APP, line, f'groupContainer: .identifier("{sample_app.APP_GROUP}")'))

    def test_an_app_group_beside_no_database(self):
        """A run with `"data": "none"` has no private home, and the group's folder would be the real app's."""
        def shared_folder(folder):
            for path in (folder / "Ordinary").glob("*.swift"):
                path.unlink()
            (folder / sample_app.APP).write_text(
                "import SwiftUI\n\n@main\nstruct OrdinaryApp: App {\n"
                f"    let box = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: \"{sample_app.APP_GROUP}\")\n"
                "    var body: some Scene {\n        WindowGroup {\n            Text(\"a\")\n        }\n    }\n}\n")

        folder = self.app(edit=shared_folder)
        excerpt = 'FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: "group.d'  # the scan's cut
        said = self.app_group_said(sample_app.APP, 5, excerpt)
        self.assertEqual(self.sentence(folder, "app-group", {"schema": 1, "data": "none"}), said)
        self.assertEqual(self.sentence(folder, "app-group"), said)

    def app_group_said(self, file: str, line: int, excerpt: str) -> str:
        """Step 5's sentence, word for word."""
        return (f"`{file}` line {line} keeps data in an App Group folder (`{excerpt}`), which a run on a private copy can't move, "
                "so I can't run this app yet. The scan reads every `#if` branch, so the App Group has to leave the app's code "
                "before I can: ask Claude whether the app still needs it.")

    def test_an_app_group_in_the_entitlements_alone(self):
        """SwiftData's default store would be in the group's folder, though the code never names it."""
        def entitled(folder):
            path = folder / sample_app.APP
            path.write_text(path.read_text().replace(
                f', groupContainer: .identifier("{sample_app.APP_GROUP}")', ""))

        folder = self.app("app-group", edit=entitled)
        self.assertEqual(self.sentence(folder, "app-group-entitlement"), (
            f"`Ordinary.entitlements` gives the app the App Group `{sample_app.APP_GROUP}`, and SwiftData keeps a store with "
            "no path of its own in that group's folder, which a run on a private copy can't move. So I can't run this app yet: "
            "ask Claude whether the app still needs the App Group."))

    def test_a_document_app(self):
        folder = self.app("document-group")
        line = line_of(folder, sample_app.APP, "DocumentGroup(")
        said = (f"`OrdinaryApp` opens documents (`DocumentGroup`, line {line} of `{sample_app.APP}`), and a run can't keep the "
                "files you open off the real ones, so I can't run document apps yet. Swift Live Edit edits apps whose windows are a "
                "`WindowGroup` or a `Window`.")
        self.assertEqual(self.sentence(folder, "document-group"), said)
        # Entry points don't get a document app through.
        entries = {**ORDINARY, "entryPoints": [{"template": "reload-start", "file": "Ordinary/NoteDocument.swift",
                                                "anchor": "TextEditor(text: $document.text)"}]}
        self.assertEqual(self.sentence(folder, "document-group", entries), said)

    def test_only_a_menu_bar_item(self):
        folder = self.app("menu-bar-only")
        line = line_of(folder, sample_app.APP, "MenuBarExtra(")
        said = (f"`OrdinaryApp` shows only a menu bar item (`MenuBarExtra`, line {line} of `{sample_app.APP}`), and "
                "the code makes no window or panel of its own, so there's no window Swift Live Edit can edit in. Add a `Window` or "
                "`WindowGroup` that shows the view you want to edit.")
        self.assertEqual(self.sentence(folder, "menu-bar-only"), said)
        self.assertEqual(self.sentence(folder, "menu-bar-only", ORDINARY), said)

    def test_a_menu_bar_item_and_a_panel_goes_to_claude(self):
        out = self.propose(self.app("menu-bar-panel"))  # Maccy's shape
        self.assertEqual((out["ok"], out["config"]), (True, None), out)
        [question] = out["questions"]
        self.assertEqual(question["id"], "entry-points")
        self.assertEqual({w["file"] for w in question["look"]}, {"Ordinary/FloatingPanel.swift"})

    def test_no_main_app_struct(self):
        def unmarked(folder):
            path = folder / sample_app.APP
            path.write_text(path.read_text().replace("@main\n", ""))

        self.assertEqual(self.sentence(self.app(edit=unmarked), "no-app"), (
            "I found no `@main` SwiftUI App struct in this folder, so I don't know where the app starts. Check that the app's "
            "sources are in this folder, and in `scanInclude` if `live-edit.json` has one."))

    def test_a_static_main_of_its_own(self):
        self.assertEqual(self.sentence(self.app("own-main"), "app-own-main"), (
            "`OrdinaryApp` has its own `static func main()`, which could open data before Swift Live Edit's check runs, so I can't "
            "run this app. Remove that `main()` and let SwiftUI start the app, and I can run it."))

    def test_a_local_packages_main_is_not_the_apps(self):
        out = self.proposed(self.app("local-package"))
        self.assertEqual(out["config"], ORDINARY)
        self.assertEqual(out["summary"]["window"]["file"], sample_app.APP)

    def test_a_database_a_packages_tool_opens_is_not_the_apps(self):
        def seeding(folder):
            (folder / "NotesKit/Sources/seed/main.swift").write_text(
                "import SwiftData\nimport Foundation\n"
                "let c = ModelConfiguration(url: URL.temporaryDirectory.appending(path: \"seed.store\"))\n")

        folder = self.app("local-package", edit=seeding)
        self.assertEqual(self.proposed(folder)["config"], ORDINARY)
        self.assertEqual(self.proposed(folder, ORDINARY)["config"], ORDINARY)

    def fake_home_path(self, folder, linked: bool):
        """The app links the package's library, and the package gets a test-support library that writes out a `/Users/…`
        path, as Tidepool's does. `linked`: the library the app links uses the test support."""
        kit = folder / "NotesKit"
        (kit / "Sources/TestSupport").mkdir()
        (kit / "Sources/TestSupport/Fake.swift").write_text('public let fakeHome = "/Users/tester"\n')
        manifest = kit / "Package.swift"
        uses = ', dependencies: ["TestSupport"]' if linked else ""  # outside the f-string: Python 3.11 takes no backslash in one
        manifest.write_text(manifest.read_text().replace(
            '.target(name: "NotesKit"),',
            f'.target(name: "NotesKit"{uses}),\n'
            '        .target(name: "TestSupport"),'))
        link_product(folder, "NotesKit")

    def test_a_library_the_app_does_not_link_refuses_nothing(self):
        folder = self.app("local-package", edit=lambda f: self.fake_home_path(f, linked=False))
        self.assertEqual(self.proposed(folder)["config"], ORDINARY)
        self.assertEqual(self.proposed(folder, ORDINARY)["config"], ORDINARY)

    def test_a_library_the_app_reaches_through_another_still_refuses(self):
        folder = self.app("local-package", edit=lambda f: self.fake_home_path(f, linked=True))
        said = self.sentence(folder, "home-users-path")
        self.assertIn("`NotesKit/Sources/TestSupport/Fake.swift` line 1", said)

    def start(self, folder: Path, config_doc: dict, stop_at_copy: bool = False):
        """A start of `folder` up to its first pass, with everything after it patched to fail the test: nothing is built,
        copied or launched."""
        (folder / "live-edit.json").write_text(json.dumps(config_doc))
        self.before = files(folder)

        def never(*a, **k):
            raise AssertionError("a start went on")

        def reached(*a, **k):
            raise Refusal("test-reached-copy", "the passes are done")

        with mock.patch.object(setup.build, "ensure_generator", lambda paths, ledger=None: GEN), \
                mock.patch.object(setup, "copy_data", reached if stop_at_copy else never), \
                mock.patch.object(setup, "do_build", never), mock.patch.object(setup, "launch", never), \
                mock.patch.object(setup.appctl, "stop", never):
            row, app = setup.setup(self.paths, folder, with_injection=False, say=lambda s: None)
        self.assertIsNone(app)
        self.assertEqual(files(folder), self.before)
        return row

    def test_a_start_refuses_a_database_outside_the_home_folder(self):
        """A hand-written config: `onboard` never saw it."""
        folder = self.app(edit=store_at('URL.temporaryDirectory.appending(path: "notes.store")'))
        line = line_of(folder, sample_app.APP, "ModelConfiguration(")
        row = self.start(folder, ORDINARY)
        self.assertEqual((row["refusal"]["id"], row["refusal"]["sentence"]), ("database-outside-home", (
            f"The code keeps a database outside your home folder (`{sample_app.APP}` line {line}, in the temporary folder). "
            "The private home folder Swift Live Edit runs the app on doesn't move it, so a run could change the real file, and I "
            "can't run this app. Keep the database in Application Support and I can.")))
        self.assertEqual([s["step"] for s in row["steps"] if not s["ok"]], ["generate copy"])
        self.assertEqual([p for p in self.paths.copies.rglob("*") if p.is_file()], [])

    def redirected(self, folder: Path, keep_default: bool = False) -> dict:
        """`ORDINARY` kept off the real data by a `dataRedirectInit` entry, not the private home: the app opens its database
        at `Store().url`, the value the entry moves. With `keep_default`, it still opens SwiftData's default store."""
        (folder / "Ordinary/Store.swift").write_text(
            'import Foundation\n\nstruct Store {\n'
            '    let url = URL.applicationSupportDirectory.appending(path: "Ordinary/default.store")\n}\n')
        if not keep_default:
            store_at("Store().url")(folder)
        return {"schema": 1, "data": {"folder": "Ordinary", "file": "default.store"}, "entryPoints": [
            {"template": "dataRedirectInit", "file": "Ordinary/Store.swift", "args": {"file": "default.store"},
             "anchor": 'let url = URL.applicationSupportDirectory.appending(path: "Ordinary/default.store")'}]}

    def test_a_start_passes_a_database_the_redirect_entry_itself_moves(self):
        """The entry redirects the property, so the run never opens the temporary folder it names."""
        folder = self.app()
        config_doc = self.redirected(folder)
        was = 'URL.applicationSupportDirectory.appending(path: "Ordinary/default.store")'
        now = 'URL.temporaryDirectory.appending(path: "default.store")'
        store = folder / "Ordinary/Store.swift"
        store.write_text(store.read_text().replace(was, now).replace(
            "\n}\n", "\n    func configuration() -> ModelConfiguration { ModelConfiguration(url: url) }\n}\n"))
        config_doc["entryPoints"][0]["anchor"] = f"let url = {now}"
        row = self.start(folder, config_doc, stop_at_copy=True)
        self.assertEqual(row["refusal"]["id"], "test-reached-copy", row)

    def test_a_start_with_redirect_entries_refuses_a_database_outside_the_home_folder(self):
        folder = self.app(edit=store_at('URL.temporaryDirectory.appending(path: "notes.store")'))
        line = line_of(folder, sample_app.APP, "ModelConfiguration(")
        row = self.start(folder, self.redirected(folder))
        self.assertEqual((row["refusal"]["id"], row["refusal"]["sentence"]), ("database-outside-home", (
            f"The code keeps a database outside your home folder (`{sample_app.APP}` line {line}, in the temporary folder). "
            "The `dataRedirect` entries only move your data file, not this one, so a run could change the real file, and I "
            "can't run this app. Keep the database in Application Support, with a `dataRedirect` entry for it, and I can.")))
        self.assertEqual([p for p in self.paths.copies.rglob("*") if p.is_file()], [])

    def test_a_start_with_redirect_entries_refuses_a_database_in_the_home_folder_no_entry_moves(self):
        """The entry moves `Store.url`, and the app still opens SwiftData's default store, or one in Documents."""
        for keep_default, url, where in (
                (True, None, "SwiftData's default store, `Application Support/default.store`"),
                (False, 'URL.documentsDirectory.appending(path: "notes.store")', "`Documents/notes.store`")):
            with self.subTest(where):
                shutil.rmtree(self.base / "app", ignore_errors=True)
                folder = self.app(edit=store_at(url) if url else None)
                line = line_of(folder, sample_app.APP, "ModelConfiguration(")
                row = self.start(folder, self.redirected(folder, keep_default=keep_default))
                self.assertEqual((row["refusal"]["id"], row["refusal"]["sentence"]), ("database-not-redirected", (
                    "The code opens a database in your home folder that no `dataRedirect` entry moves "
                    f"(`{sample_app.APP}` line {line}, in {where}). The entries only move your data file, not this one, so "
                    "a run could change the real file, and I can't run this app. Ask Claude to keep it off your real data "
                    "with a `dataRedirect` entry.")))
                self.assertEqual([s["step"] for s in row["steps"] if not s["ok"]], ["generate copy"])
                self.assertEqual([p for p in self.paths.copies.rglob("*") if p.is_file()], [])

    def test_a_test_librarys_temporary_database_does_not_refuse_redirect_entries(self):
        """A `dataRedirect` app's scan reads every `Sources`; only the code it builds is asked about databases."""
        def temporary_store(f):
            (f / "NotesKit/Sources/TestSupport").mkdir()
            (f / "NotesKit/Sources/TestSupport/Temp.swift").write_text(
                'import SwiftData\nlet temp = ModelConfiguration(url: URL.temporaryDirectory.appending(path: "t.store"))\n')
            manifest = f / "NotesKit/Package.swift"
            manifest.write_text(manifest.read_text().replace(
                '.target(name: "NotesKit"),', '.target(name: "NotesKit"),\n        .target(name: "TestSupport"),'))
            link_product(f, "NotesKit")

        folder = self.app("local-package", edit=temporary_store)
        row = self.start(folder, self.redirected(folder), stop_at_copy=True)
        self.assertEqual(row["refusal"]["id"], "test-reached-copy", row)

    def test_a_start_of_an_ordinary_app_passes_the_check(self):
        row = self.start(self.app(), ORDINARY, stop_at_copy=True)
        self.assertEqual(row["refusal"]["id"], "test-reached-copy", row)
        self.assertEqual([s["ok"] for s in row["steps"] if s["step"] == "generate copy"], [True])

    def test_a_database_outside_the_home_folder(self):
        for url, where in (
            ('URL.temporaryDirectory.appending(path: "notes.store")', "in the temporary folder"),
            ('FileManager.default.temporaryDirectory.appending(path: "notes.store")', "in the temporary folder"),
            ('URL(fileURLWithPath: "/Users/Shared/Ordinary/notes.store")', "in `/Users/Shared/Ordinary/notes.store`"),
            ('URL(fileURLWithPath: "/Library/Application Support/Ordinary/notes.store")',
             "in `/Library/Application Support/Ordinary/notes.store`"),
            ('FileManager.default.urls(for: .applicationSupportDirectory, in: .localDomainMask)[0]'
             '.appending(path: "notes.store")', "in a folder the whole Mac shares"),
        ):
            with self.subTest(url):
                shutil.rmtree(self.base / "app", ignore_errors=True)
                folder = self.app(edit=store_at(url))
                line = line_of(folder, sample_app.APP, "ModelConfiguration(")
                said = self.sentence(folder, "database-outside-home")
                self.assertEqual(said, (
                    f"The code keeps a database outside your home folder (`{sample_app.APP}` line {line}, {where}). The private "
                    "home folder Swift Live Edit runs the app on doesn't move it, so a run could change the real file, and I can't run "
                    "this app. Keep the database in Application Support and I can."))
                self.assertEqual(self.sentence(folder, "database-outside-home", ORDINARY), said)  # a hand-written config too

    def test_a_database_with_a_name_no_config_can_take(self):
        folder = self.app(edit=store_at('URL.applicationSupportDirectory.appending(path: "notes (old).store")'))
        line = line_of(folder, sample_app.APP, "ModelConfiguration(")
        self.assertEqual(self.sentence(folder, "database-unnamed"), (
            f"I can't make a copy of this app's database (`{sample_app.APP}` line {line}, in a file whose name "
            "`live-edit.json` can't take): `live-edit.json` can only name one in Application Support, at most one folder deep. "
            "Keep the database there, under a plain name (letters, digits, spaces, `.`, `_` or `-`), and I can run the app."))

    def test_a_database_no_config_can_name(self):
        for url, where in (
            ('URL.documentsDirectory.appending(path: "notes.store")', "Documents"),
            ('URL.cachesDirectory.appending(path: "notes.store")', "Caches"),
            ('URL.applicationSupportDirectory.appending(path: "a/b/notes.store")',
             "Application Support, more than one folder deep"),
        ):
            with self.subTest(url):
                shutil.rmtree(self.base / "app", ignore_errors=True)
                folder = self.app(edit=store_at(url))
                line = line_of(folder, sample_app.APP, "ModelConfiguration(")
                self.assertEqual(self.sentence(folder, "database-unnamed"), (
                    f"I can't make a copy of this app's database (`{sample_app.APP}` line {line}, in {where}): `live-edit.json` "
                    "can only name one in Application Support, at most one folder deep. Keep the database there and I can run "
                    "the app."))

    def test_an_unnamed_database_beside_a_named_one_is_asked_about(self):
        cache = '\nlet other = ModelConfiguration(url: URL.applicationSupportDirectory.appending(path: "library.store"))\n'
        out = self.propose(self.app(edit=store_at('URL.cachesDirectory.appending(path: "thumbs.store")', cache)))
        self.assertEqual((out["ok"], out["config"]), (True, None), out)
        [question] = out["questions"]
        self.assertEqual([c["label"] for c in question["choices"]], ["library.store"])

    def test_icloud_still_holds_a_start_with_none(self):
        """Q15: the proposal says the app syncs, and a start with `"data": "none"` still waits for `Start anyway`."""
        def cloud_only(folder):
            for path in (folder / "Ordinary").glob("*.swift"):
                path.unlink()
            (folder / sample_app.APP).write_text(
                # The packages stay linked, so the app still imports `Design`: else the runtime has no module to go in.
                "import CloudKit\nimport Design\nimport SwiftUI\n\n@main\nstruct OrdinaryApp: App {\n    let box = CKContainer.default()\n"
                "    var body: some Scene {\n        WindowGroup {\n            Text(\"a\")\n        }\n    }\n}\n")

        folder = self.app(edit=cloud_only)
        out = self.proposed(folder, {"schema": 1, "data": "none"})
        self.assertEqual(out["summary"]["icloudNote"], onboard.ICLOUD)
        cfg = config.parse(folder, out["text"].encode())
        ctx = setup.Context(self.paths, folder, cfg, config.project_facts(cfg))
        with self.assertRaises(Refusal) as held:
            datamode.check_cloud(self.paths, ctx, ctx.facts.app_name)
        self.assertEqual(held.exception.id, "cloud-store")
        self.assertEqual(held.exception.extra["buttons"], ["Cancel", "Start anyway"])


class Failed(unittest.TestCase):
    def test_a_failure_of_xcode_or_the_disk_says_what_to_do(self):
        with mock.patch.object(onboard, "_work_out", side_effect=OSError("disk full")):
            out = onboard.propose("/nowhere", paths=None)
        self.assertEqual((out["ok"], out["id"]), (False, "onboard-failed"))
        self.assertEqual(out["sentence"], "I couldn't work out this app's `live-edit.json`. Run /swift-live-edit:run again; if it "
                         "happens again, ask Claude to look at this error: disk full")


class Command(unittest.TestCase):
    def test_status_says_whether_there_is_a_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(os.path.realpath(tmp))
            home, folder = base / "home", base / "app"
            home.mkdir()
            (folder / "Sources").mkdir(parents=True)
            git(folder, "init", "-q")

            def status(cwd):
                r = subprocess.run([sys.executable, str(CLI), "status", "--data", str(home / "data")], cwd=cwd,
                                   capture_output=True, text=True,
                                   env={**os.environ, "LIVE_EDIT_DEV": "1", "LIVE_EDIT_DEV_HOME": str(home)})
                self.assertEqual(r.returncode, 0, r.stderr)
                return json.loads(r.stdout)["config"]

            path = str(folder / "live-edit.json")
            self.assertEqual(status(folder), {"path": path, "exists": False})
            (folder / "live-edit.json").write_text("{}")
            self.assertEqual(status(folder / "Sources"), {"path": path, "exists": True})  # the worktree's, from below it

    def test_it_prints_json_and_reads_a_candidate_from_stdin(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, folder = Path(tmp) / "home", Path(tmp) / "app"
            home.mkdir()
            folder.mkdir()
            git(folder, "init", "-q")
            r = subprocess.run(
                [sys.executable, str(CLI), "onboard", "--candidate", "--data", str(home / "data")], cwd=folder,
                input='{"schema": 2}', capture_output=True, text=True,
                env={**os.environ, "LIVE_EDIT_DEV": "1", "LIVE_EDIT_DEV_HOME": str(home)})
            out = json.loads(r.stdout)
            self.assertEqual((r.returncode, out["ok"], out["id"]), (1, False, "config-bad"), r.stderr)
            self.assertEqual(git(folder, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
