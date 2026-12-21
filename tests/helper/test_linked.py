"""Plan 10 step 10: which package folders the app is built from. A folder is left out only when the project file and the
manifests say so; anything they don't settle reads everything that's found. No Swift is run here: the manifests are
`swift package dump-package`'s shape, given by hand."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401  (puts the plugin on the path)
from helper import buildsettings, config, linked

LOCAL = '\t\t{key} /* {name} */ = {{\n\t\t\tisa = XCSwiftPackageProductDependency;\n\t\t\tproductName = {name};\n\t\t}};\n'
REMOTE = ('\t\tR1 /* XCRemoteSwiftPackageReference "gone" */ = {{\n\t\t\tisa = XCRemoteSwiftPackageReference;\n\t\t}};\n'
          '\t\t{key} /* {name} */ = {{\n\t\t\tisa = XCSwiftPackageProductDependency;\n'
          '\t\t\tpackage = R1 /* XCRemoteSwiftPackageReference "gone" */;\n\t\t\tproductName = {name};\n\t\t}};\n')
TARGET = ('\t\t{key} /* {name} */ = {{\n\t\t\tisa = PBXNativeTarget;\n\t\t\tpackageProductDependencies = (\n{deps}\t\t\t);\n'
          '\t\t\tproductType = "{kind}";\n\t\t}};\n')
EVERYTHING = ["Kit/Sources/**"]  # what it falls back to for one package with its targets in `Sources`
APP = "com.apple.product-type.application"
TESTS = "com.apple.product-type.bundle.unit-test"


def project(app: list, tests: list = (), remote: list = ()) -> str:
    records, out = "", []
    for n, (names, kind) in enumerate(((app, APP), (tests, TESTS))):
        deps = ""
        for name in names:
            key = f"P{n}{name}"
            records += (REMOTE if name in remote else LOCAL).format(key=key, name=name)
            deps += f"\t\t\t\t{key} /* {name} */,\n"
        out.append(TARGET.format(key=f"T{n}", name=f"T{n}", deps=deps, kind=kind))
    return "".join(out) + records


def target(name, *deps, **more):
    return {"name": name, "dependencies": [{"byName": [d, None]} if isinstance(d, str) else d for d in deps], **more}


def manifest(*targets, products=None, local=()):
    return {"targets": list(targets), "dependencies": [{"fileSystem": [{"path": str(p)}]} for p in local],
            "products": [{"name": n, "targets": [n]} for n in (products or [t["name"] for t in targets])]}


class Linked(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="linked-")).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.proj = self.root / "App.xcodeproj"
        self.proj.mkdir()
        self.asked = []

    def package(self, name: str, *targets: str) -> Path:
        folder = self.root / name
        for t in targets:
            (folder / "Sources" / t).mkdir(parents=True)
        folder.mkdir(exist_ok=True)
        (folder / "Package.swift").write_text("// manifest\n")
        return folder

    def sources(self, pbx: str, manifests: dict, packages=("Kit",), **kw):
        (self.proj / "project.pbxproj").write_text(pbx)

        def run(argv, **k):
            name = Path(argv[argv.index("--package-path") + 1]).name
            self.asked.append(name)
            doc = manifests.get(name)
            return SimpleNamespace(returncode=0 if doc else 1, stdout=json.dumps(doc), stderr="")

        return linked.sources(self.proj, self.root, list(packages), run=run, **kw)

    def test_only_what_the_app_links_and_what_that_depends_on(self):
        self.package("Kit", "UI", "Core", "TestSupport", "tool")
        kit = manifest(target("UI", "Core"), target("Core"), target("TestSupport", "Core"), target("tool"),
                       target("CoreTests", "TestSupport"), products=["UI", "Core", "TestSupport"])
        self.assertEqual(self.sources(project(["UI"], tests=["TestSupport"]), {"Kit": kit}),
                         ["Kit/Sources/Core/**", "Kit/Sources/UI/**"])

    def test_a_package_reached_through_another(self):
        self.package("Kit", "UI"), self.package("Base", "Base", "Spare")
        manifests = {
            "Kit": manifest(target("UI", {"product": ["Base", "base", None, None]}), local=[self.root / "Base"]),
            "Base": manifest(target("Base"), target("Spare")),
        }
        for listed in (("Base", "Kit"), ("Kit",)):  # the project may name only the outer one
            with self.subTest(listed):
                self.assertEqual(self.sources(project(["UI"]), manifests, packages=listed),
                                 ["Base/Sources/Base/**", "Kit/Sources/UI/**"])

    def test_a_product_the_project_only_links_in_a_build_phase(self):
        """No target lists it: it's still read."""
        self.package("Kit", "UI", "Extra")
        pbx = project(["UI"]) + LOCAL.format(key="X9", name="Extra") + "\t\tF1 = {isa = PBXBuildFile; productRef = X9; };\n"
        self.assertEqual(self.sources(pbx, {"Kit": manifest(target("UI"), target("Extra"))}),
                         ["Kit/Sources/Extra/**", "Kit/Sources/UI/**"])

    def test_records_without_comments_or_tabs(self):
        self.package("Kit", "UI", "Core")
        kit = {"Kit": manifest(target("UI"), target("Core"))}
        plain = re.sub(r" /\*.*?\*/", "", project(["UI"]))
        self.assertEqual(self.sources(plain, kit), ["Kit/Sources/UI/**"])
        spaced = project(["UI"], tests=["Core"]).replace("\t", "    ")
        self.assertEqual(self.sources(spaced, kit), ["Kit/Sources/UI/**"])

    def test_targets_are_told_apart_however_they_are_indented(self):
        """Found by their tabs, the app's would run into the tests' and its library would read as theirs."""
        self.package("Kit", "UI", "Core")
        kit = {"Kit": manifest(target("UI"), target("Core"))}
        mixed = project(["UI"], tests=["Core"]).replace("\t\t};\n", "    };\n", 1)
        self.assertEqual(self.sources(mixed, kit), ["Kit/Sources/UI/**"])

    def test_only_tests_link_reads_no_package(self):
        self.package("Kit", "UI")
        self.assertEqual(self.sources(project([], tests=["UI"]), {"Kit": manifest(target("UI"))}), [])

    def test_a_remote_packages_product_is_not_looked_for_here(self):
        self.package("Kit", "UI")
        self.assertEqual(self.sources(project(["UI", "Sparkle"], remote=["Sparkle"]), {"Kit": manifest(target("UI"))}),
                         ["Kit/Sources/UI/**"])

    def test_a_target_with_its_own_path(self):
        (self.package("Kit") / "Code/Screens").mkdir(parents=True)
        kit = manifest(target("UI", path="Code/Screens"))
        self.assertEqual(self.sources(project(["UI"]), {"Kit": kit}), ["Kit/Code/Screens/**"])

    def test_a_package_with_its_one_target_in_sources(self):
        (self.package("Kit") / "Sources").mkdir()
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"))}), ["Kit/Sources/**"])

    def test_what_it_cant_tell_reads_every_sources(self):
        self.package("Kit", "UI")
        kit = manifest(target("UI"))
        for why, pbx, manifests in (
            ("a sub-project", project(["UI"]) + "projectReferences = (\n", {"Kit": kit}),
            ("a target that can't be read", project(["UI"]).replace("productType = ", "kind = "), {"Kit": kit}),
            ("a local product no package declares", project(["Other"]), {"Kit": kit}),
            ("a manifest that can't be read", project(["UI"]), {}),
            ("a target that is the whole package", project(["Gone"]), {"Kit": manifest(target("Gone", path="."))}),
            ("a target with no folder", project(["UI"]), {"Kit": manifest(target("UI", path="Gone"))}),
            ("a folder spelled another way", project(["UI"]), {"Kit": manifest(target("UI", path="sources/ui"))}),
            ("sources outside the target's folder", project(["UI"]), {"Kit": manifest(target("UI", sources=["../x"]))}),
            ("no product record", project([]), {"Kit": kit}),
            ("a link to a record that isn't there", project(["UI"]) + "productRef = ZZ\n", {"Kit": kit}),
            ("a dependency of an unknown kind", project(["UI"]), {"Kit": manifest(target("UI", {"new": ["x"]}))}),
            ("a record that isn't there", project(["UI"]).replace("XCSwiftPackageProductDependency", "X"), {"Kit": kit}),
        ):
            with self.subTest(why):
                self.assertTrue({"Kit/Sources/**", "Kit/**"} & set(self.sources(pbx, manifests)))

    def test_a_symlink_in_a_target(self):
        """SwiftPM compiles what it points at; the scan doesn't follow it."""
        folder = self.package("Kit", "UI", "Common")
        (folder / "Sources/Common/Shared.swift").write_text("")
        (folder / "Sources/UI/Shared.swift").symlink_to("../Common/Shared.swift")
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"), target("Common"))}), EVERYTHING)

    def test_a_workspace_with_another_project(self):
        self.package("Kit", "UI")
        workspace = self.root / "All.xcworkspace"
        workspace.mkdir()
        data = workspace / "contents.xcworkspacedata"
        data.write_text('<FileRef location = "group:App.xcodeproj">')
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"))}), ["Kit/Sources/UI/**"])
        data.write_text('<FileRef location = "group:App.xcodeproj"><FileRef location = "group:Other/Other.xcodeproj">')
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"))}), EVERYTHING)

    def test_reading_everything_is_never_less_than_a_told_answer(self):
        """A package only another one names, and targets outside `Sources`, test targets aside."""
        (self.package("Kit", "UI") / "Code/Extra").mkdir(parents=True)
        self.package("Base", "Base"), (self.root / "Kit/Checks").mkdir()
        manifests = {
            "Kit": manifest(target("UI", {"product": ["Base", "base", None, None]}), target("Extra", path="Code/Extra"),
                            target("Checks", path="Checks", type="test"), local=[self.root / "Base"]),
            "Base": manifest(target("Base")),
        }
        self.assertEqual(self.sources(project(["Other"]), manifests),
                         ["Base/Sources/**", "Kit/Code/Extra/**", "Kit/Sources/**"])

    def test_a_target_at_the_clones_root_reads_the_whole_clone(self):
        """`./**` would match nothing. And a glob of the whole clone isn't a library: the app's `@main` stays the app's."""
        (self.root / "Sources/Core").mkdir(parents=True)
        (self.root / "Package.swift").write_text("// manifest\n")
        doc = manifest(target("UI", path="."), target("Core"))
        self.assertEqual(self.sources(project(["UI"]), {self.root.name: doc}, packages=(".",)), ["**"])
        facts = config.ProjectFacts("App.xcodeproj", "App", ["App"], ["."], linked_globs=["**"], narrowed=True)
        self.assertEqual(config.scan_scope(facts), ["App/**", "**"])
        self.assertEqual(config.library_scope(facts), ["Sources/**"])

    def test_the_source_folder_swiftpm_would_take(self):
        """The first root that's there, and the target's folder in it or the root itself: never a later root's."""
        folder = self.package("Kit")
        (folder / "Sources").mkdir()
        (folder / "src/UI").mkdir(parents=True)
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"))}), ["Kit/Sources/**"])

    def test_folders_are_looked_at_every_time(self):
        folder = self.package("Kit")
        (folder / "src/UI").mkdir(parents=True)
        ask = dict(pbx=project(["UI"]), manifests={"Kit": manifest(target("UI"))},
                   cache=buildsettings.Cache(self.root / "state" / "facts.json"))
        self.assertEqual(self.sources(**ask), ["Kit/src/UI/**"])
        (folder / "Sources").mkdir()
        (folder / "src/UI").rename(folder / "Sources/UI")
        self.assertEqual(self.sources(**ask), ["Kit/Sources/UI/**"])
        self.assertEqual(self.asked, ["Kit"])  # SwiftPM only once

    def test_the_answer_is_kept_until_a_manifest_changes(self):
        self.package("Kit", "UI", "Core")
        cache = buildsettings.Cache(self.root / "state" / "facts.json")
        first = self.sources(project(["UI"]), {"Kit": manifest(target("UI"), target("Core"))}, cache=cache)
        self.assertEqual(first, ["Kit/Sources/UI/**"])

        def later(**kw):  # SwiftPM can't be asked now: only a kept answer comes back
            return linked.sources(self.proj, self.root, ["Kit"], cache=cache, run=self.fail_run, **kw)

        self.assertEqual(later(), first)
        (self.root / "Kit" / "Package.swift").write_text("// manifest, changed\n")
        self.assertEqual(later(), EVERYTHING)
        self.assertEqual(later(offline=True), first)  # a restart takes the last answer

    def test_cant_tell_is_kept_too(self):
        """The page asks for the project's facts on most requests: SwiftPM isn't run on each."""
        self.package("Kit", "UI")
        cache = buildsettings.Cache(self.root / "state" / "facts.json")
        self.assertEqual(self.sources(project(["UI"]), {}, cache=cache), EVERYTHING)
        self.asked.clear()
        self.assertEqual(linked.sources(self.proj, self.root, ["Kit"], cache=cache, run=self.never_run), EVERYTHING)

    def never_run(self, *a, **k):
        raise AssertionError("asked SwiftPM again")

    def fail_run(self, *a, **k):
        raise subprocess.SubprocessError("not now")

    def test_offline_with_nothing_kept(self):
        self.package("Kit", "UI")
        self.assertEqual(self.sources(project(["UI"]), {"Kit": manifest(target("UI"))}, offline=True), EVERYTHING)
        self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
