"""Slice 3 step 1 (and later steps): folders, keys and the ledger for copies and safety copies. Scratch home only (rule 18)."""
import os
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import datamode
from helper.ledger import Ledger
from helper.paths import Paths, clone_id, source_key


def mode(p: Path) -> int:
    return stat.S_IMODE(os.lstat(p).st_mode)


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.paths = Paths(home=self.base / "home", plugin_data=self.base / "pdata")

    def tearDown(self):
        self.tmp.cleanup()


class FolderTests(Scratch):
    def test_copies_and_safety_folders_are_0700_and_recorded_first(self):
        led = Ledger(self.paths)
        seen: list[tuple[str, bool]] = []
        orig = led.record

        def spy(kind, path, note=None):
            seen.append((os.fspath(path), os.path.exists(path)))
            return orig(kind, path, note)

        led.record = spy
        app = datamode.ensure_copy_folders(self.paths, "StandIn", led)
        key = source_key("applicationSupport", "live-edit-stand-in-s3", "notes.sqlite")
        work = datamode.make_dir(self.paths, self.paths.copies_for("StandIn", key), ledger=led)
        safety = datamode.ensure_safety_folder(self.paths, "abcdef012345", key, led)
        for p in (self.paths.copies, app, work, self.paths.apps_dir("abcdef012345"),
                  self.paths.safety_root("abcdef012345"), safety):
            self.assertEqual(mode(p), 0o700, p)
            self.assertIn(str(p), [s for s, _ in seen], f"{p} has no ledger line")
        self.assertTrue(all(not existed for _, existed in seen), "a folder existed before its ledger line")
        # The safety folder is in the scratch home, never the real one.
        self.assertTrue(str(safety).startswith(str(self.base)))

    def test_private_file_is_0600_and_atomic(self):
        datamode.ensure_copy_folders(self.paths, "StandIn")
        target = self.paths.copies_app("StandIn") / "copy.json"
        datamode.write_private(self.paths, target, '{"a": 1}')
        self.assertEqual(mode(target), 0o600)
        self.assertEqual(target.read_text(), '{"a": 1}')
        datamode.write_private(self.paths, target, '{"a": 2}')
        self.assertEqual(target.read_text(), '{"a": 2}')
        self.assertEqual([p.name for p in target.parent.iterdir()], ["copy.json"])
        self.assertTrue(Ledger(self.paths).has(target))

    def test_wider_copies_mode_is_set_back_and_logged(self):
        datamode.ensure_copy_folders(self.paths, "StandIn")
        os.chmod(self.paths.copies, 0o755)
        out = datamode.check_copies_mode(self.paths)
        self.assertEqual(out, {"reset": "0o755"})
        self.assertEqual(mode(self.paths.copies), 0o700)
        self.assertIn("copies-mode-reset", (self.paths.state / "datamode.jsonl").read_text())

    def test_partial_sweep_by_age(self):
        app = datamode.ensure_copy_folders(self.paths, "StandIn")
        now = time.time()
        old = app / ".partial-aaaaaaaaaaaa-20261111-000000"
        young = app / ".partial-aaaaaaaaaaaa-20261111-000100"
        for p, age in ((old, 11 * 60), (young, 9 * 60)):
            p.mkdir(mode=0o700)
            (p / "db.sqlite").write_bytes(b"x")
            for q in (p / "db.sqlite", p):
                os.utime(q, (now - age, now - age))
        working = app / "aaaaaaaaaaaa"
        working.mkdir()
        os.utime(working, (now - 3600, now - 3600))
        out = datamode.sweep_partials(self.paths, now=now)
        self.assertEqual(out["swept"], [str(old)])
        self.assertEqual(out["kept"], [str(young)])
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())
        self.assertTrue(working.exists(), "the sweep touched a working copy")

    def test_partial_with_a_fresh_file_is_kept(self):
        app = datamode.ensure_copy_folders(self.paths, "StandIn")
        now = time.time()
        p = app / ".partial-bbbbbbbbbbbb-20261111-000000"
        p.mkdir()
        os.utime(p, (now - 3600, now - 3600))
        (p / "db.sqlite-wal").write_bytes(b"x")  # written just now
        self.assertEqual(datamode.sweep_partials(self.paths, now=now)["kept"], [str(p)])

    def _aged(self, p: Path, now: float, age: float) -> Path:
        for q in [*p.rglob("*"), p]:
            os.utime(q, (now - age, now - age), follow_symlinks=False)
        return p

    def test_safety_partial_sweep_by_age(self):
        # 3b.3: the sweep covers the safety folder too, by the same 10-minute rule.
        folder = datamode.ensure_safety_folder(self.paths, "abcdef012345", "aaaaaaaaaaaa")
        now = time.time()
        old, young = folder / ".partial-20261111-000000-1", folder / ".partial-20261111-000100-2"
        for p in (old, young):
            p.mkdir(mode=0o700)
            (p / "StandIn.sqlite").write_bytes(b"real rows")
        self._aged(old, now, 11 * 60)
        self._aged(young, now, 9 * 60)
        out = datamode.sweep_partials(self.paths, now=now)
        self.assertEqual(out["swept"], [str(old)])
        self.assertEqual(out["kept"], [str(young)])
        self.assertFalse(old.exists())
        self.assertTrue(young.exists())
        self.assertIn("partial-sweep", (self.paths.state / "datamode.jsonl").read_text())

    def test_safety_partial_with_a_fresh_file_is_kept(self):
        folder = datamode.ensure_safety_folder(self.paths, "abcdef012345", "aaaaaaaaaaaa")
        now = time.time()
        p = folder / ".partial-20261111-000000-1"
        p.mkdir()
        os.utime(p, (now - 3600, now - 3600))
        (p / "StandIn.sqlite").write_bytes(b"x")  # written just now
        self.assertEqual(datamode.sweep_partials(self.paths, now=now), {"swept": [], "kept": [str(p)]})
        self.assertTrue(p.exists())

    def test_sweep_never_touches_finished_safety_copies(self):
        folder = datamode.ensure_safety_folder(self.paths, "abcdef012345", "aaaaaaaaaaaa")
        now = time.time()
        finished = [folder / "20261101-090000.sqlite", folder / "20261101-090000.json"]
        for f in finished:
            f.write_bytes(b"x")
            os.utime(f, (now - 30 * 86400, now - 30 * 86400))
        stray = folder / "notes"  # any other folder in the safety folder is not a partial
        stray.mkdir()
        self._aged(stray, now, 30 * 86400)
        partial = folder / ".partial-20261111-000000-1"
        partial.mkdir()
        self._aged(partial, now, 11 * 60)
        out = datamode.sweep_partials(self.paths, now=now)
        self.assertEqual(out, {"swept": [str(partial)], "kept": []})
        for f in [*finished, stray]:
            self.assertTrue(f.exists(), f"the sweep touched {f.name}")

    def test_sweep_covers_both_folders_and_follows_no_symlink(self):
        app = datamode.ensure_copy_folders(self.paths, "StandIn")
        safety = datamode.ensure_safety_folder(self.paths, "abcdef012345", "aaaaaaaaaaaa")
        now = time.time()
        copies_partial, safety_partial = app / ".partial-aaaaaaaaaaaa-20261111-000000", safety / ".partial-20261111-000000-1"
        for p in (copies_partial, safety_partial):
            p.mkdir()
            self._aged(p, now, 11 * 60)
        # A clone folder whose `safety` is a link elsewhere: the sweep must not reach through it.
        outside = self.base / "outside" / "kkkkkkkkkkkk"
        outside_partial = outside / ".partial-20261111-000000-9"
        outside_partial.mkdir(parents=True)
        self._aged(outside_partial, now, 11 * 60)
        linked = self.paths.apps_dir("bbbbbbbbbbbb")
        linked.mkdir(parents=True)
        (linked / "safety").symlink_to(outside.parent)
        out = datamode.sweep_partials(self.paths, now=now)
        self.assertEqual(sorted(out["swept"]), sorted([str(copies_partial), str(safety_partial)]))
        self.assertTrue(outside_partial.exists(), "the sweep followed a symlinked safety folder")


class KeyTests(Scratch):
    def git(self, *a, cwd=None):
        subprocess.run(["/usr/bin/git", *a], cwd=cwd, check=True, capture_output=True)

    def test_clone_id_shared_by_worktrees_of_one_clone(self):
        a = self.base / "clone-a"
        b = self.base / "clone-b"
        for c in (a, b):
            c.mkdir()
            self.git("init", "-q", "-b", "main", cwd=c)
            self.git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "x", cwd=c)
        wt = self.base / "a-wt"
        self.git("worktree", "add", "-q", "-b", "other", str(wt), cwd=a)
        self.assertEqual(clone_id(a), clone_id(wt))
        self.assertNotEqual(clone_id(a), clone_id(b))
        self.assertRegex(clone_id(a), r"^[0-9a-f]{12}$")

    def test_clone_id_refuses_a_folder_outside_git(self):
        with self.assertRaises(ValueError):
            clone_id(self.base)

    def test_source_key_is_12_hex_of_the_declared_triple(self):
        k = source_key("applicationSupport", "Tidepool", "tidepool.sqlite")
        self.assertRegex(k, r"^[0-9a-f]{12}$")
        self.assertNotEqual(k, source_key("applicationSupport", "Tidepool", "other.sqlite"))

    def test_slice3_paths_sit_where_the_plan_says(self):
        p = self.paths
        self.assertEqual(p.copies_for("StandIn", "k" * 12), p.plugin_data / "copies" / "StandIn" / ("k" * 12))
        self.assertEqual(p.none_for("StandIn", "k" * 12).name, "k" * 12 + "-none")
        self.assertTrue(p.partial_for("StandIn", "k" * 12, "s").name.startswith(".partial-"))
        self.assertEqual(p.safety_for("c" * 12, "k" * 12),
                         p.home / "Library/Application Support/swift-live-edit/apps" / ("c" * 12) / "safety" / ("k" * 12))
        self.assertEqual(p.real_data_record("c" * 12).name, "real-data.json")
        self.assertEqual(p.cloud_record("c" * 12).name, "cloud.json")


if __name__ == "__main__":
    unittest.main()


class CopyScratch(Scratch):
    """A throwaway source database for the copy steps, in a scratch home (rule 18)."""

    def setUp(self):
        super().setUp()
        from helper.config import DataSection
        self.data = DataSection(none=False, folder="live-edit-stand-in-u", file="u.sqlite", lock="u.lock")
        self.real = self.paths.app_home / "Library" / "Application Support" / "live-edit-stand-in-u"
        self.real.mkdir(parents=True)

    def make_db(self):
        import sqlite3
        con = sqlite3.connect(self.real / "u.sqlite")
        con.execute("CREATE TABLE t (x)")
        con.commit()
        con.close()


class EnsureCopyTests(CopyScratch):
    """Step 3: the copy step of setup, on a throwaway database in a scratch home (rule 18)."""

    def test_first_copy_then_reuse(self):
        self.make_db()
        said = []
        a = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn", say=said.append)
        self.assertEqual((a["mode"], a["made"]), ("copy", True))
        self.assertEqual(said, ["Making a copy of your data…"])
        self.assertEqual(a["copy"]["method"], "file")
        b = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn", say=said.append)
        self.assertEqual((b["mode"], b["made"]), ("copy", False))
        self.assertEqual(a["copy"]["madeAt"], b["copy"]["madeAt"], "F7: a second Run made a new copy")
        self.assertEqual(said, ["Making a copy of your data…"])

    def test_a_reused_copy_says_when_the_real_file_is_gone(self):
        self.make_db()
        datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        (self.real / "u.sqlite").unlink()
        out = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertEqual((out["mode"], out["sourceGone"]), ("copy", str(self.data.real_file(self.paths.app_home))))

    def test_missing_source_gives_the_none_folder(self):
        a = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertEqual(a["mode"], "no-file")
        self.assertTrue(a["folder"].endswith("-none"))
        self.assertEqual(mode(Path(a["folder"])), 0o700)
        self.assertTrue(a["folder"].startswith(str(self.paths.copies)))

    def test_failed_copy_raises_and_leaves_nothing(self):
        (self.real / "u.sqlite").write_bytes(b"not sqlite at all, 16+ bytes")
        from helper.reasons import Refusal
        with self.assertRaises(Refusal) as cm:
            datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertEqual(cm.exception.id, "data-not-sqlite")
        app = self.paths.copies_app("StandIn")
        self.assertEqual([p.name for p in app.iterdir()], [])

    def test_none_declared(self):
        from helper.config import DataSection
        self.assertEqual(datamode.ensure_copy(self.paths, DataSection(none=True), "StandIn", "StandIn"), {"mode": "none"})


class DataLineTests(unittest.TestCase):
    class W:
        def __init__(self, started, confirmed_at=None):
            self.started, self.confirmed_at = started, confirmed_at

    def test_one_line_at_a_time(self):
        plan = {"mode": "copy", "copy": {"madeAt": time.mktime((2026, 11, 11, 9, 41, 0, 0, 0, -1))}}
        line = lambda w, now: datamode.data_line(plan, w, "Tidepool", now=now)  # noqa: E731
        self.assertEqual(line(self.W(100.0), 105.0)["id"], "starting-on-copy")
        nc = line(self.W(100.0), 115.0)
        self.assertEqual(nc["id"], "copy-not-confirmed")
        self.assertEqual(nc["text"], "Tidepool hasn't opened its data yet, so I can't say it's on the copy.")
        ok = line(self.W(100.0, 120.0), 121.0)
        self.assertEqual(ok["text"], "Running on a copy of your data. Your real data isn't changed. Copy made 9:41.")
        self.assertEqual(ok["shared"], "Shared with your real app: UserDefaults, Keychain, any permission you granted it.")
        self.assertEqual([b["label"] for b in ok["buttons"]], ["Refresh copy", "Use real data…"])

    def test_missing_and_none(self):
        self.assertEqual(datamode.data_line({"mode": "no-file", "missing": "/x/u.sqlite"}, None, "S")["text"],
                         "No data file found at `/x/u.sqlite`. Running with no data.")
        self.assertEqual(datamode.data_line({"mode": "none"}, None, "S")["id"], "none-declared")
        # Plan 4 step 9: by rule, not a fixed list (Tidepool keeps its own).
        self.assertEqual(datamode.data_line({"mode": "copy", "copy": {}}, self.W(0, 1), "StandIn")["shared"],
                         "Shared with your real app: UserDefaults, Keychain, any permission you granted it.")
        self.assertEqual(datamode.data_line({"mode": "copy", "copy": {}, "base": "container"}, self.W(0, 1), "Maccy")["shared"],
                         "Shared with your real app: Keychain.")


class RefreshTests(EnsureCopyTests):
    """Step 6: Refresh copy on a throwaway database (12.7 item 20; copy test 7's second half)."""

    def working(self):
        a = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        dest = Path(a["folder"])
        # What a running app leaves in its copy: its WAL side files, its lock and its own Backups/.
        for side in ("-wal", "-shm"):
            Path(str(dest / "u.sqlite") + side).write_bytes(b"old side")
        (dest / "u.lock").write_bytes(b"pid 1")
        (dest / "Backups").mkdir()
        (dest / "Backups" / "daily.sqlite").write_bytes(b"backup")
        return a, dest

    def sha(self, p):
        import hashlib
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()

    def test_good_refresh_swaps_after_stop(self):
        self.make_db()
        a, dest = self.working()
        import sqlite3
        con = sqlite3.connect(self.real / "u.sqlite")
        con.execute("INSERT INTO t VALUES (42)")
        con.commit()
        con.close()
        plan = datamode.refresh_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertTrue(Path(plan["pending"]).is_dir(), "the new copy waits in a partial")
        self.assertTrue(Path(str(dest / "u.sqlite") + "-wal").exists(), "nothing swapped before the app stopped")
        datamode.swap_in(self.paths, plan)
        for side in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(dest / "u.sqlite") + side).exists(), side)
        self.assertEqual((dest / "Backups" / "daily.sqlite").read_bytes(), b"backup")
        self.assertEqual((dest / "u.lock").read_bytes(), b"pid 1")
        self.assertEqual(sqlite3.connect(dest / "u.sqlite").execute("SELECT count(*) FROM t").fetchone()[0], 1)
        self.assertTrue(datamode.copy_record(dest)["refreshed"])
        self.assertGreaterEqual(datamode.copy_record(dest)["madeAt"], a["copy"]["madeAt"])
        self.assertEqual([p.name for p in self.paths.copies_app("StandIn").glob(".partial-*")], [])

    def test_failed_refresh_keeps_the_old_copy(self):
        self.make_db()
        a, dest = self.working()
        before = self.sha(dest / "u.sqlite")
        (self.real / "u.sqlite").write_bytes(b"not a database any more, 16+")
        from helper.reasons import Refusal
        with self.assertRaises(Refusal) as cm:
            datamode.refresh_copy(self.paths, self.data, "StandIn", "StandIn")
        e = cm.exception
        self.assertEqual((e.id, e.reason.kind, e.extra["reason"]), ("copy-kept-old", "Information", "data-not-sqlite"))
        self.assertTrue(e.sentence.startswith("Refresh failed: `"))
        self.assertIn("You're still on the copy made at ", e.sentence)
        self.assertEqual(self.sha(dest / "u.sqlite"), before)
        self.assertTrue(Path(str(dest / "u.sqlite") + "-wal").exists())
        self.assertEqual([p.name for p in self.paths.copies_app("StandIn").glob(".partial-*")], [])

    def test_refresh_with_no_copy_is_a_first_copy(self):
        self.make_db()
        plan = datamode.refresh_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertEqual((plan["mode"], plan["made"]), ("copy", True))
        self.assertNotIn("pending", plan)


class PartialLedgerTests(CopyScratch):
    """Every recorded `.partial-*` gets a `removed` line before it is deleted or renamed away (ledger.py), so
    `Ledger.live` stops reporting it: the sweep in both folders, the first copy's rename, the refresh's swap and failure,
    the safety copy's success and failure."""

    clone = "c0ffee000002"

    def partials(self) -> list[str]:
        return [e["path"] for e in Ledger(self.paths).entries() if e["kind"] == "tmp"]

    def assert_forgotten(self, paths: list[str], note: str):
        led = Ledger(self.paths)
        self.assertTrue(paths, "no partial was recorded")
        for p in paths:
            self.assertFalse(Path(p).exists(), p)
            self.assertFalse(led.live(p), f"{p} is still live in the ledger")
            removed = [e for e in led.entries() if e["path"] == p and e["kind"] == "removed"]
            self.assertEqual(len(removed), 1, f"{p}: {len(removed)} removed lines")
            self.assertIn(note, removed[0].get("note", ""))

    def aged(self, p: Path, age: float = 11 * 60) -> Path:
        t = time.time() - age
        for q in [*p.rglob("*"), p]:
            os.utime(q, (t, t), follow_symlinks=False)
        return p

    def test_sweep_forgets_a_working_copy_partial_and_keeps_a_young_one_live(self):
        old = self.aged(datamode.new_partial(self.paths, "StandIn", "aaaaaaaaaaaa"))
        young = datamode.new_partial(self.paths, "StandIn", "aaaaaaaaaaaa")
        out = datamode.sweep_partials(self.paths)
        self.assertEqual((out["swept"], out["kept"]), ([str(old)], [str(young)]))
        self.assert_forgotten([str(old)], "partial sweep: nothing written for 600 s")
        self.assertTrue(Ledger(self.paths).live(young), "a kept partial lost its ledger line")

    def test_sweep_forgets_a_safety_partial(self):
        led = Ledger(self.paths)
        folder = datamode.ensure_safety_folder(self.paths, self.clone, "aaaaaaaaaaaa", led)
        p = folder / ".partial-20261111-000000-1"
        led.record("tmp", p, "safety copy being made")
        p.mkdir(mode=0o700)
        self.aged(p)
        self.assertEqual(datamode.sweep_partials(self.paths)["swept"], [str(p)])
        self.assert_forgotten([str(p)], "partial sweep")

    def test_sweep_writes_no_line_for_a_partial_the_ledger_never_held(self):
        app = datamode.ensure_copy_folders(self.paths, "StandIn")
        p = app / ".partial-aaaaaaaaaaaa-20261111-000000"
        p.mkdir()
        self.aged(p)
        before = list(Ledger(self.paths).entries())
        self.assertEqual(datamode.sweep_partials(self.paths)["swept"], [str(p)])
        self.assertEqual(list(Ledger(self.paths).entries()), before)

    def test_first_copy_forgets_its_partial_when_renamed_into_place(self):
        self.make_db()
        a = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertTrue(a["made"])
        self.assert_forgotten(self.partials(), "renamed into place")
        self.assertTrue(Ledger(self.paths).live(a["folder"]), "the working copy is not live")

    def test_failed_first_copy_forgets_its_partial(self):
        (self.real / "u.sqlite").write_bytes(b"not sqlite at all, 16+ bytes")
        from helper.reasons import Refusal
        with self.assertRaises(Refusal):
            datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assert_forgotten(self.partials(), "copy failed")

    def test_missing_source_forgets_its_partial(self):
        self.assertEqual(datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")["mode"], "no-file")
        self.assert_forgotten(self.partials(), "copy failed")

    def test_refresh_keeps_the_pending_partial_live_until_the_swap(self):
        self.make_db()
        datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        first = self.partials()
        plan = datamode.refresh_copy(self.paths, self.data, "StandIn", "StandIn")
        pending = plan["pending"]
        self.assertEqual(self.partials(), first + [pending])
        self.assertTrue(Ledger(self.paths).live(pending), "the partial waiting for the swap is not live")
        datamode.swap_in(self.paths, plan)
        self.assert_forgotten([pending], "swapped in")

    def test_failed_refresh_forgets_its_partial(self):
        self.make_db()
        datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        (self.real / "u.sqlite").write_bytes(b"not a database any more, 16+")
        from helper.reasons import Refusal
        with self.assertRaises(Refusal):
            datamode.refresh_copy(self.paths, self.data, "StandIn", "StandIn")
        failed = self.partials()[-1]
        self.assert_forgotten([failed], "copy failed")

    def safety_ctx(self):
        from types import SimpleNamespace as NS
        return NS(config=NS(data=self.data), facts=NS(app_module="StandIn", app_name="StandIn"))

    def test_safety_copy_forgets_its_partial(self):
        self.make_db()
        out = datamode.make_safety_copy(self.paths, self.safety_ctx(), self.clone)
        self.assert_forgotten(self.partials(), "safety copy moved out")
        self.assertTrue(Ledger(self.paths).live(out["file"]), "the safety copy itself is not live")

    def test_failed_safety_copy_forgets_its_partial(self):
        (self.real / "u.sqlite").write_bytes(b"not sqlite at all, 16+ bytes")
        from helper.reasons import Refusal
        with self.assertRaises(Refusal):
            datamode.make_safety_copy(self.paths, self.safety_ctx(), self.clone)
        self.assert_forgotten(self.partials(), "copy failed")

    def test_uninstall_reports_no_forgotten_partial_as_missing(self):
        self.make_db()
        datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.aged(datamode.new_partial(self.paths, "StandIn", "aaaaaaaaaaaa"))
        datamode.sweep_partials(self.paths)
        from helper.uninstall import Uninstall
        u = Uninstall(self.paths, "live-edit.test.partials", lambda: {"ok": True}, dry_run=True)
        self.assertEqual(u.step4(), {"missing": []})
        self.assertFalse(any(d["path"] in self.partials() for d in u.done), "uninstall listed a gone partial")


class LeftoverCopyLedgerTests(CopyScratch):
    """A leftover working copy (no `copy.json`, or no file) gets a `removed` line before `ensure_copy` deletes it, and
    `install_first` records the new folder again (`live`, not `has`), so the ledger reads `dir` → `removed` → `dir`."""

    def kinds(self, path: str) -> list[str]:
        return [e["kind"] for e in Ledger(self.paths).entries() if e["path"] == path]

    def first_copy(self) -> str:
        self.make_db()
        a = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertTrue(a["made"])
        self.assertEqual(self.kinds(a["folder"]), ["dir"])
        return a["folder"]

    def run_over_leftover(self, dest: str) -> None:
        b = datamode.ensure_copy(self.paths, self.data, "StandIn", "StandIn")
        self.assertEqual((b["mode"], b["made"], b["folder"]), ("copy", True, dest), "the leftover was not replaced")

    def assert_replaced(self, dest: str):
        led = Ledger(self.paths)
        self.assertTrue(led.live(dest), "the new working copy is not live in the ledger")
        self.assertEqual(self.kinds(dest), ["dir", "removed", "dir"])
        removed = [e for e in led.entries() if e["path"] == dest and e["kind"] == "removed"]
        self.assertEqual(len(removed), 1, f"{len(removed)} removed lines")
        self.assertIn("leftover working copy replaced", removed[0].get("note", ""))

    def test_leftover_with_no_copy_json_is_forgotten_then_recorded_again(self):
        dest = self.first_copy()
        (Path(dest) / "copy.json").unlink()
        self.run_over_leftover(dest)
        self.assert_replaced(dest)

    def test_leftover_with_no_file_is_forgotten_then_recorded_again(self):
        dest = self.first_copy()
        (Path(dest) / "u.sqlite").unlink()
        self.run_over_leftover(dest)
        self.assert_replaced(dest)

    def test_a_second_replacement_keeps_the_pairs(self):
        dest = self.first_copy()
        for _ in range(2):
            (Path(dest) / "copy.json").unlink()
            self.run_over_leftover(dest)
        self.assertEqual(self.kinds(dest), ["dir", "removed", "dir", "removed", "dir"])
        self.assertTrue(Ledger(self.paths).live(dest))

    def test_a_leftover_the_ledger_never_held_gets_no_removed_line(self):
        self.make_db()
        key = datamode.key_for(self.data)
        datamode.ensure_copy_folders(self.paths, "StandIn")
        dest = str(self.paths.copies_for("StandIn", key))
        Path(dest).mkdir(mode=0o700)
        self.run_over_leftover(dest)
        self.assertEqual(self.kinds(dest), ["dir"])
        self.assertTrue(Ledger(self.paths).live(dest))


class TurnBusyTests(unittest.TestCase):
    """F8: Rebuild and Refresh copy refused while a turn is open or closing."""

    def fake(self, state):
        import types
        from types import SimpleNamespace as NS
        from helper.routes import Routes
        f = NS(e=NS(h=NS(turns=NS(machine=NS(state=state)), app_rec={"data": {"mode": "copy"}}, worktree=None)),
               rebuilding=None)
        f.turn_busy = types.MethodType(Routes.turn_busy, f)
        f.rebuild = types.MethodType(Routes.rebuild, f)
        return f, Routes

    def test_refused_while_open_or_closing(self):
        for state in ("open", "closing"):
            f, R = self.fake(state)
            for fn in (R.rebuild, R.refresh):
                out = fn(f, {})
                self.assertEqual((out["ok"], out["id"]), (False, "turn-busy"), (state, fn.__name__))
                self.assertEqual(out["sentence"], "Claude is working. Rebuild after it finishes.")

    def test_not_refused_when_closed(self):
        f, R = self.fake("closed")
        self.assertEqual(R.rebuild(f, {}), {"ok": False, "error": "no app set up yet"})

    def test_data_line_button(self):
        plan = {"mode": "copy", "copy": {}}
        w = DataLineTests.W(0, 1)
        on = datamode.data_line(plan, w, "StandIn")["buttons"][0]
        off = datamode.data_line(plan, w, "StandIn", blocked="Claude is working. Rebuild after it finishes.")
        self.assertEqual((on["label"], on["enabled"], on["route"]), ("Refresh copy", True, "/api/refresh"))
        self.assertFalse(off["buttons"][0]["enabled"])
        self.assertEqual(off["blocked"], "Claude is working. Rebuild after it finishes.")


class RealDataTests(Scratch):
    """Step 8 on throwaway databases in a scratch home (rules 17, 18): safety copies, confirm, holders, cloud, code set."""

    make_db = EnsureCopyTests.make_db

    def setUp(self):
        super().setUp()
        self.real = self.paths.app_home / "Library" / "Application Support" / "live-edit-stand-in-u"
        self.real.mkdir(parents=True)
        from types import SimpleNamespace as NS
        from helper.config import DataSection
        self.tree = self.paths.home / "clone"
        (self.tree / "App").mkdir(parents=True)
        (self.tree / "App" / "Store.swift").write_text("import SQLite3\nstruct Store {}\n")
        (self.tree / "App" / "DatabaseFile.swift").write_text('enum DatabaseFile: String { case real = "u.sqlite" }\n')
        (self.tree / "App" / "Paths.swift").write_text('let name = "u.sqlite"\n')
        (self.tree / "App" / "View.swift").write_text("import SwiftUI\nstruct V: View { var body: some View { Text(\"u\") } }\n")
        self.data = DataSection(none=False, folder="live-edit-stand-in-u", file="u.sqlite", lock="u.lock")
        self.ctx = NS(config=NS(data=self.data, root=self.tree, entry_points=[
            {"template": "dataRedirect", "file": "App/DatabaseFile.swift"}]),
            facts=NS(app_module="StandIn", app_name="StandIn", app_folders=["App"], packages=[], linked_globs=None), worktree=self.tree)
        self.clone = "c0ffee000001"
        self.make_db()

    def test_data_code_set_is_declared_plus_detected(self):
        self.assertEqual(datamode.data_code_set(self.ctx), ["App/DatabaseFile.swift", "App/Paths.swift", "App/Store.swift"])

    def test_a_private_import_is_data_code_too(self):
        text = "private import SwiftData\nstruct Cache {}\n"
        (self.tree / "App" / "Cache.swift").write_text(text)
        self.assertIn("App/Cache.swift", datamode.data_code_set(self.ctx))
        self.data.code = []
        self.assertTrue(datamode.is_data_code(self.ctx, "App/New.swift", text, []))

    def test_copy_test_8_bad_safety_copy_is_deleted_and_stops_the_run(self):
        from helper.reasons import Refusal
        good = []
        for _ in range(3):
            good.append(datamode.make_safety_copy(self.paths, self.ctx, self.clone)["file"])
            time.sleep(1.05)  # names are per second

        def flip():  # flip bytes in the copy before its check (the partial is the only folder being written)
            folder = self.paths.safety_for(self.clone, datamode.key_for(self.data))
            for p in folder.glob(".partial-*/u.sqlite"):
                b = bytearray(p.read_bytes())
                for i in range(100, 4000):
                    b[i] ^= 0xFF
                p.write_bytes(bytes(b))

        with self.assertRaises(Refusal) as cm:
            datamode.make_safety_copy(self.paths, self.ctx, self.clone, hooks={"released": flip})
        self.assertEqual(cm.exception.id, "safety-copy-failed")
        have = [str(p) for p in datamode.safety_list(self.paths, self.clone, datamode.key_for(self.data))]
        self.assertEqual(have, good, "a bad copy counted, or a good one went")
        folder = self.paths.safety_for(self.clone, datamode.key_for(self.data))
        self.assertEqual(list(folder.glob(".partial-*")), [], "the bad copy was left behind")
        time.sleep(1.05)
        fourth = datamode.make_safety_copy(self.paths, self.ctx, self.clone)
        have = [str(p) for p in datamode.safety_list(self.paths, self.clone, datamode.key_for(self.data))]
        self.assertEqual(have, good[1:] + [fourth["file"]], "the rotation removed more than the oldest")
        self.assertEqual(fourth["removed"], [Path(good[0]).name])
        from helper.ledger import Ledger
        self.assertTrue(any(e["kind"] == "removed" and e["path"] == good[0] for e in Ledger(self.paths).entries()))
        import sqlite3
        con = sqlite3.connect(fourth["file"])
        self.assertEqual(con.execute("PRAGMA journal_mode").fetchone()[0], "delete", "not a standalone file")
        con.close()
        for p in folder.glob("*.sqlite"):
            self.assertEqual(mode(p), 0o600)
        self.assertEqual(mode(folder), 0o700)
        self.assertTrue(str(folder).startswith(str(self.paths.home)), "a test touched the real safety folder")

    def test_confirm_names_the_resolved_path_and_the_rotation(self):
        c = datamode.confirm(self.paths, self.ctx, self.clone)
        self.assertIn(f"(`{os.path.realpath(self.real / 'u.sqlite')}`)", c["text"])
        self.assertNotIn("This replaces", c["text"])
        self.assertEqual(c["buttons"], ["Cancel", "Run on real data"])
        for _ in range(3):
            datamode.make_safety_copy(self.paths, self.ctx, self.clone)
            time.sleep(1.05)
        c = datamode.confirm(self.paths, self.ctx, self.clone)
        self.assertIn("This replaces the safety copy from ", c["text"])

    def test_item11_fourth_copy_removes_only_this_sources_oldest_and_the_confirm_named_it(self):
        """Spec 12.10 item 11 (plan 4 step 3): the confirm names the copy the rotation then removes, and only that one."""
        other = self.paths.safety_for(self.clone, "ffffffffffff")  # another source of the same clone
        other.mkdir(parents=True)
        (other / "20200101-000000.sqlite").write_bytes(b"another source's safety copy")
        made = []
        for _ in range(3):
            made.append(datamode.make_safety_copy(self.paths, self.ctx, self.clone)["file"])
            time.sleep(1.05)
        named = datamode.confirm(self.paths, self.ctx, self.clone)["replaces"]
        self.assertEqual(named, datamode._stamp_date(Path(made[0])))
        fourth = datamode.make_safety_copy(self.paths, self.ctx, self.clone)
        self.assertEqual(fourth["removed"], [Path(made[0]).name])
        have = [str(p) for p in datamode.safety_list(self.paths, self.clone, datamode.key_for(self.data))]
        self.assertEqual(have, made[1:] + [fourth["file"]])
        self.assertTrue((other / "20200101-000000.sqlite").exists(), "another source's copy went")

    def test_C9_symlinked_source_shows_its_target(self):
        target = self.real.parent / "live-edit-stand-in-target"
        target.mkdir()
        os.replace(self.real / "u.sqlite", target / "u.sqlite")
        (self.real / "u.sqlite").symlink_to(target / "u.sqlite")
        c = datamode.confirm(self.paths, self.ctx, self.clone)
        self.assertTrue(c["symlinked"])
        self.assertIn(f"(`{os.path.realpath(target / 'u.sqlite')}`)", c["text"])

    def _hold(self, *args):
        import subprocess, sys as _s
        w = subprocess.Popen([_s.executable, str(Path(__file__).resolve().parents[1] / "fixtures" / "dbwriter.py"),
                              str(self.real / "u.sqlite"), *args], stdout=subprocess.PIPE, text=True)
        while w.stdout.readline().strip() != "ready":
            pass
        self.addCleanup(lambda: (w.kill(), w.wait(), w.stdout.close()))
        return w

    def test_E9_holders(self):
        self.assertIsNone(datamode.holders(self.paths, self.data, "StandIn")["refusal"])
        # a no-lock holder of the file: refused, and the process is named
        w = self._hold("--idle")
        h = datamode.holders(self.paths, self.data, "StandIn")
        self.assertEqual(h["refusal"].id, "data-held-by-other")
        self.assertIn(h["holders"][0]["command"], h["refusal"].sentence)
        self.assertEqual(h["holders"][0]["pid"], w.pid)
        w.kill(); w.wait()
        # the lock alone held (an app that holds its lock): "already open"
        import fcntl
        fd = os.open(self.real / "u.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        import subprocess, sys as _s
        code = "import fcntl,os,sys,time\nfd=os.open(sys.argv[1],os.O_RDWR)\nfcntl.flock(fd,fcntl.LOCK_EX)\nprint('ready',flush=True)\ntime.sleep(60)"
        p = subprocess.Popen([_s.executable, "-c", code, str(self.real / "u.lock")], stdout=subprocess.PIPE, text=True)
        p.stdout.readline()
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        h = datamode.holders(self.paths, self.data, "StandIn")
        self.assertEqual((h["lock"], h["refusal"].id), ("open", "installed-app-open"))
        self.assertEqual(h["refusal"].sentence, "StandIn is already open. Quit it to use real data.")
        # the lock test released its shared lock at once: an exclusive lock can be taken by someone else afterwards
        p.kill(); p.wait()
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_cloud_hold_asked_once_and_again_for_a_new_store(self):
        from helper.reasons import Refusal
        self.data.cloud = ["icloud"]
        with self.assertRaises(Refusal) as cm:
            datamode.check_cloud(self.paths, self.ctx, self.clone)
        self.assertEqual((cm.exception.id, cm.exception.sentence),
                         ("cloud-store", "StandIn syncs its data with iCloud, so a copy can't protect it."))
        self.assertEqual(cm.exception.extra["buttons"], ["Cancel", "Start anyway"])
        datamode.answer_cloud(self.paths, self.ctx, self.clone)
        datamode.check_cloud(self.paths, self.ctx, self.clone)  # not asked again
        self.assertEqual(mode(self.paths.cloud_record(self.clone)), 0o600)
        (self.tree / "App" / "Sync.swift").write_text("import CloudKit\n")
        with self.assertRaises(Refusal) as cm:
            datamode.check_cloud(self.paths, self.ctx, self.clone)
        self.assertEqual(cm.exception.extra["stores"], ["icloud (App/Sync.swift)"])

    def test_record_and_plan(self):
        with self.assertRaises(RuntimeError):
            datamode.real_plan(self.paths, self.ctx, self.clone)  # no confirm, no plan (C15)
        datamode.write_record(self.paths, self.clone, {"mode": "real", "safety": {"madeAt": 0}})
        self.assertEqual(mode(self.paths.real_data_record(self.clone)), 0o600)
        plan = datamode.real_plan(self.paths, self.ctx, self.clone)
        self.assertEqual((plan["mode"], plan["resolved"]), ("real", os.path.realpath(self.real / "u.sqlite")))
        self.assertEqual(plan["realFolder"], str(self.real))  # plan 4 step 12: the app gets it as LIVE_EDIT_REAL_FOLDER
        self.assertTrue(datamode.clear_record(self.paths, self.clone, "test"))
        self.assertFalse(self.paths.real_data_record(self.clone).exists())

    def test_banner_and_buttons(self):
        line = datamode.data_line({"mode": "real", "safety": {"madeAt": time.mktime((2026, 11, 11, 9, 41, 0, 0, 0, -1))}},
                                  None, "StandIn")
        self.assertEqual(line["text"], "Running on your real data. Changes are saved to StandIn's real database. Safety copy "
                                       "made and checked 9:41.")
        self.assertEqual([b["label"] for b in line["buttons"]], ["Back to copy"])
        copy = datamode.data_line({"mode": "copy", "copy": {}}, DataLineTests.W(0, 1), "StandIn")
        self.assertFalse(copy["buttons"][1]["enabled"])
        self.assertEqual(copy["codeNote"], "I couldn't tell which files are this app's data code.")
        on = datamode.data_line({"mode": "copy", "copy": {}, "dataCode": ["a"]}, DataLineTests.W(0, 1), "StandIn")
        self.assertTrue(on["buttons"][1]["enabled"])


class StepBackTableTests(Scratch):
    """Step 9: the step-back table (mode × turn state × what changed). A Claude write, a hand save and an Xcode save reach
    the helper the same way, as a watcher batch, so the source is one row: a file change."""

    def setUp(self):
        super().setUp()
        import subprocess
        from types import SimpleNamespace as NS
        from helper import appctl
        from helper.config import DataSection
        from helper.routes import Notices
        self.wt = self.base / "clone"
        self.wt.mkdir()
        subprocess.run(["/usr/bin/git", "init", "-q", str(self.wt)], check=True)
        self.stops = []
        self._orig_stop = appctl.stop
        appctl.stop = lambda paths, quit_event=None: self.stops.append(quit_event) or {"was": 1, "how": "TERM"}
        self.addCleanup(setattr, appctl, "stop", self._orig_stop)
        self.calls = []
        self.state = "closed"
        routes = NS(notices=Notices(), rebuilding=None, turn_busy=lambda: self.state in ("open", "closing"),
                    rebuild=lambda real=None, **k: self.calls.append(("rebuild", real)) or {"ok": True})
        self.h = NS(paths=self.paths, worktree=self.wt, app={"conn": None}, quit_app=None, log=lambda *a, **k: None,
                    edits=NS(routes=routes), app_rec=None)
        self.rd = datamode.RealData(self.h)
        self.ctx = NS(config=NS(data=DataSection(none=False, folder="live-edit-stand-in-u", file="u.sqlite")))
        from helper.paths import clone_id
        self.clone = clone_id(self.wt)

    def run_row(self, mode, state, rel, text="struct X {}"):
        self.state = state
        self.stops.clear()
        self.calls.clear()
        self.rd.pending = False
        self.h.app_rec = {"pid": 1, "data": {"mode": mode}}
        if mode == "real":
            datamode.write_record(self.paths, self.clone, {"mode": "real", "dataCode": ["App/NoteStore.swift"]})
        taken = self.rd.on_tree_changes(self.ctx, [{"rel": rel, "old": "", "new": text}])
        return {"taken": taken, "stopped": len(self.stops), "rebuild": list(self.calls), "pending": self.rd.pending,
                "record": self.paths.real_data_record(self.clone).exists(),
                "notice": [n["text"] for n in self.h.edits.routes.notices.visible() if n["kind"] == "step-back"]}

    def test_table(self):
        data, view = "App/NoteStore.swift", "App/ContentView.swift"
        # copy mode: nothing to step back from, every change takes its normal route
        for state in ("closed", "open", "closing"):
            self.assertEqual(self.run_row("copy", state, data)["taken"], False)
        # real data, a view file: reloads as usual (not data code)
        r = self.run_row("real", "closed", view)
        self.assertEqual((r["taken"], r["stopped"], r["record"]), (False, 0, True))
        # real data, data code, no turn: quit at once, record gone, Rebuild on the copy at once
        r = self.run_row("real", "closed", data)
        self.assertEqual((r["taken"], r["stopped"], r["rebuild"], r["pending"], r["record"]),
                         (True, 1, [("rebuild", False)], False, False))
        self.assertEqual(r["notice"], ["Back on the copy. Claude is changing data code (`NoteStore.swift`), so real data was "
                                       "switched off first."])
        # real data, data code, a turn open or closing: quit at once, record gone, the Rebuild waits for the turn
        for state in ("open", "closing"):
            r = self.run_row("real", state, data)
            self.assertEqual((r["taken"], r["stopped"], r["rebuild"], r["pending"], r["record"]), (True, 1, [], True, False),
                             state)
        # a file not on the started list that now imports a data framework counts (12.7 item 6)
        r = self.run_row("real", "closed", "App/New.swift", "import GRDB\n")
        self.assertEqual((r["taken"], r["stopped"]), (True, 1))
        # while a step-back waits for the turn, later batches are taken too (the app is closed)
        self.rd.pending = True
        self.h.app_rec = {"pid": 1, "data": {"mode": "stepped-back"}}
        self.assertTrue(self.rd.on_tree_changes(self.ctx, [{"rel": view, "old": "", "new": "x"}]))
        # the turn closes: the Rebuild on the copy runs by itself
        self.state = "closed"
        self.calls.clear()
        self.assertEqual(self.rd.session_tick(), "rebuild")
        self.assertEqual((self.calls, self.rd.pending), ([("rebuild", False)], False))

    def test_fingerprint_changes(self):
        from types import SimpleNamespace as NS
        from helper.config import DataSection
        tree = self.base / "t"
        (tree / "App").mkdir(parents=True)
        (tree / "App" / "Store.swift").write_text("import SQLite3\n")
        data = DataSection(none=False, folder="live-edit-stand-in-u", file="u.sqlite")
        ctx = NS(config=NS(data=data, root=tree, entry_points=[]), facts=NS(app_module="S", app_name="S", app_folders=["App"], packages=[], linked_globs=None))
        codes = datamode.data_code_set(ctx)
        rec = {"fingerprint": datamode.fingerprint(ctx, codes), "dataCode": codes}
        self.assertEqual(datamode.fingerprint_changes(ctx, rec), [])
        (tree / "App" / "Store.swift").write_text("import SQLite3\n// changed\n")
        (tree / "App" / "Other.swift").write_text("import GRDB\n")
        self.assertEqual(datamode.fingerprint_changes(ctx, rec), ["App/Other.swift", "App/Store.swift"])
        data.lock = "u.lock"
        self.assertEqual(datamode.fingerprint_changes(ctx, rec)[0], "live-edit.json")
        from helper.reasons import stepped_back_branch
        self.assertEqual(stepped_back_branch(["DatabaseFile.swift", "a", "b"]),
                         "Back on the copy. This branch changes the data location or data code (`DatabaseFile.swift` and 2 "
                         "more), so real data was switched off before the rebuild.")


class ReasonKindTests(unittest.TestCase):
    """E10: every reason of the closed list has one of the five kinds (spec 8.1), and every factory is on the list."""

    def test_every_reason_has_one_of_the_five_kinds(self):
        import inspect
        from helper import reasons as R
        self.assertEqual(len(R.KINDS), 5)
        for rid, kind in R.DATA_REASONS.items():
            self.assertIn(kind, R.KINDS, rid)
        args = {"app": "App", "path": "/p", "tries": 3, "after_s": 30.0, "detail": "d", "need": "1 MB", "have": "0 MB",
                "need_b": 1, "have_b": 0, "size": "1 GB", "time_s": "5 s", "size_b": 1, "reason_sentence": "s.",
                "made_hm": "9:41", "reason_id": "copy-busy", "process": "P", "file": "f", "stores": ["icloud"],
                "folder": "/f", "home": "/h", "source": "s", "what": "w", "window": "W", "seconds": 60, "refresh": False, "blocked_by_macos": False}
        made = 0
        for name, fn in inspect.getmembers(R, inspect.isfunction):
            if inspect.signature(fn).return_annotation not in ("Refusal", R.Refusal):
                continue
            r = fn(*[args[p] for p in inspect.signature(fn).parameters])
            self.assertIn(r.reason.kind, R.KINDS, name)
            self.assertIn(r.id, R.DATA_REASONS, f"{r.id} ({name}) is not on the closed list")
            self.assertEqual(r.reason.kind, R.DATA_REASONS[r.id], r.id)
            made += 1
        self.assertEqual(made, 19)  # every Refusal factory in reasons.py
