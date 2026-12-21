import os
import stat
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper.ledger import Ledger, ensure_state_folders
from helper.paths import SOCKET_PATH_LIMIT, Paths, worktree_id


class PathsTests(unittest.TestCase):
    def test_real_socket_paths_fit_the_limit(self):
        p = Paths.default("/unused")
        for sock in (p.app_sock, p.ctl_sock):
            n = len(os.fsencode(sock)) + 1  # NUL terminator
            self.assertLess(n, SOCKET_PATH_LIMIT + 1, f"{sock} is {n} bytes")

    def test_worktree_id_is_12_hex_of_real_path(self):
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "link"
            link.symlink_to(d)
            self.assertEqual(worktree_id(link), worktree_id(Path(d)))
            self.assertRegex(worktree_id(Path(d)), r"^[0-9a-f]{12}$")

    def test_derived_data_is_outside_xcode_and_named_DerivedData(self):
        p = Paths.default("/unused")
        dd = p.derived_data(Path("/x"))
        self.assertEqual(dd.name, "DerivedData")
        self.assertNotIn("/Xcode/DerivedData/", str(dd))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.paths = Paths(home=base / "home", plugin_data=base / "pdata")

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_reread(self):
        led = Ledger(self.paths)
        led.record("file", "/a/b", note="first")
        led.record("dir", self.paths.state)
        again = list(Ledger(self.paths).entries())
        self.assertEqual([e["path"] for e in again], ["/a/b", str(self.paths.state)])
        self.assertEqual(again[0]["note"], "first")
        self.assertEqual(stat.S_IMODE(self.paths.ledger.stat().st_mode), 0o600)

    def test_unknown_kind_refused(self):
        with self.assertRaises(ValueError):
            Ledger(self.paths).record("nope", "/x")

    def test_record_happens_before_create(self):
        led = Ledger(self.paths)
        seen = []
        orig = led.record

        def spy(kind, path, note=None):
            seen.append((os.fspath(path), Path(path).exists()))
            return orig(kind, path, note)

        led.record = spy
        ensure_state_folders(self.paths, led)
        self.assertTrue(seen)
        for path, existed in seen:
            self.assertFalse(existed, f"{path} existed before it was recorded")

    def test_state_folders_are_0700_and_recorded(self):
        ensure_state_folders(self.paths)
        for d in (self.paths.state, self.paths.run_dir, self.paths.copies):
            self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700, d)
        self.assertEqual(stat.S_IMODE(self.paths.plugin_data.stat().st_mode), 0o755)
        led = Ledger(self.paths)
        for d in (self.paths.state, self.paths.run_dir, self.paths.copies):
            self.assertTrue(led.has(d), d)
        # A second call records nothing new.
        n = len(list(led.entries()))
        ensure_state_folders(self.paths)
        self.assertEqual(len(list(led.entries())), n)


if __name__ == "__main__":
    unittest.main()
