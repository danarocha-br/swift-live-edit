"""Plan 10 step 7 (7b): the private home folder's layout, the copy into it, and the store check wired into the copy.

Scratch homes only (rule 18): every store here is a throwaway file made by the test, never an app's.
"""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper.test_ownmodels import NOTE_COLUMNS, SAMPLE_SURVEY, make_store
from helper import datamode, ownmodels
from helper.config import DataSection
from helper.ledger import Ledger
from helper.paths import Paths
from helper.reasons import Refusal, models_unreadable

APP = "Ordinary"


def mode(p: Path) -> int:
    return stat.S_IMODE(os.lstat(p).st_mode)


class Home(unittest.TestCase):
    """A scratch home with the plugin's data inside it, as Claude Code keeps it (`~/.claude/plugins/data/…`)."""

    folder: str | None = "live-edit-stand-in-h"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.paths = Paths(home=base / "home", plugin_data=base / "home" / ".claude" / "plugins" / "data" / "live-edit")
        self.data = DataSection(none=False, folder=self.folder, file="default.store", redirect="home")
        self.real_dir = self.paths.app_home / "Library" / "Application Support"
        if self.folder:
            self.real_dir = self.real_dir / self.folder
        self.real_dir.mkdir(parents=True)

    def tearDown(self):
        for p in [*Path(self.tmp.name).rglob("*")]:  # an unreadable folder from a test must not stop the cleanup
            if p.is_dir() and not p.is_symlink():
                os.chmod(p, 0o700)
        self.tmp.cleanup()

    def store(self, entities=((1, "Note", 0),), tables=None) -> Path:
        return make_store(self.real_dir / "default.store", list(entities),
                          {"ZNOTE": NOTE_COLUMNS} if tables is None else tables)

    def copy(self, own=None, data=None):
        return datamode.ensure_copy(self.paths, data or self.data, APP, APP, own=own)


class LayoutTests(Home):
    def test_the_copy_goes_where_the_app_looks_inside_its_home(self):
        self.store()
        plan = self.copy()
        home = Path(plan["home"])
        self.assertEqual(home, self.paths.copies_for(APP, datamode.folder_key(self.data)))
        self.assertEqual(plan["key"], datamode.key_for(self.data), "the plan keeps the source key")
        file = home / "Library" / "Application Support" / self.folder / "default.store"
        self.assertTrue(file.is_file())
        self.assertEqual((plan["mode"], plan["made"], plan["folder"], plan["file"], plan["redirect"]),
                         ("copy", True, str(file.parent), "default.store", "home"))
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["Library", "copy.json"])
        self.assertEqual(json.loads((home / "copy.json").read_text())["file"], "default.store")

    def test_every_folder_is_0700_and_the_file_0600(self):
        self.store()
        home = Path(self.copy()["home"])
        for folder in (home, home / "Library", home / "Library" / "Application Support",
                       home / "Library" / "Application Support" / self.folder):
            self.assertEqual(mode(folder), 0o700, folder)
        self.assertEqual(mode(home / "Library" / "Application Support" / self.folder / "default.store"), 0o600)

    def test_the_home_is_in_the_ledger_so_uninstall_removes_it(self):
        self.store()
        home = Path(self.copy()["home"])
        self.assertTrue(Ledger(self.paths).live(home))
        from helper import uninstall
        u = uninstall.Uninstall(self.paths, "dev.live-edit.test-private-home", lambda: {"ok": True}, dry_run=True)
        u.run("delete")
        listed = [d["path"] for d in u.done]
        self.assertTrue(any(home == Path(p) or home.is_relative_to(p) for p in listed), listed)

    def test_a_second_start_reuses_the_home(self):
        self.store()
        first = self.copy()
        second = self.copy()
        self.assertEqual((second["mode"], second["made"], second["home"]), ("copy", False, first["home"]))
        self.assertEqual(first["copy"]["madeAt"], second["copy"]["madeAt"], "F7: a second start made a new copy")

    def test_the_real_folder_is_left_as_it_was(self):
        real = self.store()
        before = (real.read_bytes(), sorted(p.name for p in self.real_dir.iterdir()))
        self.copy()
        self.assertEqual((real.read_bytes(), sorted(p.name for p in self.real_dir.iterdir())), before)

    def test_refresh_swaps_the_file_inside_the_home(self):
        self.store()
        first = self.copy()
        file = Path(first["folder"]) / "default.store"
        Path(str(file) + "-wal").write_bytes(b"old wal")
        plan = datamode.refresh_copy(self.paths, self.data, APP, APP)
        self.assertTrue(plan["pending"])
        self.assertEqual((plan["folder"], plan["home"]), (first["folder"], first["home"]))
        datamode.swap_in(self.paths, plan)
        self.assertFalse(Path(str(file) + "-wal").exists())
        self.assertTrue(file.is_file())
        home = Path(first["home"])
        self.assertEqual(sorted(p.name for p in home.iterdir()), ["Library", "copy.json"])
        self.assertTrue(json.loads((home / "copy.json").read_text())["refreshed"])

    def test_two_apps_with_the_same_name_get_a_home_each(self):
        """The home's folder name carries the bundle id."""
        self.store()
        a = DataSection(none=False, folder=self.folder, file="default.store", redirect="home", bundle_id="dev.a.Notes")
        b = DataSection(none=False, folder=self.folder, file="default.store", redirect="home", bundle_id="dev.b.Notes")
        ha, hb = self.copy(data=a)["home"], self.copy(data=b)["home"]
        self.assertNotEqual(ha, hb)
        self.assertEqual(datamode.key_for(a), datamode.key_for(b), "the source key is the same: only the folder differs")

    def test_switching_to_the_home_keeps_the_redirect_entry_copy(self):
        """The two layouts have different folders, so neither is taken for a leftover."""
        self.store()
        plain = DataSection(none=False, folder=self.folder, file="default.store")
        old = Path(self.copy(data=plain)["folder"])
        (old / "default.store").write_bytes(b"edited in the preview")
        plan = self.copy()
        self.assertEqual(plan["made"], True)
        self.assertNotEqual(Path(plan["home"]), old)
        self.assertEqual((old / "default.store").read_bytes(), b"edited in the preview")
        self.assertEqual(Path(self.copy(data=plain)["folder"]), old, "back on the entry: its copy is reused")

    def test_apps_with_their_own_redirect_keep_the_old_layout(self):
        self.store()
        plain = DataSection(none=False, folder=self.folder, file="default.store")
        plan = self.copy(data=plain)
        self.assertNotIn("home", plan)
        self.assertEqual(plan["folder"], str(self.paths.copies_for(APP, datamode.key_for(plain))))


class NoFolderTests(Home):
    folder = None

    def test_a_store_with_no_folder_sits_in_the_homes_application_support(self):
        self.store()
        plan = self.copy()
        self.assertEqual(Path(plan["folder"]), Path(plan["home"]) / "Library" / "Application Support")
        self.assertTrue((Path(plan["folder"]) / "default.store").is_file())


class InsideHomeTests(Home):
    def test_the_private_home_is_inside_the_users_home(self):
        self.store()
        home = Path(self.copy()["home"]).resolve()
        self.assertTrue(home.is_relative_to(self.paths.home.resolve()))

    def test_the_product_paths_keep_it_inside_the_real_home(self):
        # Claude Code keeps a plugin's data in ~/.claude/plugins/data (the installed plugin's folder is there today).
        paths = Paths.default(Path.home() / ".claude" / "plugins" / "data" / "live-edit")
        datamode.inside_home(paths, paths.copies_for(APP, "0123456789ab"))

    def test_plugin_data_outside_the_home_is_refused_before_anything_is_copied(self):
        self.store()
        outside = Paths(home=self.paths.home, plugin_data=Path(self.tmp.name) / "elsewhere")
        with self.assertRaises(Refusal) as cm:
            datamode.ensure_copy(outside, self.data, APP, APP)
        self.assertEqual(cm.exception.id, "private-home-outside")
        sentence = cm.exception.reason.sentence  # S10-34, as the user answered it
        self.assertIn(f"InjectionNext only connects to an app whose home folder is inside yours (`{self.paths.home}`), and "
                      f"Claude Code keeps Swift Live Edit's data outside it. Ask Claude why Claude Code's plugin data folder is "
                      f"outside your home folder.", sentence)
        self.assertTrue(sentence.startswith("I can't run this app on a private home folder at `"), sentence)
        self.assertFalse((Path(self.tmp.name) / "elsewhere" / "copies").exists())

    def test_the_home_folder_itself_is_refused(self):
        with self.assertRaises(Refusal):
            datamode.inside_home(self.paths, self.paths.home)


class MissingAndUnreadableTests(Home):
    def test_a_missing_file_gives_an_empty_home(self):
        plan = self.copy()
        self.assertEqual(plan["mode"], "no-file")
        home = Path(plan["home"])
        self.assertTrue(home.name.endswith("-none"))
        self.assertEqual(Path(plan["folder"]), home / "Library" / "Application Support" / self.folder)
        self.assertEqual(list(Path(plan["folder"]).iterdir()), [])
        self.assertEqual(mode(Path(plan["folder"])), 0o700)
        self.assertEqual(datamode.data_line(plan, None, APP)["id"], "no-data-file")

    def test_a_source_the_helper_cant_read_ends_in_a_sentence_not_an_empty_home(self):
        self.store()
        os.chmod(self.real_dir, 0)
        try:
            with self.assertRaises(Refusal) as cm:
                self.copy()
        finally:
            os.chmod(self.real_dir, 0o755)
        self.assertEqual(cm.exception.id, "copy-unreadable")
        self.assertTrue(cm.exception.reason.sentence.endswith("."))
        app = self.paths.copies_app(APP)
        self.assertEqual([p.name for p in app.iterdir()] if app.exists() else [], [])


class StoreCheckTests(Home):
    """Results §7a's check, wired: a copy of the shared `default.store` that isn't the app's is thrown away."""

    folder = None

    def own(self, survey=SAMPLE_SURVEY):
        calls = []

        def models():
            calls.append(1)
            return ownmodels.app_models(survey)
        return models, calls

    def test_the_apps_own_store_is_kept(self):
        self.store()
        own, calls = self.own()
        plan = self.copy(own=own)
        self.assertEqual((plan["mode"], calls), ("copy", [1]))

    def test_another_apps_store_is_thrown_away_and_the_app_starts_empty(self):
        self.store(entities=[(1, "Folder", 0), (2, "Note", 0)],
                   tables={"ZFOLDER": ["Z_PK", "Z_ENT", "Z_OPT", "ZNAME"], "ZNOTE": NOTE_COLUMNS})
        own, _ = self.own()
        plan = self.copy(own=own)
        self.assertEqual(plan["mode"], "not-own")
        self.assertEqual((plan["notOwn"]["why"], plan["notOwn"]["foreign"]), ("foreign-models", ["Folder"]))
        self.assertEqual(plan["real"], str(self.real_dir / "default.store"))
        self.assertEqual(list(Path(plan["folder"]).iterdir()), [], "the empty home holds no data")
        self.assertTrue(Path(plan["home"]).name.endswith("-none"))
        self.assertFalse(self.paths.copies_for(APP, datamode.folder_key(self.data)).exists(), "the copy is gone")
        self.assertEqual([p.name for p in self.paths.copies_app(APP).iterdir()], [Path(plan["home"]).name])
        line = datamode.data_line(plan, None, APP)
        self.assertEqual(line["id"], "copy-not-own")
        self.assertIn("another app's data", line["text"])

    def test_a_thrown_away_copy_leaves_no_live_partial_in_the_ledger(self):
        self.store(entities=[(1, "Folder", 0)], tables={"ZFOLDER": ["Z_PK", "Z_ENT", "Z_OPT", "ZNAME"]})
        own, _ = self.own()
        self.copy(own=own)
        live = [e["path"] for e in Ledger(self.paths).entries() if ".partial-" in e["path"]
                and Ledger(self.paths).live(e["path"])]
        self.assertEqual(live, [])

    def test_an_app_with_no_models_keeps_its_copy(self):
        self.store()
        own, calls = self.own(survey={"models": [], "structs": []})
        self.assertEqual((self.copy(own=own)["mode"], calls), ("copy", [1]))

    def test_a_container_isnt_checked(self):
        data = DataSection(none=False, folder="Ordinary", file="default.store", redirect="home", base="container",
                           bundle_id="dev.live-edit.ordinary")
        real = self.paths.app_home / "Library" / "Containers" / "dev.live-edit.ordinary" / "Data" / "Library"
        make_store(real / "Application Support" / "Ordinary" / "default.store", [(1, "Folder", 0)],
                   {"ZFOLDER": ["Z_PK", "Z_ENT", "Z_OPT", "ZNAME"]})
        own, calls = self.own()
        plan = self.copy(own=own, data=data)
        self.assertEqual((plan["mode"], calls), ("copy", []))
        # Unsandboxed in its home, the copy sits in the plain Application Support there (G3).
        self.assertEqual(Path(plan["folder"]), Path(plan["home"]) / "Library" / "Application Support" / "Ordinary")

    def test_a_reused_copy_isnt_checked_again(self):
        self.store()
        own, calls = self.own()
        self.copy(own=own)
        self.copy(own=own)
        self.assertEqual(calls, [1])

    def test_a_refresh_to_another_apps_store_keeps_the_old_copy(self):
        real = self.store()
        own, _ = self.own()
        first = self.copy(own=own)
        kept = (Path(first["folder"]) / "default.store").read_bytes()
        real.unlink()
        self.store(entities=[(1, "Folder", 0)], tables={"ZFOLDER": ["Z_PK", "Z_ENT", "Z_OPT", "ZNAME"]})
        with self.assertRaises(Refusal) as cm:
            datamode.refresh_copy(self.paths, self.data, APP, APP, own=own)
        self.assertEqual((cm.exception.id, cm.exception.extra["reason"]), ("copy-kept-old", "copy-not-own"))
        sentence = cm.exception.reason.sentence
        self.assertIn("another app's data", sentence)
        self.assertIn("so I didn't use the new copy.", sentence)  # code review: not "starts with no data"
        self.assertNotIn("starts with no data", sentence)
        self.assertEqual((Path(first["folder"]) / "default.store").read_bytes(), kept)
        self.assertEqual([p.name for p in self.paths.copies_app(APP).iterdir()], [Path(first["home"]).name])

    def test_a_refresh_to_a_store_whose_columns_differ_names_them_for_claude_only(self):
        real = self.store()
        own, _ = self.own()
        self.copy(own=own)
        real.unlink()
        self.store(tables={"ZNOTE": [c for c in NOTE_COLUMNS if c != "ZPINNED"]})
        with self.assertRaises(Refusal) as cm:
            datamode.refresh_copy(self.paths, self.data, APP, APP, own=own)
        self.assertEqual((cm.exception.id, cm.exception.extra["reason"]), ("copy-kept-old", "copy-not-own"))
        self.assertIn(f"doesn't match {APP}'s models, so I didn't use the new copy.", cm.exception.sentence)  # S10-31, S10-37
        self.assertNotIn("ZPINNED", cm.exception.sentence)
        self.assertEqual(cm.exception.extra["detail"], "ZNOTE: ZPINNED missing")

    def unreadable(self):
        def models():
            raise models_unreadable(APP, "default.store", "the code reader couldn't run")
        return models

    def test_models_that_cant_be_read_stop_the_start_and_leave_no_copy(self):
        self.store()
        with self.assertRaises(Refusal) as cm:
            self.copy(own=self.unreadable())
        self.assertEqual(cm.exception.id, "models-unreadable")
        self.assertIn("I didn't start it", cm.exception.sentence)
        self.assertEqual(list(self.paths.copies_app(APP).iterdir()), [], "no partial, no copy")
        live = [e["path"] for e in Ledger(self.paths).entries() if ".partial-" in e["path"]
                and Ledger(self.paths).live(e["path"])]
        self.assertEqual(live, [])

    def test_models_that_cant_be_read_on_a_refresh_keep_the_old_copy(self):
        self.store()
        own, _ = self.own()
        first = self.copy(own=own)
        kept = (Path(first["folder"]) / "default.store").read_bytes()
        with self.assertRaises(Refusal) as cm:
            datamode.refresh_copy(self.paths, self.data, APP, APP, own=self.unreadable())
        self.assertEqual((cm.exception.id, cm.exception.extra["reason"]), ("copy-kept-old", "models-unreadable"))
        self.assertIn(f"Refresh failed: I couldn't read {APP}'s models from its code (the code reader couldn't run) to "
                      f"check `", cm.exception.sentence)  # S10-38: one "so", not two
        self.assertIn("`, so I didn't use the new copy. You're still on the copy made at ", cm.exception.sentence)
        self.assertNotIn("can't tell whether", cm.exception.sentence)
        self.assertNotIn("didn't start", cm.exception.sentence)
        self.assertEqual((Path(first["folder"]) / "default.store").read_bytes(), kept)
        self.assertEqual([p.name for p in self.paths.copies_app(APP).iterdir()], [Path(first["home"]).name])


if __name__ == "__main__":
    unittest.main()
