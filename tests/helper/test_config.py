import json
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import config as C
from helper.reasons import Refusal

GOOD = {
    "schema": 1,
    "entryPoints": [
        {"template": "reload-start", "file": "app/Panel.swift", "anchor": "let host = NSHostingView("},
        {"template": "dataRedirect", "file": "app/DatabaseFile.swift", "anchor": "var url: URL {",
         "args": {"case": "real", "fileName": "rawValue"}},
    ],
    "data": {"folder": "Tidepool", "file": "tidepool.sqlite", "lock": "tidepool.lock", "backups": "Backups"},
    "copy": {"extra": ["app/config/Local.xcconfig"]},
}


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "app/config").mkdir(parents=True)
        (self.root / "app/config/Local.xcconfig").write_text("X = 1\n")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, doc) -> None:
        text = doc if isinstance(doc, str) else json.dumps(doc, indent=2)
        (self.root / "live-edit.json").write_text(text)

    def refusal(self, doc) -> Refusal:
        self.write(doc)
        with self.assertRaises(Refusal) as ctx:
            C.read(self.root)
        return ctx.exception

    def test_good_config_reads(self):
        self.write(GOOD)
        c = C.read(self.root)
        self.assertEqual(c.data.folder, "Tidepool")
        self.assertEqual(c.copy_extra, ["app/config/Local.xcconfig"])
        self.assertEqual(c.data.real_folder(Path("/Users/x")), Path("/Users/x/Library/Application Support/Tidepool"))

    def test_no_file(self):
        with self.assertRaises(Refusal) as ctx:
            C.read(self.root)
        self.assertEqual(ctx.exception.id, "config-missing")
        self.assertEqual(ctx.exception.sentence, "No config file for this app. Ask Claude to write one.")

    def test_unknown_key_refused_with_its_line(self):
        doc = dict(GOOD, tokenTypes=["x"])
        r = self.refusal(doc)
        self.assertEqual(r.id, "config-bad")
        line = json.dumps(doc, indent=2).split("\n").index('  "tokenTypes": [') + 1
        self.assertEqual(r.sentence, f"`live-edit.json` line {line}: unknown entry `tokenTypes`")

    def test_unknown_data_key_refused(self):
        r = self.refusal(dict(GOOD, data=dict(GOOD["data"], realData=True)))
        self.assertIn("unknown entry `data.realData`", r.sentence)

    def test_missing_data_refused(self):
        doc = {k: v for k, v in GOOD.items() if k != "data"}
        r = self.refusal(doc)
        self.assertEqual(r.id, "data-missing")
        self.assertEqual(
            r.sentence,
            "No `data` section in `live-edit.json`. Say where this app keeps its data, or that it keeps none. "
            "Ask Claude to add it.")

    def test_data_folder_dotdot_refused(self):
        r = self.refusal(dict(GOOD, data=dict(GOOD["data"], folder="../x")))
        self.assertEqual(r.id, "data-bad-name")
        self.assertEqual(r.sentence, "`data.folder` `../x` isn't a plain folder name.")

    def test_data_file_with_slash_refused(self):
        r = self.refusal(dict(GOOD, data=dict(GOOD["data"], file="a/b.sqlite")))
        self.assertEqual(r.sentence, "`data.file` `a/b.sqlite` isn't a plain file name.")

    def test_data_base_refused(self):
        r = self.refusal(dict(GOOD, data=dict(GOOD["data"], base="home")))
        self.assertEqual(r.id, "data-bad-base")
        self.assertEqual(r.sentence, "`data.base` `home` isn't one I know. It must be `applicationSupport` or `container`.")

    def test_missing_redirect_refused(self):
        doc = dict(GOOD, entryPoints=GOOD["entryPoints"][:1])
        r = self.refusal(doc)
        self.assertEqual(r.id, "redirect-missing")
        self.assertEqual(
            r.sentence,
            "No `dataRedirect` entry in `entryPoints`, so I can't keep this run off your real data. Ask Claude to add it.")

    def test_data_none_needs_no_redirect_but_is_contradicted_by_grdb(self):
        doc = dict(GOOD, data="none", entryPoints=GOOD["entryPoints"][:1])
        self.write(doc)
        c = C.read(self.root)
        self.assertTrue(c.data.none)
        (self.root / "Store.swift").write_text("import GRDB\n")
        with self.assertRaises(Refusal) as ctx:
            C.check_none_contradicted(c, ["Store.swift"])
        self.assertEqual(ctx.exception.id, "data-none-contradicted")

    def test_every_way_to_import_a_data_library_counts(self):
        for line, name in (("import SwiftData", "SwiftData"), ("@preconcurrency import GRDB", "GRDB"),
                           ("private import SwiftData", "SwiftData"), ("internal import CoreData", "CoreData"),
                           ("import struct GRDB.Row", "GRDB"), ("@_spi(Extra) public import GRDB", "GRDB"),
                           ("@preconcurrency\nimport SQLite3", "SQLite3"), ("import Foundation; import SQLite", "SQLite"),
                           ("/* the store */ import GRDB", "GRDB"), ("import /* the store */ GRDB", "GRDB"),
                           ('let a = "x"; import GRDB', "GRDB"), ("/* a /* b */ c */\nimport GRDB", "GRDB"),
                           ('let a = "/*"\nimport GRDB\nlet b = "*/"', "GRDB"),
                           ('// an odd """\nimport GRDB\n// another """', "GRDB"),
                           ('let r = #/"/#\nimport GRDB', "GRDB"),
                           ('let q = #"""#\nimport GRDB\nlet p = #"""#', "GRDB"),
                           # never closed, so not a comment or a string we can trust: what follows still counts
                           ("/* open\nimport GRDB", "GRDB"), ('let a = """\nimport GRDB', "GRDB")):
            with self.subTest(line):
                self.assertEqual(C.data_import(f"import SwiftUI\n{line}\n"), name)

    def test_what_only_mentions_a_data_library_does_not_count(self):
        for line in ("// import GRDB", "import GRDBQueryUI", "import MyCoreData", "let important = SwiftData.self",
                     "// Foundation; import GRDB", 'let s = "; import GRDB"', "#if canImport(SwiftData)",
                     "/*\nimport SwiftData\n*/", "/* a\n/* b */\nimport GRDB\n*/", "/**\n import GRDB\n */",
                     'let s = """\nimport GRDB\n"""', 'let s = #"""\nimport GRDB\n"""\nimport GRDB\n"""#',
                     'let s = """\n\\"""\nimport GRDB\n"""'):
            with self.subTest(line):
                self.assertIsNone(C.data_import(f"import SwiftUI\n{line}\n"))

    def test_no_entry_points_is_a_refusal(self):
        r = self.refusal(dict(GOOD, entryPoints=[]))
        self.assertEqual(r.id, "config-missing")

    def test_paths_must_stay_inside_the_clone(self):
        for bad in ("../outside.xcconfig", "/etc/hosts", "~/x"):
            r = self.refusal(dict(GOOD, copy={"extra": [bad]}))
            self.assertEqual(r.id, "config-bad", bad)
        (self.root / "link").symlink_to("/tmp")
        r = self.refusal(dict(GOOD, copy={"extra": ["link/x"]}))
        self.assertIn("isn't a path inside this folder", r.sentence)

    def test_missing_copy_extra_refused_by_name(self):
        r = self.refusal(dict(GOOD, copy={"extra": ["app/config/Other.xcconfig"]}))
        self.assertEqual(r.sentence, "`app/config/Other.xcconfig` is listed in `copy.extra` but isn't in this folder.")

    def test_args_must_be_identifiers_and_template_known(self):
        ep = dict(GOOD["entryPoints"][1], args={"case": "real; exit(0)", "fileName": "rawValue"})
        r = self.refusal(dict(GOOD, entryPoints=[ep]))
        self.assertIn("must be a plain name", r.sentence)
        ep = dict(GOOD["entryPoints"][0], template="runScript")
        r = self.refusal(dict(GOOD, entryPoints=[ep, GOOD["entryPoints"][1]]))
        self.assertIn("isn't an entry-point template I know", r.sentence)

    def test_schema_and_json_errors(self):
        r = self.refusal(dict(GOOD, schema=2))
        self.assertIn("this plugin reads schema 1", r.sentence)
        r = self.refusal('{"schema": 1,\n "data": }')
        self.assertTrue(r.sentence.startswith("`live-edit.json` line 2:"), r.sentence)


    # Plan 5 step 8 (T11): `components` and `tokens` (spec 3b.1, 9.10 rule 1).
    def test_components_and_tokens_accepted(self):
        (self.root / "packages/ds").mkdir(parents=True)
        (self.root / "packages/ds/Tokens.swift").write_text("enum Space {}\n")
        self.write({**GOOD, "components": ["DesignSystem", "app/ui"],
                    "tokens": [{"type": "Space", "file": "packages/ds/Tokens.swift", "family": "spacing"}]})
        (self.root / "app/ui").mkdir(parents=True)
        c = C.read(self.root)
        self.assertEqual(c.components, ["DesignSystem", "app/ui"])
        self.assertEqual(c.tokens, [{"type": "Space", "file": "packages/ds/Tokens.swift", "family": "spacing"}])
        self.write(GOOD)
        self.assertIsNone(C.read(self.root).components)

    def test_bad_components_refused_by_name(self):
        for bad, word in ((["../Other"], "`../Other`"), (["/abs/ui"], "`/abs/ui`"), ([3], "`3`"),
                          (["Design System!"], "`Design System!`"), (["x"] * 51, "more than 50")):
            r = self.refusal({**GOOD, "components": bad})
            self.assertEqual(r.id, "config-bad")
            self.assertIn(word, r.sentence)
        self.assertIn("must be a list", self.refusal({**GOOD, "components": "DesignSystem"}).sentence)

    def test_bad_tokens_refused_by_name(self):
        (self.root / "T.swift").write_text("enum Space {}\n")
        cases = (([{"type": "Space"}], "each `tokens` entry"), ([{"type": "Sp ace", "file": "T.swift"}], "`Sp ace`"),
                 ([{"type": "Space", "file": "../T.swift"}], "`../T.swift`"),
                 ([{"type": "Space", "file": "Missing.swift"}], "`Missing.swift`"),
                 ([{"type": "Space", "file": "T.swift", "family": "padding"}], "`padding`"),
                 ([{"type": "Space", "file": "T.swift", "extra": 1}], "each `tokens` entry"))
        for bad, word in cases:
            r = self.refusal({**GOOD, "tokens": bad})
            self.assertIn(word, r.sentence, bad)

    # Plan 8 step 16 (#20, rule 49): the per-app `"pictures"` setting for the In the app tile.
    # Plan 8 step 20: the tile's pictures cost too much on Tidepool (step 19), so with no key they are off.
    def test_pictures_is_read_and_off_when_absent(self):
        self.write(GOOD)
        self.assertIs(C.read(self.root).pictures, False)
        self.write({**GOOD, "pictures": False})
        self.assertIs(C.read(self.root).pictures, False)
        self.write({**GOOD, "pictures": True})
        self.assertIs(C.read(self.root).pictures, True)

    def test_pictures_must_be_true_or_false(self):
        for bad in ("false", 0, 1, None, [], {}):
            r = self.refusal({**GOOD, "pictures": bad})
            self.assertEqual(r.id, "config-bad", bad)
            self.assertIn("`pictures` must be true or false", r.sentence)

if __name__ == "__main__":
    unittest.main()


class SliceThreeConfigTests(ConfigTests):
    """C1 and C2 (spec 10.4) in full: every bad form of a name, and switch-like keys refused as unknown."""

    def test_C1_every_bad_form_is_refused(self):
        bad = ["..", "a/b", "~x", ".hidden", "$HOME", "${X}", "a" * 65, "a\\b", " lead", "trail "]
        for key in ("folder", "file"):
            for v in bad:
                r = self.refusal(dict(GOOD, data=dict(GOOD["data"], **{key: v})))
                self.assertEqual(r.id, "data-bad-name", (key, v))
        for v in ("..", "home", "~", "$HOME", "applicationSupport/x"):
            self.assertEqual(self.refusal(dict(GOOD, data=dict(GOOD["data"], base=v))).id, "data-bad-base", v)
        self.write(dict(GOOD, data=dict(GOOD["data"], folder="a" * 64)))
        C.read(self.root)  # 64 is the limit [guess, 3b.2]

    def test_C2_switch_like_keys_are_unknown(self):
        for k in ("realData", "useReal", "real", "fixture", "mode"):
            r = self.refusal(dict(GOOD, data=dict(GOOD["data"], **{k: True})))
            self.assertEqual(r.id, "config-bad", k)
            self.assertIn(f"`data.{k}`", r.sentence)
        r = self.refusal(dict(GOOD, realData=True))
        self.assertIn("unknown entry `realData`", r.sentence)
