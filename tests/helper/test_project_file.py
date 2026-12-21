"""The project file is read the same however it is indented. An object ends at its own `}`, not at a `}` with the
tabs Xcode writes."""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper.test_container import PBX as CLASSIC
from helper import build, buildsettings, config

# A synchronized folder with braces of its own (`explicitFileTypes`, a comment), a test folder, the app and test targets.
SYNCED = """// !$*UTF8*$!
{
	objects = {
		AA0000000000000000000001 /* App {main} */ = {
			isa = PBXFileSystemSynchronizedRootGroup;
			explicitFileTypes = {
				"Notes.txt" = text;
			};
			explicitFolders = (
			);
			path = App;
			sourceTree = "<group>";
		};
		AA0000000000000000000002 /* AppTests */ = {
			isa = PBXFileSystemSynchronizedRootGroup;
			path = AppTests;
			sourceTree = "<group>";
		};
		AA0000000000000000000003 /* App */ = {
			isa = PBXNativeTarget;
			buildRules = (
			);
			name = "My App";
			productType = "com.apple.product-type.application";
		};
		AA0000000000000000000004 /* AppTests */ = {
			isa = PBXNativeTarget;
			name = AppTests;
			productType = "com.apple.product-type.bundle.unit-test";
		};
		AA0000000000000000000005 /* XCLocalSwiftPackageReference "Core" */ = {
			isa = XCLocalSwiftPackageReference;
			relativePath = Core;
		};
	};
}
"""

GROUPED = """// !$*UTF8*$!
{
	objects = {
		BB0000000000000000000001 /* Debug.xcconfig */ = {isa = PBXFileReference; path = Debug.xcconfig; sourceTree = "<group>"; };
		BB0000000000000000000002 /* Config */ = {
			isa = PBXGroup;
			children = (
				BB0000000000000000000001 /* Debug.xcconfig */,
			);
			path = Config;
			sourceTree = "<group>";
		};
		BB0000000000000000000003 /* Sources */ = {
			isa = PBXGroup;
			children = (
			);
			path = Sources;
			sourceTree = "<group>";
		};
	};
}
"""


def _indent(pbx: str, unit) -> str:
    """Each line's leading tabs as `unit(line number, how many)`."""
    lines = pbx.split("\n")
    return "\n".join(unit(n, len(x) - len(x.lstrip("\t"))) + x.lstrip("\t") for n, x in enumerate(lines))


def _closers_deeper(pbx: str) -> str:
    """Only the objects' closing braces move, so reading to a tab-indented `};` runs into the next object."""
    return re.sub(r"(?m)^\t\t\};$", "\t\t\t};", pbx)


INDENTS = {
    "spaces": lambda pbx: _indent(pbx, lambda n, tabs: "    " * tabs),
    "two spaces": lambda pbx: _indent(pbx, lambda n, tabs: "  " * tabs),
    "mixed": lambda pbx: _indent(pbx, lambda n, tabs: ("\t" if n % 2 else "    ") * tabs),
    "none": lambda pbx: _indent(pbx, lambda n, tabs: ""),
    "closing braces deeper": _closers_deeper,
    "braces on the next line": lambda pbx: re.sub(r"(?m)^(\t*)(.*) = \{$", r"\1\2 =\n\1{", pbx),
    "line comments with a brace": lambda pbx: re.sub(r"(?m)^(\t*)(?=(?:name|path|productType|buildPhases|files) = )", r"\1// was here } and {\n\1", pbx),
}


def _words(text: str) -> list[str]:
    return re.sub(r"(?m)^\s*//.*$", "", text).split()


class Scratch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, pbx: str, project: str = "App.xcodeproj") -> Path:
        (self.root / project).mkdir(exist_ok=True)
        path = self.root / project / "project.pbxproj"
        path.write_text(pbx)
        return path


class Layout(Scratch):
    def layout(self, pbx: str):
        self.write(pbx)
        return config.project_layout(config.Config(root=self.root, schema=1, entry_points=[],
                                                   data=config.DataSection(none=True)))

    def test_the_same_folders_packages_and_apps_at_any_indentation(self):
        for name, change in {"tabs": lambda p: p, **INDENTS}.items():
            with self.subTest(name):
                got = self.layout(change(SYNCED))
                self.assertEqual((got.folders, got.packages, got.app_names, got.classic),
                                 (["App"], ["Core"], ["My App"], False))


class CopyProject(Scratch):
    """What a setup writes into the copy's project (`build`) reads it the same way."""

    def marked(self, pbx: str) -> str:
        path = self.write(pbx, "Maccy.xcodeproj")
        self.assertEqual(build.mark_interposable(self.root, "Maccy.xcodeproj", "Maccy"), {"interposable": "added"})
        self.assertEqual(build.mark_interposable(self.root, "Maccy.xcodeproj", "Maccy"), {"interposable": "already"})
        return path.read_text()

    def test_interposable_is_added_the_same_at_any_indentation(self):
        base = CLASSIC.replace("@@ID@@", "org.p0deje.Maccy")
        one = base.replace("PRODUCT_BUNDLE_IDENTIFIER", 'OTHER_LDFLAGS = "-ObjC";\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER', 1)
        listed = base.replace("PRODUCT_BUNDLE_IDENTIFIER",
                              'OTHER_LDFLAGS = (\n\t\t\t\t\t"-ObjC",\n\t\t\t\t);\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER', 1)
        for kind, pbx in {"no flags": base, "one flag": one, "a list": listed}.items():
            tabs = _words(self.marked(pbx))
            for name, change in INDENTS.items():
                with self.subTest(kind=kind, indent=name):
                    out = self.marked(change(pbx))
                    self.assertEqual(_words(out), tabs)
                    self.assertEqual(out.count("OTHER_LDFLAGS"), 1)

    def test_the_runtimes_files_are_added_the_same_at_any_indentation(self):
        marks = "".join(f"/* End {k} section */\n" for k in ("PBXBuildFile", "PBXFileReference", "PBXGroup"))
        base = """{
	objects = {
		CC0000000000000000000001 = {
			isa = PBXGroup;
			children = (
			);
		};
		CC0000000000000000000002 /* Sources */ = {
			isa = PBXSourcesBuildPhase;
			files = (
			);
		};
		CC0000000000000000000003 /* Maccy */ = {
			isa = PBXNativeTarget;
			buildPhases = (
				CC0000000000000000000002 /* Sources */,
			);
			name = Maccy;
			productType = "com.apple.product-type.application";
		};
""" + marks + """	};
	mainGroup = CC0000000000000000000001;
}
"""
        (self.root / "Maccy/Runtime").mkdir(parents=True)
        (self.root / "Maccy/Runtime/A.swift").write_text("")

        def added(pbx: str) -> list[str]:
            path = self.write(pbx, "Maccy.xcodeproj")
            out = build.add_runtime_to_project(self.root, "Maccy.xcodeproj", "Maccy", "Maccy/Runtime")
            self.assertEqual(out["added"], 1)
            return _words(path.read_text())

        tabs = added(base)
        for name, change in INDENTS.items():
            with self.subTest(name):
                self.assertEqual(added(change(base)), tabs)


class Braces(unittest.TestCase):
    def test_two_slashes_inside_an_unquoted_value_are_not_a_comment(self):
        pbx = "path = a//b; }"
        self.assertEqual(buildsettings.closing_brace(pbx, 0), len(pbx) - 1)

    def test_groups_that_hold_each_other_dont_hang(self):
        loop = GROUPED.replace("BB0000000000000000000001 /* Debug.xcconfig */,",
                               "BB0000000000000000000001 /* Debug.xcconfig */,\n\t\t\t\tBB0000000000000000000002,")
        buildsettings.named_configs(loop, Path("/p"))


class ConfigFiles(unittest.TestCase):
    def test_an_xcconfig_is_followed_through_its_group_at_any_indentation(self):
        for name, change in {"tabs": lambda p: p, **INDENTS}.items():
            with self.subTest(name):
                self.assertEqual(buildsettings.named_configs(change(GROUPED), Path("/p")), [Path("/p/Config/Debug.xcconfig")])


if __name__ == "__main__":
    unittest.main()
