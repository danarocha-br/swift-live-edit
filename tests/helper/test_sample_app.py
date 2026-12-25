"""Plan 10 step 2: the sample app, its variants and its data script.

Plan 11 step 9a: its metric in one local package, the views that read it in another, and the view that copied it.

Nothing here opens the app or reads its real data. The data script runs with HOME set to a scratch folder, so
every place it looks at is inside that folder. Building the app and its variants takes a few minutes, so it runs
only with LIVE_EDIT_BUILD_SAMPLE=1.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from helper import build, config, edits, origins

DATA_SH = sample_app.SOURCE / "data.sh"
GEN = support.PLUGIN_ROOT / "generator/.build/release/live-edit-gen"
PACKAGES = ["Packages/Design", "Packages/NoteViews"]
METRICS = "Packages/Design/Sources/Design/NoteMetrics.swift"
VIEWS = "Packages/NoteViews/Sources/NoteViews"


def _tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root)
        if any(fnmatch.fnmatch(part, pattern) for part in rel.parts for pattern in sample_app.IGNORED):
            continue
        h.update(str(rel).encode())
        h.update(path.read_bytes())
    return h.hexdigest()


class FixtureShape(unittest.TestCase):
    """The app is made the way Xcode 27 makes one: what later steps read from it."""

    def setUp(self):
        self.project = (sample_app.SOURCE / sample_app.PROJECT).read_text()
        self.app = (sample_app.SOURCE / sample_app.APP).read_text()

    def test_synchronized_folder(self):
        self.assertIn("objectVersion = 77;", self.project)
        self.assertIn("isa = PBXFileSystemSynchronizedRootGroup;", self.project)
        # No file is listed one by one: the only build files are the two local packages' products.
        self.assertEqual(re.findall(r"isa = PBXBuildFile; (\w+) =", self.project), ["productRef", "productRef"])
        self.assertEqual(re.findall(r"relativePath = (.+);", self.project), PACKAGES)

    def test_sandbox_from_the_build_setting_only(self):
        self.assertEqual(self.project.count("ENABLE_APP_SANDBOX = YES;"), 2)
        self.assertNotIn("CODE_SIGN_ENTITLEMENTS", self.project)
        self.assertEqual(list(sample_app.SOURCE.rglob("*.entitlements")), [])

    def test_its_own_bundle_id(self):
        self.assertEqual(self.project.count(f'PRODUCT_BUNDLE_IDENTIFIER = "{sample_app.BUNDLE_ID}";'), 2)

    def test_scenes_and_swiftdata_with_no_store_path(self):
        self.assertIn("WindowGroup {", self.app)
        self.assertIn("Settings {", self.app)
        self.assertIn("ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)", self.app)
        for path in [*(sample_app.SOURCE / "Ordinary").glob("*.swift"), *(sample_app.SOURCE / "Packages").glob("*/Sources/**/*.swift")]:
            text = path.read_text()
            self.assertNotIn("url:", text, path.name)
            self.assertNotIn("groupContainer", text, path.name)

    def test_a_metric_its_readers_and_a_copy_of_one_of_its_values(self):
        source = (sample_app.SOURCE / METRICS).read_text()
        self.assertEqual(re.findall(r"public static let (\w+): CGFloat = \d+", source), ["gap", "lineGap", "detailPadding"])
        swift = {p.name: p.read_text() for folder in ("Ordinary", VIEWS) for p in (sample_app.SOURCE / folder).glob("*.swift")}
        self.assertEqual(sorted(n for n, text in swift.items() if "NoteMetrics." in text),
                         ["ContentView.swift", "NoteEditor.swift", "NoteHeading.swift"])
        # Stored, and not a number: the generator doesn't rewrite it to a computed one, so it keeps the value it read.
        self.assertIn("private static let listInsets = EdgeInsets(top: NoteMetrics.gap,", swift["ContentView.swift"])
        for name in ("NoteEditor.swift", "NoteHeading.swift"):
            self.assertNotIn("static let", swift[name], name)


@unittest.skipUnless(Path("/usr/bin/swift").exists(), "needs the Swift toolchain")
class Metric(unittest.TestCase):
    """What the generator and the helper read from the metric. The app is neither built nor opened."""

    @classmethod
    def setUpClass(cls):
        if not GEN.is_file():
            subprocess.run(["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path",
                            str(GEN.parents[2])], check=True, capture_output=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.real = sample_app.make(None, self.base / "wt")
        subprocess.run(["/usr/bin/git", "init", "-q", "-b", "main", str(self.real)], check=True)  # the generator lists
        subprocess.run(["/usr/bin/git", "-C", str(self.real), "add", "-A"], check=True)  # files with git

    def gen(self, *args: str, request: str | None = None) -> list[dict]:
        r = subprocess.run([str(GEN), *args], capture_output=True, text=True, input=request, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return [json.loads(line) for line in r.stdout.splitlines() if line.startswith("{")]

    def make_tagged_copy(self) -> Path:
        """The tagged copy, made as setup makes it, without building it. Returns the generator's state folder."""
        state = self.base / "gen"
        state.mkdir()
        options = state / "options.json"
        data = config.DataSection(none=False, file="default.store", base="container", redirect="home")
        cfg = config.Config(root=self.real, schema=1, entry_points=[], data=data)
        facts = config.ProjectFacts("Ordinary.xcodeproj", "Ordinary", ["Ordinary"], PACKAGES)
        options.write_text(json.dumps(config.gen_options(cfg, facts, build.RUNTIME_SRC)))
        self.gen("all", str(self.real), str(self.base / "copy"), str(state), "--options", str(options))
        return state

    def test_the_helper_has_a_name_in_another_package_to_warm_with(self):
        # With none, the helper starts SourceKit-LSP as failed, and every name in a package is read-only.
        probe = edits.warm_probe(SimpleNamespace(worktree=self.real, gen_state=self.make_tagged_copy()))
        self.assertIsNotNone(probe)
        self.assertEqual(Path(probe[0]).parent, self.real / VIEWS)

    def test_a_new_value_reloads_the_file_that_copied_it(self):
        state = self.make_tagged_copy()
        old = (self.real / METRICS).read_text()
        new = old.replace("static let gap: CGFloat = 8", "static let gap: CGFloat = 10")
        self.assertNotEqual(old, new)
        request = json.dumps({"files": [{"rel": METRICS, "old": old, "new": new}]}) + "\n"
        answer = self.gen("route", str(self.real), str(self.base / "copy"), str(state), request=request)[-1]
        first = answer["files"][0]
        self.assertEqual((answer["route"], first["rel"], first["alsoReload"]),
                         ("reload", METRICS, ["Ordinary/ContentView.swift"]), answer)

    def test_a_readers_rows_name_the_metric_as_their_origin(self):
        index = SimpleNamespace(report=self.gen("index", str(self.real))[-1])
        for rel, name in ((f"{VIEWS}/NoteHeading.swift", "NoteMetrics.lineGap"),
                          (f"{VIEWS}/NoteEditor.swift", "NoteMetrics.gap")):
            with self.subTest(rel):
                lines = (self.real / rel).read_text().split("\n")
                line = next(i for i, text in enumerate(lines, 1) if "VStack(" in text)
                column = lines[line - 1].index("VStack") + 1
                fields = self.gen("splice", "fields", "clean", str(self.real / rel), f"{line}:{column}")[-1]
                src = origins.Sources(rel=rel, line=line, column=column, key="", name=fields["name"],
                                      leaves=fields["leaves"], root=self.real, index=index, chain=fields.get("chain"))
                row = next(r for r in origins.props(src)["props"] if r["prop"] == "gap")  # the stack's spacing
                self.assertEqual((row["origin"]["kind"], row["origin"]["name"], row["origin"]["path"]),
                                 ("metric", name, METRICS), row)


class Variants(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sample-app-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_each_variant_is_made_and_the_source_is_untouched(self):
        before = _tree_digest(sample_app.SOURCE)
        expected = {
            "sandbox-off": (sample_app.PROJECT, "ENABLE_APP_SANDBOX = NO;"),
            "core-data": ("Ordinary/Persistence.swift", "NSPersistentContainer(name: \"Ordinary\")"),
            "two-windows": (sample_app.APP, 'Window("Pinned Notes", id: "pinned")'),
            "app-group": (sample_app.APP, f'groupContainer: .identifier("{sample_app.APP_GROUP}")'),
            "document-group": (sample_app.APP, "DocumentGroup(newDocument: NoteDocument())"),
            "menu-bar-only": (sample_app.APP, "MenuBarExtra("),
            "custom-panel": ("Ordinary/AppDelegate.swift", "NSPanel("),
            "ios-only": (sample_app.PROJECT, "SDKROOT = iphoneos;"),
            "own-main": ("Ordinary/OwnMain.swift", "static func main()"),
            "menu-bar-panel": ("Ordinary/FloatingPanel.swift", "class FloatingPanel: NSPanel"),
            "local-package": (sample_app.PROJECT, "relativePath = NotesKit;"),
        }
        self.assertEqual(set(expected), set(sample_app.VARIANTS))
        for variant, (rel, text) in expected.items():
            with self.subTest(variant):
                dest = sample_app.make(variant, self.tmp / variant)
                self.assertIn(text, (dest / rel).read_text())
        self.assertEqual(_tree_digest(sample_app.SOURCE), before)

    def test_what_each_variant_changes(self):
        source_app = (sample_app.SOURCE / sample_app.APP).read_text()

        off = sample_app.make("sandbox-off", self.tmp / "off")
        self.assertNotIn("ENABLE_APP_SANDBOX = YES;", (off / sample_app.PROJECT).read_text())
        self.assertNotIn("ENABLE_USER_SELECTED_FILES", (off / sample_app.PROJECT).read_text())
        self.assertEqual((off / sample_app.APP).read_text(), source_app)

        core = sample_app.make("core-data", self.tmp / "core")
        swift = {p.name: p.read_text() for p in (core / "Ordinary").glob("*.swift")}
        self.assertNotIn("import SwiftData", "".join(swift.values()))
        self.assertIn("NSManagedObject", swift["Note.swift"])
        self.assertIn("WelcomeNotes.insertIfEmpty", swift["ContentView.swift"])  # it still seeds its store
        self.assertTrue((core / "Ordinary/Ordinary.xcdatamodeld/Ordinary.xcdatamodel/contents").is_file())
        self.assertIn("NSManagedObjectContextObjectsDidChange", swift["Persistence.swift"])  # it saves edits, as SwiftData does

        two = sample_app.make("two-windows", self.tmp / "two")
        self.assertIn("WindowGroup {", (two / sample_app.APP).read_text())

        group = sample_app.make("app-group", self.tmp / "group")
        self.assertIn(sample_app.APP_GROUP, (group / "Ordinary.entitlements").read_text())
        self.assertIn("CODE_SIGN_ENTITLEMENTS = Ordinary.entitlements;", (group / sample_app.PROJECT).read_text())

        doc = sample_app.make("document-group", self.tmp / "doc")
        self.assertNotIn("WindowGroup", (doc / sample_app.APP).read_text())

        menu = sample_app.make("menu-bar-only", self.tmp / "menu")
        app = (menu / sample_app.APP).read_text()
        self.assertNotIn("WindowGroup", app)
        self.assertNotIn("Settings", app)  # nothing of the app's own but the menu bar item
        self.assertIn("INFOPLIST_KEY_LSUIElement = YES;", (menu / sample_app.PROJECT).read_text())

        panel = sample_app.make("custom-panel", self.tmp / "panel")
        app = (panel / sample_app.APP).read_text()
        self.assertNotIn("WindowGroup", app)
        self.assertIn("@NSApplicationDelegateAdaptor", app)
        self.assertIn("static let sharedModelContainer", app)  # the panel uses the App's own store

    def test_a_drifted_source_fails_its_variant(self):
        src = sample_app.make(None, self.tmp / "src")
        (src / sample_app.APP).write_text((src / sample_app.APP).read_text().replace("WindowGroup", "Window"))
        original = sample_app.SOURCE
        sample_app.SOURCE = src
        self.addCleanup(setattr, sample_app, "SOURCE", original)
        with self.assertRaises(AssertionError):
            sample_app.make("custom-panel", self.tmp / "drifted")

    def test_the_plain_app_is_a_copy(self):
        dest = sample_app.make(None, self.tmp / "plain")
        self.assertEqual(_tree_digest(dest), _tree_digest(sample_app.SOURCE))

    def test_unknown_variant(self):
        with self.assertRaises(ValueError):
            sample_app.make("two-docks", self.tmp / "x")
        self.assertFalse((self.tmp / "x").exists())


class DataScript(unittest.TestCase):
    """data.sh's refusals, in a scratch HOME: nothing it touches is outside it, and no app is opened."""

    OURS = ("ZNOTE", "Z_PRIMARYKEY", "Z_METADATA", "Z_MODELCACHE", "ACHANGE", "ATRANSACTION")
    MARKER = ".live-edit-ordinary-marker"

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="sample-home-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.shared = self.home / "Library/Application Support"
        self.boxed = self.home / f"Library/Containers/{sample_app.BUNDLE_ID}/Data/Library/Application Support"

    def run_sh(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "HOME": str(self.home)}
        return subprocess.run(["bash", str(DATA_SH), *args], capture_output=True, text=True, env=env, timeout=30)

    def fake_app(self, bundle_id: str, signed: bool = False) -> Path:
        """A bundle that is never launched: every case here is refused before that."""
        app = self.home / "Fake.app"
        (app / "Contents/MacOS").mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleIdentifier": bundle_id, "CFBundleExecutable": "Fake"}))
        exe = app / "Contents/MacOS/Fake"
        exe.write_text("#!/bin/sh\nexit 0\n")
        exe.chmod(0o755)
        if signed:  # ad hoc and without the sandbox: an unsandboxed build
            subprocess.run(["codesign", "-s", "-", "--force", str(app)], check=True, capture_output=True)
        return app

    def store(self, path: Path, tables: tuple[str, ...], marker: bool) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            for name in tables:
                db.execute(f"CREATE TABLE {name} (Z_PK INTEGER PRIMARY KEY)")
        if marker:
            (path.parent / self.MARKER).touch()
        return path

    def test_usage(self):
        self.assertEqual(self.run_sh().returncode, 2)
        self.assertEqual(self.run_sh("make").returncode, 2)
        self.assertEqual(self.run_sh("make", "--app").returncode, 2)
        self.assertEqual(self.run_sh("make", "--folder", "x").returncode, 2)

    def test_another_bundle_id_is_refused(self):
        r = self.run_sh("make", "--app", str(self.fake_app("com.example.other")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("refused", r.stderr)

    def test_an_unsigned_app_is_refused(self):
        r = self.run_sh("make", "--app", str(self.fake_app(sample_app.BUNDLE_ID)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("no signature", r.stderr)

    @unittest.skipUnless(shutil.which("codesign"), "needs codesign")
    def test_another_apps_default_store_is_refused_and_left_alone(self):
        theirs = self.store(self.shared / "default.store", ("ZBOOK", "Z_PRIMARYKEY", "Z_METADATA"), marker=False)
        before = theirs.read_bytes()
        r = self.run_sh("make", "--app", str(self.fake_app(sample_app.BUNDLE_ID, signed=True)))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("another unsandboxed SwiftData app", r.stderr)
        self.assertEqual(self.run_sh("remove").returncode, 1)
        self.assertIn("not made by this script", self.run_sh("status").stdout)
        self.assertEqual(theirs.read_bytes(), before)

    def test_a_marker_is_not_enough(self):
        """A marker left beside another app's store (the shared folder) doesn't make that store ours."""
        theirs = self.store(self.shared / "default.store", ("ZBOOK", "Z_PRIMARYKEY"), marker=True)
        self.assertEqual(self.run_sh("remove").returncode, 1)
        self.assertTrue(theirs.exists())
        self.assertFalse((self.shared / self.MARKER).exists())

    def test_tables_are_not_enough(self):
        unmarked = self.store(self.boxed / "default.store", self.OURS, marker=False)
        self.assertEqual(self.run_sh("remove").returncode, 1)
        self.assertTrue(unmarked.exists())

    def test_remove_deletes_this_scripts_stores_and_nothing_else(self):
        boxed = self.store(self.boxed / "default.store", self.OURS, marker=True)
        (self.boxed / "default.store-wal").write_bytes(b"x")
        core = self.store(self.boxed / "Ordinary/Ordinary.sqlite", self.OURS[:4], marker=True)
        shared = self.store(self.shared / "default.store", self.OURS, marker=True)
        (self.boxed / "keep.txt").write_bytes(b"x")
        self.assertEqual(self.run_sh("status").stdout.count("made by this script"), 3)
        r = self.run_sh("remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        for path in (boxed, core, shared):
            self.assertFalse(path.exists(), path)
        self.assertEqual(sorted(p.name for p in self.boxed.iterdir()), ["keep.txt"])
        self.assertEqual(list(self.shared.iterdir()), [])
        self.assertIn("no store", self.run_sh("status").stdout)


@unittest.skipUnless(os.environ.get("LIVE_EDIT_BUILD_SAMPLE") == "1" and shutil.which("xcodebuild"),
                     "builds the sample app and its variants (a few minutes): LIVE_EDIT_BUILD_SAMPLE=1")
class Builds(unittest.TestCase):
    def test_the_app_and_each_variant_build(self):
        tmp = Path(tempfile.mkdtemp(prefix="sample-build-"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for variant in [None, *sorted(set(sample_app.VARIANTS) - sample_app.NOT_BUILT)]:
            name = variant or "plain"
            with self.subTest(name):
                dest = sample_app.make(variant, tmp / name)
                r = subprocess.run(["xcodebuild", "-project", str(dest / "Ordinary.xcodeproj"), "-scheme", "Ordinary",
                                    "-configuration", "Debug", "-derivedDataPath", str(tmp / f"dd-{name}"), "build"],
                                   capture_output=True, text=True, timeout=600)
                self.assertIn("** BUILD SUCCEEDED **", r.stdout, r.stdout[-2000:])


if __name__ == "__main__":
    unittest.main()
