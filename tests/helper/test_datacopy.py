"""Slice 3 step 2: the copy engine, on throwaway databases in a scratch home only (plan 3 rules 13, 18).

The eleven copy tests of spec 12.5 (test 8, safety copies, is in step 8) and the copy attack tests D1 to D3 (10.4 D).
Nothing here points at `~/Library/Application Support/Tidepool` or any real app folder.
"""
import errno
import fcntl
import hashlib
import os
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import datacopy, datamode
from helper.ledger import Ledger
from helper.paths import Paths, source_key
from helper.reasons import Refusal

WRITER = Path(__file__).resolve().parents[1] / "fixtures" / "dbwriter.py"
APP = "StandIn"
FILE = "live-edit-stand-in.sqlite"
LOCK = "live-edit-stand-in.lock"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def wreck_partial_copy(copies_app: Path) -> None:
    """Flip bytes in the copy being made, before its check (the partial is the only folder being written)."""
    for p in copies_app.glob(".partial-*/" + FILE):
        b = bytearray(p.read_bytes())
        for i in range(16, 200):
            b[i] ^= 0xFF
        p.write_bytes(bytes(b))


def listing(folder: Path) -> dict[str, str]:
    """name → sha256 of every file under folder (Backups/ included); a symlink by its target."""
    out = {}
    for dirpath, _, files in os.walk(folder):
        for f in files:
            p = Path(dirpath) / f
            out[str(p.relative_to(folder))] = ("link:" + os.readlink(p)) if p.is_symlink() else sha(p)
    return out


class Writer:
    def __init__(self, db: Path, *args: str):
        self.proc = subprocess.Popen([sys.executable, str(WRITER), str(db), *args], stdout=subprocess.PIPE, text=True)
        self.pairs: list[int] = []
        self.ready = threading.Event()
        threading.Thread(target=self._read, daemon=True).start()
        if not self.ready.wait(10):
            self.proc.kill()
            raise RuntimeError("writer never ready")

    def _read(self):
        for line in self.proc.stdout:
            line = line.strip()
            if line == "ready":
                self.ready.set()
            elif line.startswith("pair "):
                self.pairs.append(int(line.split()[1]))

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(10)

    def kill9(self):
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(10)


def whole_pairs(db: Path) -> tuple[int, int]:
    con = sqlite3.connect(db)
    try:
        broken = con.execute("SELECT count(*) FROM (SELECT pair FROM pairs GROUP BY pair HAVING count(*) != 2)").fetchone()[0]
        pairs = con.execute("SELECT count(DISTINCT pair) FROM pairs").fetchone()[0]
    finally:
        con.close()
    return pairs, broken


class Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.paths = Paths(home=base / "home", plugin_data=base / "pdata")
        self.real = self.paths.home / "Library" / "Application Support" / "live-edit-stand-in-t"
        self.real.mkdir(parents=True)
        (self.real / "Backups").mkdir()
        (self.real / "Backups" / "daily-1.sqlite").write_bytes(b"backup bytes")
        self.db = self.real / FILE
        self.lock = self.real / LOCK
        self.key = source_key("applicationSupport", self.real.name, FILE)
        self.writers: list[Writer] = []
        assert str(self.real).startswith(self.tmp.name)

    def tearDown(self):
        for w in self.writers:
            if w.proc.poll() is None:
                w.proc.kill()
                w.proc.wait()
            w.proc.stdout.close()
        self.tmp.cleanup()

    def writer(self, *args) -> Writer:
        w = Writer(self.db, *args)
        self.writers.append(w)
        return w

    def make_db(self, journal="delete", rows=20):
        con = sqlite3.connect(self.db, isolation_level=None)
        con.execute(f"PRAGMA journal_mode={journal}")
        con.execute("CREATE TABLE pairs (id INTEGER PRIMARY KEY, pair INTEGER NOT NULL, half INTEGER NOT NULL, pad BLOB)")
        for n in range(1, rows + 1):
            con.execute("INSERT INTO pairs (pair, half) VALUES (?, 0), (?, 1)", (n, n))
        con.close()

    def source(self, lock=True) -> datacopy.Source:
        return datacopy.Source(file=self.db, app="StandIn", lock=self.lock if lock else None)

    def partial(self) -> Path:
        return datamode.new_partial(self.paths, APP, self.key)

    def copy(self, lock=True, **kw) -> tuple[datacopy.Result, Path]:
        p = self.partial()
        r = datacopy.make_copy(self.source(lock), p, **kw)
        return r, p

    def install(self, lock=True, **kw) -> Path:
        r, p = self.copy(lock, **kw)
        return datamode.install_first(self.paths, APP, self.key, p, r.as_json())

    def refused(self, reason: str, fn, *a, **k) -> Refusal:
        with self.assertRaises(Refusal) as cm:
            fn(*a, **k)
        self.assertEqual(cm.exception.id, reason, cm.exception.as_json())
        return cm.exception

    def no_partials(self):
        return [p.name for p in self.paths.copies_app(APP).glob(".partial-*")]


class CopyTests(Scratch):
    # 12.5 copy test 1
    def test_01_open_app_consistency(self):
        w = self.writer("--lock", str(self.lock))
        time.sleep(0.5)
        r, p = self.copy()
        w.stop()
        self.assertEqual(r.method, "online")
        self.assertEqual(r.integrity, "ok")
        pairs, broken = whole_pairs(p / FILE)
        self.assertGreater(pairs, 0)
        self.assertEqual(broken, 0, "a half pair in the copy")
        self.assertEqual(sorted(x.name for x in p.iterdir()), [FILE], "the copy is one file")

    # 12.5 copy test 2
    def test_02_open_app_write_rule(self):
        w = self.writer("--lock", str(self.lock), "--idle")
        before = listing(self.real)
        self.assertIn(FILE + "-wal", before)
        r, _ = self.copy()
        after = listing(self.real)
        w.stop()
        self.assertEqual(r.method, "online")
        self.assertEqual(sorted(before), sorted(after), "names changed beside the real file")
        for name in before:
            if name.endswith("-shm"):
                continue
            self.assertEqual(before[name], after[name], f"{name} changed")

    # 12.5 copy test 3
    def test_03_closed_clean(self):
        self.make_db()
        self.lock.write_bytes(b"pid 1\n")
        before = listing(self.real)
        r, p = self.copy()
        self.assertEqual(r.method, "file")
        self.assertEqual(listing(self.real), before, "something appeared or changed beside the source")
        for s in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(self.db) + s).exists())
        a = sqlite3.connect(p / FILE).execute("SELECT pair, half FROM pairs ORDER BY id").fetchall()
        self.assertEqual(len(a), 40)

    # 12.5 copy test 4
    def test_04_closed_leftover_wal(self):
        w = self.writer("--lock", str(self.lock))
        time.sleep(0.6)
        w.kill9()
        committed = list(w.pairs)
        self.assertTrue(Path(str(self.db) + "-wal").exists(), "no -wal left by the kill")
        before = listing(self.real)
        r, p = self.copy()
        self.assertEqual(r.method, "file")
        self.assertEqual(listing(self.real), before, "the source or its -wal changed")
        pairs, broken = whole_pairs(p / FILE)
        self.assertEqual(broken, 0)
        have = {x[0] for x in sqlite3.connect(p / FILE).execute("SELECT DISTINCT pair FROM pairs")}
        self.assertTrue(set(committed) <= have, f"{len(set(committed) - have)} committed pairs missing")

    # 12.5 copy test 5 / E1
    def test_05_shared_lock(self):
        self.make_db()
        self.lock.write_bytes(b"pid 4242 started 1\n")
        lock_bytes = self.lock.read_bytes()
        seen = {}

        def try_launch():
            code = ("import fcntl,os,sys\nfd=os.open(sys.argv[1],os.O_RDWR)\n"
                    "try:\n fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);print('got')\nexcept BlockingIOError:print('held')")
            return subprocess.run([sys.executable, "-c", code, str(self.lock)], capture_output=True, text=True).stdout.strip()

        hooks = {"during": lambda: seen.__setitem__("during", try_launch()),
                 "released": lambda: seen.__setitem__("released", try_launch())}
        r, _ = self.copy(hooks=hooks)
        self.assertEqual(r.method, "file")
        self.assertEqual(seen, {"during": "held", "released": "got"})
        self.assertEqual(self.lock.read_bytes(), lock_bytes, "the lock file's bytes changed")

    # 12.5 copy test 6
    def test_06_killed_mid_copy(self):
        self.make_db()
        w = self.writer("--lock", str(self.lock), "--idle")
        work = self.install()  # a good working copy first
        work_hash = sha(work / FILE)
        code = ("import sys; sys.path.insert(0, sys.argv[1])\n"
                "from pathlib import Path\nfrom helper import datacopy\n"
                "src = datacopy.Source(Path(sys.argv[2]), 'StandIn', Path(sys.argv[3]))\n"
                "datacopy.make_copy(src, Path(sys.argv[4]), dev_delay=20)\n")
        p = self.partial()
        helper = subprocess.Popen([sys.executable, "-c", code, str(support.PLUGIN_ROOT), str(self.db), str(self.lock), str(p)])
        time.sleep(2.0)
        helper.send_signal(signal.SIGKILL)
        helper.wait()
        time.sleep(1.0)  # the child sees its parent gone within 0.2 s
        self.assertTrue(p.exists(), "the killed copy left no partial (test did not hit mid-copy)")
        self.assertEqual(sha(work / FILE), work_hash, "the working copy changed")
        self.assertEqual(datamode.sweep_partials(self.paths)["kept"], [str(p)], "a fresh partial was swept")
        old = time.time() - 11 * 60
        for q in [p, *p.iterdir()]:
            os.utime(q, (old, old))
        self.assertEqual(datamode.sweep_partials(self.paths)["swept"], [str(p)])
        w.stop()

    # 12.5 copy test 7
    def test_07_forced_busy(self):
        self.make_db(journal="wal")
        work = self.install()
        work_hash = sha(work / FILE)
        self.writer("--lock", str(self.lock), "--exclusive", "--journal", "delete")
        t = time.monotonic()
        e = self.refused("copy-busy", self.copy)
        self.assertEqual(e.extra["tries"], 3)
        self.assertLess(time.monotonic() - t, 10)
        self.assertEqual(sha(work / FILE), work_hash)
        self.assertEqual(self.no_partials(), [])

    # 12.5 copy test 9: space
    def test_09a_low_space(self):
        self.make_db()
        e = self.refused("copy-no-space", self.copy, free=lambda _p: 1000)
        self.assertEqual(e.extra["freeBytes"], 1000)
        self.assertEqual(e.extra["needBytes"], 2 * self.db.stat().st_size)
        self.assertIn("1.0 KB is free", e.sentence)
        self.assertEqual(self.no_partials(), [])

    # 12.5 copy test 9: size
    def test_09b_sparse_over_1gb(self):
        with open(self.db, "wb") as f:
            f.write(datacopy.HEADER)
            f.truncate(1_100_000_000)
        e = self.refused("copy-large", self.copy)
        self.assertEqual(e.extra["sizeBytes"], 1_100_000_000)
        self.assertEqual(e.extra["buttons"], ["Copy", "Cancel"])
        self.assertIn("1.1 GB", e.sentence)
        self.assertEqual(self.no_partials(), [])

    # 12.5 copy test 9: time / E3 / 14.4 row 42
    def test_09c_throttled_copy_capped_at_30s(self):
        self.make_db(journal="wal")
        self.writer("--lock", str(self.lock), "--exclusive", "--journal", "delete")  # the first try is busy
        child = {}
        t = time.monotonic()
        e = self.refused("copy-too-slow", self.copy, dev_delay=12.0, on_child=lambda pid: child.setdefault("pid", pid))
        took = time.monotonic() - t
        self.assertTrue(29.0 <= took <= 31.0, took)
        with self.assertRaises(ProcessLookupError):
            os.kill(child["pid"], 0)
        self.assertEqual(self.no_partials(), [])
        print(f"\n[cap] stopped after {e.extra['afterS']} s (call {took:.2f} s), child {child['pid']} gone, partial gone, "
              f"load {os.getloadavg()[0]:.1f}")

    # 12.5 copy test 10 (files; folders in test_datamode)
    def test_10_permissions(self):
        self.make_db()
        work = self.install()
        self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
        for f in work.iterdir():
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600, f)

    # 12.5 copy test 11
    def test_11a_no_lock_with_side_files_takes_online_path(self):
        w = self.writer("--idle")
        r, _ = self.copy(lock=False)
        w.stop()
        self.assertEqual(r.method, "online")
        self.assertFalse(r.lock_declared)

    def test_11b_no_lock_no_side_files_plain_copy(self):
        self.make_db()
        r, p = self.copy(lock=False)
        self.assertEqual((r.method, r.integrity), ("file-no-lock", "ok"))
        self.assertEqual(whole_pairs(p / FILE), (20, 0))

    def test_11c_no_lock_racing_writer_caught(self):
        self.make_db()

        def race():
            con = sqlite3.connect(self.db, isolation_level=None)
            con.execute("INSERT INTO pairs (pair, half) VALUES (999, 0)")
            con.close()
            time.sleep(0.01)

        e = self.refused("copy-check-failed", self.copy, lock=False, hooks={"during": race}, pause=0.1)
        self.assertEqual(e.extra["tries"], 3)
        self.assertEqual(self.no_partials(), [])
        # A race on the first try only: the second try passes.
        once = {"n": 0}

        def race_once():
            if once["n"] == 0:
                race()
            once["n"] += 1

        r, _ = self.copy(lock=False, hooks={"during": race_once}, pause=0.1)
        self.assertEqual((r.integrity, r.tries), ("ok", 2))


class AttackTests(Scratch):
    # D1 / 12.7 item 17
    def test_D1_symlinked_wal_or_journal_refused(self):
        self.make_db()
        elsewhere = self.real.parent / "elsewhere"
        elsewhere.write_bytes(b"x")
        for side in ("-wal", "-journal"):
            link = Path(str(self.db) + side)
            link.symlink_to(elsewhere)
            e = self.refused("data-not-a-file", self.copy)
            self.assertIn(side, e.sentence)
            link.unlink()
        self.assertEqual(self.no_partials(), [])

    # D2 / 12.7 item 18
    def test_D2_source_swapped_mid_copy_refused(self):
        self.make_db()
        other = self.real.parent / "other.sqlite"
        sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()

        def swap():
            os.replace(other, self.db)

        e = self.refused("copy-check-failed", self.copy, hooks={"during": swap})
        self.assertEqual(e.extra["detail"], "source swapped")
        self.assertEqual(self.no_partials(), [])

    def test_D2_online_source_swapped_refused(self):
        w = self.writer("--lock", str(self.lock), "--idle")
        other = self.real.parent / "other.sqlite"
        sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
        threading.Timer(0.3, lambda: os.replace(other, self.db)).start()
        e = self.refused("copy-check-failed", self.copy, dev_delay=1.0, pause=0.1)
        self.assertEqual(e.extra["detail"], "source swapped")
        w.stop()

    # D3 / 12.7 item 19
    def test_D3_not_sqlite_refused(self):
        self.db.write_bytes(b"not a database, but long enough to have 16 bytes")
        self.refused("data-not-sqlite", self.copy)
        self.assertEqual(self.no_partials(), [])

    def test_source_shapes(self):
        self.db.mkdir()
        self.refused("data-not-a-file", self.copy)
        self.db.rmdir()
        with self.assertRaises(datacopy.Missing):
            self.copy()
        self.make_db()
        os.chmod(self.db, 0)
        try:
            e = self.refused("copy-unreadable", self.copy)  # "permission denied": today's words (S10-39)
            self.assertEqual(e.sentence, f"I can't read `{self.db.resolve()}`, so I couldn't make a copy.")
        finally:
            os.chmod(self.db, 0o600)

    def test_a_read_macos_refuses_points_to_privacy_and_security(self):
        # S10-39: "operation not permitted" (EPERM) is macOS's privacy protection, not the file's own permissions.
        self.make_db()
        real_open = os.open

        def refusing(path, *a, **k):
            if os.fspath(path) == os.fspath(self.db.resolve()):
                raise PermissionError(errno.EPERM, "Operation not permitted", os.fspath(path))
            return real_open(path, *a, **k)
        with mock.patch.object(datacopy.os, "open", refusing):
            e = self.refused("copy-unreadable", self.copy)
        self.assertEqual(e.sentence, f"macOS didn't let Swift Live Edit read `{self.db.resolve()}`, so I couldn't make a copy. In "
                                     f"System Settings › Privacy & Security, let the app you run Claude Code in read other "
                                     f"apps' data (App Management or Full Disk Access), then run /swift-live-edit:run again.")
        self.assertTrue(e.extra["blockedByMacOS"])

    def test_a_side_file_macos_refuses_is_refused_the_same_way(self):
        self.make_db()
        wal = Path(str(self.db) + "-wal")
        wal.write_bytes(b"")
        real_open = os.open

        def refusing(path, *a, **k):
            if os.fspath(path).endswith("-wal"):
                raise PermissionError(errno.EPERM, "Operation not permitted", os.fspath(path))
            return real_open(path, *a, **k)
        with mock.patch.object(datacopy.os, "open", refusing):
            e = self.refused("copy-unreadable", self.copy)
        self.assertTrue(e.sentence.startswith("macOS didn't let Swift Live Edit read `"), e.sentence)
        self.assertIn("-wal`", e.sentence)
        self.assertEqual(self.no_partials(), [])

    def test_symlinked_source_is_followed_to_its_target(self):
        """C9's other half: a symlinked source resolves; the copy names the target."""
        target_dir = self.real.parent / "live-edit-stand-in-target"
        target_dir.mkdir()
        target = target_dir / FILE
        sqlite3.connect(target).execute("CREATE TABLE t (x)").connection.close()
        self.db.symlink_to(target)
        r, _ = self.copy(lock=False)
        self.assertEqual(r.resolved, os.path.realpath(target))


if __name__ == "__main__":
    unittest.main()


class DamagedCopyTests(Scratch):
    def test_a_copy_too_damaged_to_open_is_refused_not_a_crash(self):
        """Found by copy test 8 (step 8): `integrity_check` could not even run, and `check_copy` raised."""
        self.make_db()
        wreck = lambda: wreck_partial_copy(self.paths.copies_app(APP))  # noqa: E731
        e = self.refused("copy-check-failed", self.copy, hooks={"released": wreck}, pause=0.1)
        self.assertIn("unreadable copy", e.extra["detail"])
        self.assertEqual(self.no_partials(), [])


class PartialLedgerTests(Scratch):
    """`make_copy` removes its partial on any refusal; with the caller's ledger it writes a `removed` line first, so
    `Ledger.live(partial)` is False after (ledger.py). A finished partial stays live until `install_first` renames it."""

    def forgotten(self, p: Path):
        led = Ledger(self.paths)
        self.assertFalse(p.exists())
        self.assertFalse(led.live(p), "the removed partial is still live")
        self.assertEqual([e.get("note") for e in led.entries() if e["path"] == str(p) and e["kind"] == "removed"],
                         ["copy failed"])

    def test_refused_at_open_forgets_the_partial(self):
        self.db.write_bytes(b"not a database, but long enough to have 16 bytes")
        p = self.partial()
        self.refused("data-not-sqlite", datacopy.make_copy, self.source(), p, ledger=Ledger(self.paths))
        self.forgotten(p)

    def test_missing_source_forgets_the_partial(self):
        p = self.partial()
        with self.assertRaises(datacopy.Missing):
            datacopy.make_copy(self.source(), p, ledger=Ledger(self.paths))
        self.forgotten(p)

    def test_refused_after_the_copy_forgets_the_partial(self):
        self.make_db()
        wreck = lambda: wreck_partial_copy(self.paths.copies_app(APP))  # noqa: E731
        p = self.partial()
        self.refused("copy-check-failed", datacopy.make_copy, self.source(), p, hooks={"released": wreck}, pause=0.1,
                     ledger=Ledger(self.paths))
        self.forgotten(p)

    def test_a_good_copy_stays_live_until_installed(self):
        self.make_db()
        led = Ledger(self.paths)
        p = self.partial()
        r = datacopy.make_copy(self.source(), p, ledger=led)
        self.assertTrue(led.live(p), "a finished partial lost its ledger line before install")
        dest = datamode.install_first(self.paths, APP, self.key, p, r.as_json(), led)
        self.assertFalse(led.live(p))
        self.assertTrue(led.live(dest))

    def test_a_broken_ledger_does_not_hide_the_refusal(self):
        self.db.write_bytes(b"not a database, but long enough to have 16 bytes")
        p = self.partial()

        class Broken(Ledger):
            def forget(self, path, why):
                raise OSError("ledger not writable")

        self.refused("data-not-sqlite", datacopy.make_copy, self.source(), p, ledger=Broken(self.paths))
        self.assertFalse(p.exists(), "the partial stayed when the ledger failed")
