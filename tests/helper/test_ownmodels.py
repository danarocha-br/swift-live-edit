"""Slice 10 step 7a: whose data a copied store is (`helper/ownmodels.py`).

The stores are made here, in a scratch copies folder, with the tables SwiftData and Core Data were seen to make: the
sample app's (`data.sh`) and a scratch SwiftData store's. Nothing outside the scratch folder is
opened. `LIVE_EDIT_BUILD_SAMPLE=1` also builds a small program from the sample app's own `Note.swift`, lets SwiftData make
real stores with it in the scratch folder, and checks them against the generator's `survey`.
"""
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from helper import datamode, ownmodels

REPO = Path(__file__).resolve().parents[2]
GENERATOR = REPO / "plugins" / "live-edit" / "generator"

ROW = ["Z_PK", "Z_ENT", "Z_OPT"]
HISTORY_TABLES = {
    "ACHANGE": ROW + ["ZCHANGETYPE", "ZENTITY", "ZENTITYPK", "ZTRANSACTIONID", "ZCOLUMNS"],
    "ATRANSACTION": ROW + ["ZAUTHORTS", "ZBUNDLEIDTS", "ZCONTEXTNAMETS", "ZPROCESSIDTS", "ZTIMESTAMP", "ZAUTHOR",
                           "ZBUNDLEID", "ZCONTEXTNAME", "ZPROCESSID", "ZQUERYGEN"],
    "ATRANSACTIONSTRING": ROW + ["ZNAME"],
}
HISTORY_ENTITIES = [(16001, "CHANGE", 0), (16002, "TRANSACTION", 0), (16003, "TRANSACTIONSTRING", 0)]

# The sample app's model, as `survey` prints it.
NOTE = {"name": "Note", "file": "Ordinary/Note.swift", "line": 5, "superclass": None,
        "properties": [{"name": "title", "type": "String"}, {"name": "text", "type": "String"},
                       {"name": "created", "type": "Date"}, {"name": "pinned", "type": "Bool"}]}
SAMPLE_SURVEY = {"models": [NOTE], "structs": []}
NOTE_COLUMNS = ROW + ["ZPINNED", "ZCREATED", "ZTEXT", "ZTITLE"]

# The scratch store's model (`tests/fixtures/models/Probe.swift`), as `survey` prints it, and the tables SwiftData made.
PROBE_SURVEY = {
    "models": [
        {"name": "Folder", "superclass": None, "properties": [{"name": "name", "type": "String"},
                                                              {"name": "notes", "type": "[Note]"}]},
        {"name": "Tag", "superclass": None, "properties": [{"name": "label", "type": "String"},
                                                           {"name": "notes", "type": "[Note]"}]},
        {"name": "Note", "superclass": None, "properties": [
            {"name": "title", "type": "String"}, {"name": "body", "type": "String?"}, {"name": "created", "type": "Date"},
            {"name": "pinned", "type": "Bool"}, {"name": "folder", "type": "Folder?"}, {"name": "tags", "type": "[Tag]"},
            {"name": "words", "type": "[String]"}, {"name": "place", "type": "Place?"}, {"name": "kind", "type": "Kind"},
            {"name": "renamed", "type": "String"}, {"name": "blob", "type": "Data?"}, {"name": "spelledLong", "type": "String"},
            {"name": "watched", "type": "Int"}]},
    ],
    "structs": [{"name": "Place", "properties": [{"name": "lat", "type": "Double"}, {"name": "lon", "type": "Double"}]}],
}
PROBE_TABLES = {
    "ZFOLDER": ROW + ["ZNAME"],
    "ZNOTE": ROW + ["ZPINNED", "ZFOLDER", "ZCREATED", "ZLAT", "ZLON", "ZBODY", "ZWATCHED", "ZSPELLEDLONG", "ZKIND", "ZRENAMED",
                    "ZTITLE", "ZWORDS", "ZBLOB"],
    "ZTAG": ROW + ["ZLABEL"],
    "Z_2TAGS": ["Z_2NOTES", "Z_3TAGS"],
}
PROBE_ENTITIES = [(1, "Folder", 0), (2, "Note", 0), (3, "Tag", 0)]


def make_store(path: Path, entities, tables: dict, history: bool = True) -> Path:
    """A store with these entities in `Z_PRIMARYKEY` and these tables, plus the store's own tables (and SwiftData's
    history unless `history` is False, as in a Core Data store)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER PRIMARY KEY, Z_NAME VARCHAR, Z_SUPER INTEGER, Z_MAX INTEGER)")
    con.execute("CREATE TABLE Z_METADATA (Z_VERSION INTEGER PRIMARY KEY, Z_UUID VARCHAR(255), Z_PLIST BLOB)")
    con.execute("CREATE TABLE Z_MODELCACHE (Z_CONTENT BLOB)")
    rows = list(entities) + (HISTORY_ENTITIES if history else [])
    con.executemany("INSERT INTO Z_PRIMARYKEY VALUES (?, ?, ?, 0)", rows)
    for name, cols in {**tables, **(HISTORY_TABLES if history else {})}.items():
        con.execute(f"CREATE TABLE {name} ({', '.join(cols)})")
    con.commit()
    con.close()
    return path


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.copies = Path(self.tmp.name) / "copies"
        self.copies.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def sample_store(self, tables=None, entities=None, name="default.store", history=True):
        return make_store(self.copies / "Ordinary" / "key" / name, [(1, "Note", 0)] if entities is None else entities,
                          {"ZNOTE": NOTE_COLUMNS} if tables is None else tables, history)

    def check(self, db, survey=SAMPLE_SURVEY, core_data=()):
        return ownmodels.check(db, self.copies, ownmodels.app_models(survey, list(core_data)))


class SampleTests(Base):
    def test_the_same_models(self):
        v = self.check(self.sample_store())
        self.assertTrue(v.own, v)
        self.assertEqual(v.why, "same")

    def test_an_extra_foreign_model(self):
        db = self.sample_store(entities=[(1, "Item", 0), (2, "Note", 0)],
                               tables={"ZITEM": ROW + ["ZTIMESTAMP"], "ZNOTE": NOTE_COLUMNS})
        v = self.check(db)
        self.assertFalse(v.own)
        self.assertEqual((v.why, v.foreign), ("foreign-models", ["Item"]))

    def test_only_a_foreign_model(self):
        # Xcode's template: `Item` with `timestamp`. Another app's whole store.
        v = self.check(self.sample_store(entities=[(1, "Item", 0)], tables={"ZITEM": ROW + ["ZTIMESTAMP"]}))
        self.assertEqual((v.own, v.why, v.foreign), (False, "foreign-models", ["Item"]))

    def test_a_missing_column(self):
        v = self.check(self.sample_store(tables={"ZNOTE": [c for c in NOTE_COLUMNS if c != "ZPINNED"]}))
        self.assertEqual((v.own, v.why), (False, "columns-differ"))
        self.assertEqual(v.tables, {"ZNOTE": {"missing": ["ZPINNED"], "extra": []}})

    def test_an_extra_column(self):
        v = self.check(self.sample_store(tables={"ZNOTE": NOTE_COLUMNS + ["ZCOLOUR"]}))
        self.assertEqual((v.own, v.why), (False, "columns-differ"))
        self.assertEqual(v.tables, {"ZNOTE": {"missing": [], "extra": ["ZCOLOUR"]}})

    def test_a_table_that_no_model_makes(self):
        v = self.check(self.sample_store(tables={"ZNOTE": NOTE_COLUMNS, "ZOTHER": ROW + ["ZX"]}))
        self.assertEqual((v.own, v.why), (False, "columns-differ"))
        self.assertEqual(v.tables["ZOTHER"]["table"], "not the app's")

    def test_a_listed_model_with_no_table(self):
        v = self.check(self.sample_store(tables={}))
        self.assertEqual((v.own, v.why), (False, "columns-differ"))
        self.assertEqual(v.tables["ZNOTE"], {"missing": ["ZCREATED", "ZPINNED", "ZTEXT", "ZTITLE"], "extra": [],
                                             "table": "missing"})

    def test_a_model_of_the_app_missing_from_the_copy_is_fine(self):
        # The copy is older than a model the app added since: SwiftData adds its table on open. Only the copy's models
        # must be the app's.
        survey = {"models": [NOTE, {"name": "Folder", "superclass": None,
                                    "properties": [{"name": "name", "type": "String"}]}], "structs": []}
        self.assertTrue(self.check(self.sample_store(), survey).own)

    def test_history_is_swiftdatas_own(self):
        self.assertTrue(self.check(self.sample_store(history=True)).own)
        self.assertTrue(self.check(self.sample_store(name="b.store", history=False)).own)

    def test_a_model_called_change_is_still_a_model(self):
        # SwiftData's history entities are CHANGE, TRANSACTION, … from 16001; an app's `Change` is checked like any.
        v = self.check(self.sample_store(entities=[(1, "Note", 0), (2, "CHANGE", 0)],
                                         tables={"ZNOTE": NOTE_COLUMNS, "ZCHANGE": ROW + ["ZX"]}))
        self.assertEqual((v.why, v.foreign), ("foreign-models", ["CHANGE"]))

    def test_the_check_changes_nothing_in_the_copy(self):
        db = self.sample_store()
        before = hashlib.sha256(db.read_bytes()).hexdigest()
        self.check(db)
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before)
        self.assertEqual(sorted(p.name for p in db.parent.iterdir()), ["default.store"])


class NotAStoreTests(Base):
    def test_no_file(self):
        self.assertEqual(self.check(self.copies / "none" / "default.store").why, "no-store")

    def test_plain_sqlite(self):
        db = self.copies / "x" / "default.store"
        db.parent.mkdir()
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE notes (id INTEGER, title TEXT)")
        con.close()
        self.assertEqual((self.check(db).own, self.check(db).why), (False, "not-a-store"))

    def test_not_sqlite_at_all(self):
        db = self.copies / "x" / "default.store"
        db.parent.mkdir()
        db.write_bytes(b"not a database, just bytes" * 100)
        self.assertEqual(self.check(db).why, "not-a-store")

    def test_an_app_with_no_models(self):
        db = self.sample_store()
        self.assertEqual(self.check(db, {"models": [], "structs": []}).why, "no-app-models")
        self.assertEqual(ownmodels.check(db, self.copies, ownmodels.app_models(None)).why,
                         "no-app-models")

    def test_never_reads_outside_the_copies_folder(self):
        outside = make_store(Path(self.tmp.name) / "real" / "default.store", [(1, "Note", 0)], {"ZNOTE": NOTE_COLUMNS})
        with self.assertRaises(ownmodels.NotOurs):
            self.check(outside)
        link = self.copies / "link.store"
        link.symlink_to(outside)
        with self.assertRaises(ownmodels.NotOurs):
            self.check(link)
        with self.assertRaises(ownmodels.NotOurs):  # also when there's nothing there
            self.check(Path(self.tmp.name) / "real" / "gone.store")

    def test_a_store_that_cant_be_opened(self):
        db = self.sample_store()
        db.chmod(0)
        try:
            self.assertEqual(self.check(db).why, "not-a-store")
        finally:
            db.chmod(0o600)


class ColumnRuleTests(Base):
    def test_the_scratch_store_layout(self):
        # Composite flattened (ZLAT, ZLON), to-one a column, to-many none, a many-to-many join table, no transient.
        db = make_store(self.copies / "probe" / "probe.store", PROBE_ENTITIES, PROBE_TABLES)
        v = self.check(db, PROBE_SURVEY)
        self.assertTrue(v.own, v.as_json())

    def test_an_unflattened_struct_would_not_match(self):
        db = make_store(self.copies / "probe" / "probe.store", PROBE_ENTITIES,
                        {**PROBE_TABLES, "ZNOTE": [c for c in PROBE_TABLES["ZNOTE"] if c not in ("ZLAT", "ZLON")] + ["ZPLACE"]})
        v = self.check(db, PROBE_SURVEY)
        self.assertEqual(v.tables["ZNOTE"], {"missing": ["ZLAT", "ZLON"], "extra": ["ZPLACE"]})

    def test_types_as_written(self):
        survey = {"models": [
            {"name": "A", "properties": [{"name": "b", "type": "Optional<B>"}, {"name": "bs", "type": "Array<B>?"},
                                         {"name": "set", "type": "Set<B>"}, {"name": "count", "type": None},
                                         {"name": "geo", "type": "Geo.Point"}, {"name": "points", "type": "[Point]"}]},
            {"name": "B", "properties": []}],
            "structs": [{"name": "Point", "properties": [{"name": "x", "type": "Double"},
                                                         {"name": "inner", "type": "Inner"}]},
                        {"name": "Inner", "properties": [{"name": "depth", "type": "Int"}]}]}
        app = ownmodels.app_models(survey)
        # `[Point]` is one column (an array of structs isn't flattened); `Geo.Point` is, through `Inner` too.
        self.assertEqual(app.columns["A"], {"ZB", "ZCOUNT", "ZX", "ZDEPTH", "ZPOINTS"})

    def test_a_struct_that_names_itself_stops(self):
        survey = {"models": [{"name": "A", "properties": [{"name": "n", "type": "Node"}]}],
                  "structs": [{"name": "Node", "properties": [{"name": "label", "type": "String"},
                                                              {"name": "next", "type": "Node?"}]}]}
        self.assertEqual(ownmodels.app_models(survey).columns["A"], {"ZLABEL", "ZNEXT"})

    def test_a_sub_model_shares_its_roots_table(self):
        # [unverified on a real store: inheritance wasn't in the scratch store] Core Data's layout: one table per root.
        survey = {"models": [{"name": "Animal", "superclass": None, "properties": [{"name": "name", "type": "String"}]},
                             {"name": "Dog", "superclass": "Animal", "properties": [{"name": "breed", "type": "String"}]}],
                  "structs": []}
        db = make_store(self.copies / "pets" / "default.store", [(1, "Animal", 0), (2, "Dog", 1)],
                        {"ZANIMAL": ROW + ["ZNAME", "ZBREED"]})
        self.assertTrue(self.check(db, survey).own)


class CoreDataTests(Base):
    def setUp(self):
        super().setUp()
        self.app = Path(self.tmp.name) / "app"
        sample_app.make("core-data", self.app)

    def test_core_datas_ordinary_sqlite(self):
        models = ownmodels.model_files(self.app, ["Ordinary"])
        self.assertEqual([p.name for p in models], ["Ordinary.xcdatamodeld"])
        db = self.sample_store(name="Ordinary.sqlite", history=False)
        self.assertTrue(self.check(db, None, models).own)

    def test_core_data_with_a_foreign_entity(self):
        models = ownmodels.model_files(self.app, ["Ordinary"])
        db = self.sample_store(name="Ordinary.sqlite", history=False, entities=[(1, "Note", 0), (2, "Photo", 0)],
                               tables={"ZNOTE": NOTE_COLUMNS, "ZPHOTO": ROW + ["ZDATA"]})
        v = self.check(db, None, models)
        self.assertEqual((v.own, v.foreign), (False, ["Photo"]))

    def test_same_names_and_columns_cant_be_told_apart(self):
        # The SwiftData sample and its Core Data variant have the same `Note`: either store passes for either app.
        models = ownmodels.model_files(self.app, ["Ordinary"])
        self.assertTrue(self.check(self.sample_store(name="Ordinary.sqlite", history=False)).own)
        self.assertTrue(self.check(self.sample_store(), None, models).own)

    def test_the_current_version_is_read(self):
        bundle = self.app / "Ordinary" / "Ordinary.xcdatamodeld"
        (bundle / "Old.xcdatamodel").mkdir()
        (bundle / "Old.xcdatamodel" / "contents").write_text(
            '<model><entity name="Gone"><attribute name="x" attributeType="String"/></entity></model>')
        import plistlib
        (bundle / ".xccurrentversion").write_bytes(plistlib.dumps({"_XCCurrentVersionName": "Ordinary.xcdatamodel"}))
        self.assertEqual(set(ownmodels.from_core_data(bundle).columns), {"Note"})
        (bundle / ".xccurrentversion").unlink()
        with self.assertRaises(ownmodels.ModelUnreadable):  # two versions and no marker: none is guessed, and none skipped
            ownmodels.from_core_data(bundle)

    def test_transient_and_to_many_have_no_column(self):
        model = self.app / "M.xcdatamodel"
        model.mkdir()
        (model / "contents").write_text(
            '<model><entity name="A"><attribute name="kept" attributeType="String"/>'
            '<attribute name="temp" attributeType="String" transient="YES"/>'
            '<relationship name="owner" destinationEntity="B" toMany="NO"/>'
            '<relationship name="items" destinationEntity="B" toMany="YES"/></entity>'
            '<entity name="B"/></model>')
        self.assertEqual(ownmodels.from_core_data(model).columns, {"A": {"ZKEPT", "ZOWNER"}, "B": set()})

    def test_core_datas_own_columns_beside_a_to_one(self):
        # Seen in a scratch Core Data store (17 Dec 2026): `Note.folder` to `Folder`, which has a sub-entity
        # `SmartFolder` and an ordered `notes` inverse, gave `ZNOTE(…, ZFOLDER, Z1_FOLDER, Z_FOK_FOLDER, ZTITLE)`.
        model = self.app / "F.xcdatamodel"
        model.mkdir()
        (model / "contents").write_text(
            '<model><entity name="Folder"><attribute name="name" attributeType="String"/>'
            '<relationship name="notes" destinationEntity="Note" toMany="YES" ordered="YES"/></entity>'
            '<entity name="SmartFolder" parentEntity="Folder"><attribute name="query" attributeType="String"/></entity>'
            '<entity name="Note"><attribute name="title" attributeType="String"/>'
            '<relationship name="folder" destinationEntity="Folder" toMany="NO"/></entity></model>')
        tables = {"ZFOLDER": ROW + ["ZNAME", "ZQUERY"], "ZNOTE": ROW + ["ZFOLDER", "Z1_FOLDER", "Z_FOK_FOLDER", "ZTITLE"]}
        entities = [(1, "Folder", 0), (2, "SmartFolder", 1), (3, "Note", 0)]
        db = self.sample_store(name="F.sqlite", history=False, entities=entities, tables=tables)
        self.assertTrue(self.check(db, None, [model]).own)
        # Only beside a to-one column the app makes: on their own they are extra.
        tables["ZNOTE"] = ROW + ["ZTITLE", "ZFOLDER", "Z1_OWNER", "Z_FOK_OWNER"]
        db = self.sample_store(name="G.sqlite", history=False, entities=entities, tables=tables)
        v = self.check(db, None, [model])
        self.assertEqual((v.why, v.tables["ZNOTE"]["extra"]), ("columns-differ", ["Z1_OWNER", "Z_FOK_OWNER"]))

    def test_a_damaged_model_file_is_unreadable_not_empty(self):
        """Taken as "no model", it would skip the check and keep an unchecked copy."""
        model = self.app / "Bad.xcdatamodel"
        model.mkdir()
        (model / "contents").write_text("<model><entity name=")
        with self.assertRaises(ownmodels.ModelUnreadable):
            ownmodels.from_core_data(model)
        with self.assertRaises(ownmodels.ModelUnreadable):
            ownmodels.app_models({"models": [], "structs": []}, [model])


class DataLineTests(unittest.TestCase):
    def test_the_data_line_says_why(self):
        line = datamode.data_line({"mode": "not-own", "real": "~/Library/Application Support/default.store",
                                   "notOwn": {"own": False, "why": "foreign-models", "foreign": ["Item"]}},
                                  None, "Ordinary")
        self.assertEqual(line["id"], "copy-not-own")
        self.assertIn("another app's data too (Item)", line["text"])
        self.assertIn("Ordinary starts with no data", line["text"])
        self.assertNotIn("buttons", line)

    def test_each_reason_has_a_sentence(self):
        from helper.reasons import not_own_store
        for verdict in ({"why": "columns-differ", "tables": {"ZNOTE": {"missing": ["ZPINNED"], "extra": ["ZCOLOUR"]}}},
                        {"why": "columns-differ", "tables": {"ZOTHER": {"missing": [], "extra": ["ZX"],
                                                                        "table": "not the app's"}}},
                        {"why": "not-a-store"}, {"why": "no-app-models"}, {"why": "foreign-models", "foreign": ["A"]}):
            text = not_own_store("Ordinary", "default.store", verdict)
            self.assertIn("starts with no data", text, verdict)
            self.assertIn("`default.store`", text, verdict)
        self.assertNotIn("ZNOTE", not_own_store("Ordinary", "x", {"why": "columns-differ",
                                                                 "tables": {"ZNOTE": {"missing": ["ZPINNED"]}}}))

    def test_columns_that_differ_are_named_for_claude_not_in_the_sentence(self):
        # S10-31, as the user answered it: `ZNOTE` and `ZPINNED` aren't names the user wrote.
        verdict = {"own": False, "why": "columns-differ",
                   "tables": {"ZNOTE": {"missing": ["ZPINNED"], "extra": ["ZCOLOUR"]}, "ZOTHER": {"table": "not the app's"}}}
        line = datamode.data_line({"mode": "not-own", "real": "~/Library/Application Support/default.store",
                                   "notOwn": verdict}, None, "Ordinary")
        self.assertEqual(line["text"], "`~/Library/Application Support/default.store` doesn't match Ordinary's models, so "
                                       "Ordinary starts with no data. Your files aren't changed. It may be another app's "
                                       "data, or an older version of Ordinary's.")
        self.assertEqual(line["detail"], "ZNOTE: ZPINNED missing; ZCOLOUR not in Ordinary's code | ZOTHER: not the app's")
        other = datamode.data_line({"mode": "not-own", "real": "x", "notOwn": {"why": "not-a-store"}}, None, "Ordinary")
        self.assertNotIn("detail", other)


@unittest.skipUnless(os.environ.get("LIVE_EDIT_BUILD_SAMPLE") == "1", "builds a SwiftData program: LIVE_EDIT_BUILD_SAMPLE=1")
class RealStoreTests(Base):
    """SwiftData makes the stores itself, in the scratch folder, from the sample app's own `Note.swift` and the scratch
    model; the generator's `survey` reads the same files. Nothing is launched but the scratch program."""

    def survey(self, folder: Path) -> dict:
        subprocess.run(["swift", "build", "--product", "live-edit-gen", "--package-path", str(GENERATOR)], check=True,
                       capture_output=True)
        bin_path = subprocess.run(["swift", "build", "--show-bin-path", "--package-path", str(GENERATOR)], check=True,
                                  capture_output=True, text=True).stdout.strip()
        subprocess.run(["git", "init", "-q"], cwd=folder, check=True)  # `survey` reads the files git knows
        subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
        out = subprocess.run([f"{bin_path}/live-edit-gen", "survey", str(folder)], check=True, capture_output=True,
                             text=True).stdout
        return json.loads(out)

    def build(self, folder: Path, models: str, types: str) -> Path:
        (folder / "main.swift").write_text(
            "import Foundation\nimport SwiftData\n@main struct Probe { static func main() throws {\n"
            "  let url = URL(fileURLWithPath: CommandLine.arguments[1])\n"
            f"  let c = try ModelContainer(for: {types}, configurations: ModelConfiguration(url: url))\n"
            "  try ModelContext(c).save()\n} }\n")
        (folder / "Models.swift").write_text(models)
        exe = folder / "probe"
        # `-D DEBUG`, as Swift Live Edit's Debug copy: `@Model` leaves a property inside `#if` out even then.
        r = subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-D", "DEBUG", str(folder / "main.swift"),
                            str(folder / "Models.swift"), "-o", str(exe)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return exe

    def test_the_sample_apps_note_in_a_real_store(self):
        src = Path(self.tmp.name) / "sample"
        src.mkdir()
        note = (sample_app.SOURCE / "Ordinary" / "Note.swift").read_text()
        exe = self.build(src, note, "Note.self")
        db = self.copies / "Ordinary" / "key" / "default.store"
        db.parent.mkdir(parents=True)
        subprocess.run([str(exe), str(db)], check=True, capture_output=True, timeout=60)
        (src / "main.swift").unlink()  # the survey reads the models only, not the probe's own `@main`
        v = ownmodels.check(db, self.copies, ownmodels.app_models(self.survey(src)))
        self.assertTrue(v.own, v.as_json())

    def test_the_scratch_model_in_a_real_store(self):
        src = Path(self.tmp.name) / "probe"
        src.mkdir()
        body = (REPO / "tests" / "fixtures" / "models" / "Probe.swift").read_text()
        exe = self.build(src, body, "Note.self, Folder.self, Tag.self")
        db = self.copies / "Probe" / "key" / "probe.store"
        db.parent.mkdir(parents=True)
        subprocess.run([str(exe), str(db)], check=True, capture_output=True, timeout=60)
        (src / "main.swift").unlink()
        survey = self.survey(src)
        v = ownmodels.check(db, self.copies, ownmodels.app_models(survey))
        self.assertTrue(v.own, v.as_json())
        # And against the sample app's models, it's someone else's.
        other = ownmodels.check(db, self.copies, ownmodels.app_models(SAMPLE_SURVEY))
        self.assertEqual((other.own, other.foreign), (False, ["Folder", "Tag"]))


if __name__ == "__main__":
    unittest.main()
