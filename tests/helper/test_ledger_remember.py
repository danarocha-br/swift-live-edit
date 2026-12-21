"""Slice 9 step 1 (#40 Q7): `Ledger.remember` records an item unless it is already recorded and live, at every call site
that used `has`; and a `removed` line comes before each item the helper deletes (the undo index, the real-data record,
InjectionNext's tmp files, the pin folder). Uninstall's dry run then lists no item that is already gone."""
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.test_pins import fake_app_zip
from helper import build, datamode, injection, pins, undo as undo_mod
from helper.edits import remember_lsp_index
from helper.ledger import Ledger, ensure_state_folders
from helper.paths import Paths
from helper.sessions import Sessions
from helper.uninstall import Uninstall


def kinds(ledger: Ledger, path) -> list[str]:
    p = str(path)
    return [e["kind"] for e in ledger.entries() if e["path"] == p]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.paths = Paths(home=self.root / "home", plugin_data=self.root / "pdata")
        ensure_state_folders(self.paths)
        self.ledger = Ledger(self.paths)

    def tearDown(self):
        self.tmp.cleanup()

    def assert_fresh_record(self, path, kind):
        """Made, removed with `forget`, made again: a second record line, and live."""
        self.assertEqual(kinds(self.ledger, path), [kind, "removed", kind])
        self.assertTrue(self.ledger.live(path))


class RememberTests(Base):
    def test_records_once_while_live(self):
        p = self.root / "x"
        self.assertTrue(self.ledger.remember("file", p, "n"))
        self.assertFalse(self.ledger.remember("file", p, "n"))
        self.assertEqual(kinds(self.ledger, p), ["file"])

    def test_records_again_after_forget(self):
        p = self.root / "x"
        self.ledger.remember("file", p)
        self.ledger.forget(p, "gone")
        self.assertTrue(self.ledger.remember("file", p))
        self.assert_fresh_record(p, "file")


class CallSiteTests(Base):
    """One per call site that used `has`: an item removed and made again gets a fresh record line."""

    def test_make_dir(self):
        d = self.root / "made"
        self.ledger.make_dir(d)
        self.ledger.forget(d, "test")
        d.rmdir()
        self.ledger.make_dir(d)
        self.assert_fresh_record(d, "dir")

    def test_write_private(self):
        f = self.paths.state / "rec.json"
        datamode.write_private(self.paths, f, "{}", self.ledger)
        self.ledger.forget(f, "test")
        f.unlink()
        datamode.write_private(self.paths, f, "{}", self.ledger)
        self.assert_fresh_record(f, "file")

    def test_build_generator_scratch(self):
        scratch = self.paths.root / "tools" / "live-edit-gen" / "build"

        def fake_swift(cmd, **kw):
            out = Path(cmd[cmd.index("--scratch-path") + 1]) / "release"
            out.mkdir(parents=True, exist_ok=True)
            (out / "live-edit-gen").write_text("bin")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(build.subprocess, "run", fake_swift):
            binary = build._ensure_generator(self.paths, self.ledger)
            self.ledger.forget(scratch, "test")
            shutil.rmtree(scratch)
            binary.unlink()
            build._ensure_generator(self.paths, self.ledger)
        self.assert_fresh_record(scratch, "tool")

    def test_lsp_index(self):
        wt = self.root / "wt"
        index = wt / "Pkg" / ".build" / "index-build"
        remember_lsp_index(self.ledger, wt, ["Pkg"])
        remember_lsp_index(self.ledger, wt, ["Pkg"])  # still live: no second line
        self.assertEqual(kinds(self.ledger, index), ["dir"])
        self.ledger.forget(index, "test")
        remember_lsp_index(self.ledger, wt, ["Pkg"])
        self.assert_fresh_record(index, "dir")

    def test_session_pin_file(self):
        s = Sessions(SimpleNamespace(paths=self.paths), log=None)
        s._write_pin("a")
        self.ledger.forget(s.pin_file, "test")
        s.pin_file.unlink()
        s._write_pin("b")
        self.assert_fresh_record(s.pin_file, "file")


class InjectionTmpBase(Base):
    def setUp(self):
        super().setUp()
        tmp = self.root / "tmp"
        tmp.mkdir()
        self.sock = tmp / "InjectionNext-control.sock"
        self.filelists = tmp / "InjectionLite_filelists"
        self.plist = tmp / "InjectionNext_App_MacOSX_builds.plist"
        for p in (
            mock.patch.object(injection, "SOCK", self.sock),
            mock.patch.object(injection, "FILELISTS", self.filelists),
            mock.patch.object(injection, "cache_plist", lambda _name: self.plist),
            mock.patch.object(injection, "ours", lambda _paths: None),
            mock.patch.object(injection, "defaults", lambda *a: SimpleNamespace(stdout="", returncode=0)),
            mock.patch.object(pins, "backup_defaults", lambda *a, **k: None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def make_tmp_files(self):
        self.sock.write_text("")
        self.plist.write_text("")
        self.filelists.mkdir(exist_ok=True)
        (self.filelists / "a").write_text("")


class InjectionTmpTests(InjectionTmpBase):
    def test_clear_stale_records_again_and_removes_first(self):
        logs = self.root / "logs"
        injection.clear_stale(self.paths, "App", logs, self.ledger)  # first run: nothing there yet
        for p in (self.sock, self.plist, self.filelists):
            self.assertEqual(kinds(self.ledger, p), ["tmp"])
        self.make_tmp_files()  # InjectionNext makes them
        seen = {}
        real_unlink = Path.unlink

        def spy_unlink(p, *a, **k):
            seen[str(p)] = Ledger(self.paths).live(p)
            return real_unlink(p, *a, **k)

        real_run = injection.subprocess.run

        def spy_run(cmd, *a, **k):
            if cmd[:2] == ["/bin/rm", "-rf"]:
                seen[cmd[2]] = Ledger(self.paths).live(cmd[2])
            return real_run(cmd, *a, **k)

        with mock.patch.object(Path, "unlink", spy_unlink), mock.patch.object(injection.subprocess, "run", spy_run):
            injection.clear_stale(self.paths, "App", logs, self.ledger)
        for p in (self.sock, self.plist, self.filelists):
            self.assertIs(seen[str(p)], False, f"{p} deleted while still live")
            self.assertFalse(p.exists())
            self.assert_fresh_record(p, "tmp")


class DeletionTests(Base):
    """A `removed` line comes before the item goes."""

    def test_real_data_record(self):
        rec = self.paths.real_data_record("clone1")
        rec.parent.mkdir(parents=True, exist_ok=True)
        datamode.write_private(self.paths, rec, "{}", self.ledger)
        seen = []
        real_unlink = Path.unlink

        def spy(p, *a, **k):
            if p == rec:
                seen.append(Ledger(self.paths).live(rec))
            return real_unlink(p, *a, **k)

        with mock.patch.object(Path, "unlink", spy):
            self.assertTrue(datamode.clear_record(self.paths, "clone1", "test"))
        self.assertEqual(seen, [False])
        self.assertEqual(kinds(self.ledger, rec), ["file", "removed"])

    def test_pin_folder_replaced(self):
        z = fake_app_zip()
        pin = pins.Pin(url="https://example.invalid/InjectionNext.zip", size=len(z), sha256=hashlib.sha256(z).hexdigest())
        fetch = lambda _url, dest: dest.write_bytes(z)  # noqa: E731
        target = self.paths.injection_dir
        pins.install(self.paths, self.ledger, pin, fetch)
        seen = []
        real_rmtree = shutil.rmtree

        def spy(p, *a, **k):
            if Path(p) == target:
                seen.append(Ledger(self.paths).live(target))
            return real_rmtree(p, *a, **k)

        with mock.patch.object(pins.shutil, "rmtree", spy):
            pins.install(self.paths, self.ledger, pin, fetch)
        self.assertEqual(seen, [False])
        self.assert_fresh_record(target, "pin")

    def test_undo_index(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
        h = SimpleNamespace(paths=self.paths, worktree=repo, log=lambda *a, **k: None)
        u = undo_mod.Undo(h)
        u.ensure_recorded()
        idx = u.index_file()
        idx.write_text("index")
        seen = []
        real_unlink = Path.unlink

        def spy(p, *a, **k):
            if p == idx:
                seen.append(Ledger(self.paths).live(idx))
            return real_unlink(p, *a, **k)

        with mock.patch.object(Path, "unlink", spy):
            u.delete_ref()
        self.assertEqual(seen, [False])
        self.assertEqual(kinds(self.ledger, idx), ["file", "removed"])
        u.ensure_recorded()  # a new run: recorded again
        self.assert_fresh_record(idx, "file")


class UninstallDryRunTests(InjectionTmpBase):
    def test_dry_run_lists_nothing_already_gone(self):
        # The real-data record and the InjectionNext tmp files, made and deleted by the helper's own paths.
        rec = self.paths.real_data_record("clone1")
        rec.parent.mkdir(parents=True, exist_ok=True)
        datamode.write_private(self.paths, rec, "{}", self.ledger)
        datamode.clear_record(self.paths, "clone1", "test")
        logs = self.root / "logs"
        injection.clear_stale(self.paths, "App", logs, self.ledger)
        self.make_tmp_files()
        injection.clear_stale(self.paths, "App", logs, self.ledger)
        self.make_tmp_files()  # InjectionNext's start makes them again: live and present
        u = Uninstall(self.paths, "live-edit.test.unused", lambda: {}, dry_run=True)
        u.step4()
        self.assertEqual(u.missing, [])


if __name__ == "__main__":
    unittest.main()
