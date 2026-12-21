"""Slice 10 step 7a: proof 7's harness, on scratch programs (`tests/helper/sandbox_harness.py`).

Killed on a read, killed on a write, not killed on an existence check, not killed when the private copy is read. Every
file is in a scratch folder. `LIVE_EDIT_BUILD_SAMPLE=1` also builds the sample app's `sandbox-off` variant and starts it
under the harness on a scratch home, with the real Application Support denied, as 7b's proof 7 will.
"""
import hashlib
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from tests.helper.sandbox_harness import Guard, available, profile_text
from helper.config import DataSection

PY = [sys.executable, "-I", "-c"]


def digest(folder: Path) -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()}


@unittest.skipUnless(available(), "no /usr/bin/sandbox-exec")
class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()  # under /var/folders, a link to /private/var: the guard resolves it
        root = Path(self.tmp.name)
        self.real = root / "real"
        self.private = root / "private"
        self.real.mkdir()
        self.private.mkdir()
        for folder, words in ((self.real, b"real data"), (self.private, b"private copy")):
            con = sqlite3.connect(folder / "default.store")
            con.execute("CREATE TABLE ZNOTE (Z_PK INTEGER PRIMARY KEY, ZTITLE VARCHAR)")
            con.execute("INSERT INTO ZNOTE VALUES (1, ?)", (words.decode(),))
            con.commit()
            con.close()
        (self.real / "notes.txt").write_bytes(b"real data")
        (self.private / "notes.txt").write_bytes(b"private copy")
        self.before = digest(self.real)
        self.guard = Guard.write(root / "guard.sb", folders=[self.real])

    def tearDown(self):
        # Whatever ran, the real folder is as it was: nothing written, nothing added.
        self.assertEqual(digest(self.real), self.before)
        self.assertEqual(sorted(p.name for p in self.real.iterdir()), ["default.store", "notes.txt"])
        self.tmp.cleanup()

    def run_py(self, code: str, guard: Guard | None = None):
        return (guard or self.guard).run(PY + [code], capture_output=True, text=True, timeout=30)

    def test_killed_on_a_read(self):
        r = self.guard.run(["/bin/cat", str(self.real / "notes.txt")], capture_output=True, timeout=30)
        self.assertTrue(self.guard.killed(r.returncode), r)
        self.assertEqual(r.stdout, b"")

    def test_killed_on_a_database_open(self):
        r = self.run_py(f"import sqlite3; print('opening'); sqlite3.connect('file:{self.real / 'default.store'}?mode=ro', "
                        "uri=True).execute('SELECT * FROM ZNOTE').fetchall(); print('read')")
        self.assertTrue(self.guard.killed(r.returncode), r)
        self.assertNotIn("read", r.stdout)

    def test_killed_on_a_write(self):
        for argv in (["/usr/bin/touch", str(self.real / "new")],
                     PY + [f"open({str(self.real / 'notes.txt')!r}, 'a').write('x')"],
                     ["/bin/rm", str(self.real / "notes.txt")],
                     ["/bin/mkdir", str(self.real / "sub")]):
            with self.subTest(argv[-1]):
                r = self.guard.run(argv, capture_output=True, timeout=30)
                self.assertTrue(self.guard.killed(r.returncode), r)

    def test_killed_on_a_listing(self):
        r = self.guard.run(["/bin/ls", str(self.real)], capture_output=True, timeout=30)
        self.assertTrue(self.guard.killed(r.returncode), r)

    def test_not_killed_on_an_existence_check(self):
        for argv in (["/bin/test", "-e", str(self.real / "default.store")],
                     ["/usr/bin/stat", "-f", "%z", str(self.real / "notes.txt")],
                     PY + [f"import os; assert os.path.exists({str(self.real / 'default.store')!r}); "
                           f"assert not os.path.exists({str(self.real / 'gone')!r}); "
                           f"os.stat({str(self.real / 'notes.txt')!r})"]):
            with self.subTest(argv[0]):
                r = self.guard.run(argv, capture_output=True, timeout=30)
                self.assertEqual(r.returncode, 0, r)

    def test_not_killed_when_the_private_copy_is_read(self):
        r = self.run_py(f"import sqlite3; c = sqlite3.connect({str(self.private / 'default.store')!r}); "
                        "print(c.execute('SELECT ZTITLE FROM ZNOTE').fetchone()[0]); "
                        "c.execute(\"INSERT INTO ZNOTE VALUES (2, 'edit')\"); c.commit(); "
                        f"print(open({str(self.private / 'notes.txt')!r}).read())")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split(), ["private", "copy", "private", "copy"])

    def test_the_same_process_lives_until_it_touches_the_real_folder(self):
        r = self.run_py(f"import os; print(os.path.exists({str(self.real / 'notes.txt')!r}), flush=True); "
                        f"print(open({str(self.private / 'notes.txt')!r}).read(), flush=True); "
                        f"open({str(self.real / 'notes.txt')!r}).read(); print('after', flush=True)")
        self.assertTrue(self.guard.killed(r.returncode), r)
        self.assertEqual(r.stdout.splitlines(), ["True", "private copy"])

    def test_a_link_is_no_way_round(self):
        link = self.private / "link.store"
        link.symlink_to(self.real / "default.store")
        r = self.guard.run(["/bin/cat", str(link)], capture_output=True, timeout=30)
        self.assertTrue(self.guard.killed(r.returncode), r)
        link.unlink()

    def test_the_folder_named_through_a_link(self):
        # tempfile gives /var/folders/…, a link to /private/var/…: the guard names the real path, the program either one.
        self.assertTrue(self.guard.folders[0].startswith("/private/"), self.guard.folders)
        unresolved = Path(str(self.real).replace("/private/var/", "/var/", 1))
        r = self.guard.run(["/bin/cat", str(unresolved / "notes.txt")], capture_output=True, timeout=30)
        self.assertTrue(self.guard.killed(r.returncode), r)

    def test_files_named_one_by_one(self):
        # A file with no folder of its own (`default.store` directly in Application Support): it and its side files are
        # denied, the folder's other files aren't.
        guard = Guard.write(Path(self.tmp.name) / "files.sb", files=[self.real / "default.store"])
        self.assertEqual([Path(f).name for f in guard.files],
                         ["default.store", "default.store-wal", "default.store-shm", "default.store-journal"])
        self.assertTrue(guard.killed(guard.run(["/bin/cat", str(self.real / "default.store")],
                                               capture_output=True).returncode))
        self.assertTrue(guard.killed(guard.run(["/usr/bin/touch", str(self.real / "default.store-wal")],
                                               capture_output=True).returncode))
        self.assertEqual(guard.run(["/bin/cat", str(self.real / "notes.txt")], capture_output=True).stdout, b"real data")

    def test_the_kill_is_sigkill(self):
        r = self.guard.run(["/bin/cat", str(self.real / "notes.txt")], capture_output=True, timeout=30)
        self.assertEqual(r.returncode, -signal.SIGKILL)
        # The profile says so; any other signal there only refuses the read (seen 17 Dec 2026), so there's no option.
        self.assertIn("(with send-signal SIGKILL)", self.guard.profile.read_text())

    def test_the_pid_is_the_programs(self):
        p = self.guard.popen(PY + ["import os, time; print(os.getpid(), flush=True); time.sleep(5)"],
                             stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(int(p.stdout.readline()), p.pid)
        finally:
            p.kill()
            p.wait()
            p.stdout.close()


class ProfileTests(unittest.TestCase):
    def test_refuses_an_empty_guard(self):
        with self.assertRaises(ValueError):
            profile_text([], [])

    def test_quotes_and_backslashes(self):
        self.assertIn('(subpath "/a \\"b\\" \\\\c")', profile_text(['/a "b" \\c'], []))

    def test_for_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            profile = Path(tmp) / "p.sb"
            support_dir = os.path.realpath(home) + "/Library/Application Support"
            # No folder: the file and its side files, never all of Application Support unless `strict`.
            guard = Guard.for_data(profile, DataSection(none=False, file="default.store", redirect="home"), home)
            self.assertEqual(guard.folders, [])
            self.assertEqual(guard.files[0], support_dir + "/default.store")
            strict = Guard.for_data(profile, DataSection(none=False, file="default.store", redirect="home"), home,
                                    strict=True)
            self.assertEqual(strict.folders, [support_dir])
            # A folder: the folder. A lock: the lock too.
            guard = Guard.for_data(profile, DataSection(none=False, folder="Ordinary", file="Ordinary.sqlite",
                                                        lock="o.lock"), home)
            self.assertEqual((guard.folders, guard.files[0]), ([support_dir + "/Ordinary"],
                                                               support_dir + "/Ordinary/o.lock"))
            # A sandboxed app: its container, whole.
            boxed = DataSection(none=False, file="default.store", base="container", redirect="home",
                                bundle_id=sample_app.BUNDLE_ID)
            guard = Guard.for_data(profile, boxed, home)
            self.assertIn(os.path.realpath(home) + f"/Library/Containers/{sample_app.BUNDLE_ID}", guard.folders)
            self.assertTrue(guard.files[0].endswith(f"{sample_app.BUNDLE_ID}/Data/Library/Application Support/default.store"))
            self.assertIn("(with send-signal SIGKILL)", profile.read_text())


@unittest.skipUnless(os.environ.get("LIVE_EDIT_BUILD_SAMPLE") == "1" and shutil.which("xcodebuild") and available(),
                     "builds and starts the sample app: LIVE_EDIT_BUILD_SAMPLE=1")
class SampleAppTests(unittest.TestCase):
    """Ready for 7b: the sample app's `sandbox-off` variant (a plain build, no guard, no Swift Live Edit), started under the
    harness with its home moved to a scratch folder. With the real Application Support denied whole, it makes its store in
    the scratch home and lives: its real data isn't reached, or the profile would have killed it first. With the scratch
    home's store denied instead, the profile kills it: the harness bites on a real SwiftData open. Only checks that a file
    exists are made in the real folders."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="sandbox-sample-"))
        src = sample_app.make("sandbox-off", cls.tmp / "src")
        r = subprocess.run(["xcodebuild", "-project", str(src / "Ordinary.xcodeproj"), "-scheme", "Ordinary",
                            "-configuration", "Debug", "-derivedDataPath", str(cls.tmp / "dd"), "build"],
                           capture_output=True, text=True, timeout=900)
        if "** BUILD SUCCEEDED **" not in r.stdout:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            raise AssertionError(r.stdout[-2000:])
        cls.exe = cls.tmp / "dd" / "Build" / "Products" / "Debug" / "Ordinary.app" / "Contents" / "MacOS" / "Ordinary"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def start(self, guard: Guard, name: str):
        """Start the app under `guard` on a new scratch home; wait for its store or its end (30 s). Returns the process's
        end code (`None` if it still ran and was stopped here by SIGTERM) and the scratch store's path."""
        home = self.tmp / name
        (home / "Library" / "Application Support").mkdir(parents=True)
        store = home / "Library" / "Application Support" / "default.store"
        env = {**os.environ, "HOME": str(home), "CFFIXED_USER_HOME": str(home)}
        log_path = self.tmp / f"{name}.log"
        with open(log_path, "w") as log:
            p = guard.popen([str(self.exe)], env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=True)
            try:
                deadline = time.time() + 30
                while time.time() < deadline and p.poll() is None and not store.exists():
                    time.sleep(0.25)
                time.sleep(2)  # the welcome notes are written after the store opens
                code = p.poll()
            finally:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(10)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
        return code, store, log_path.read_text()[-2000:]

    def test_the_sample_app_runs_under_the_harness_on_a_scratch_home(self):
        real_home = Path.home()
        real_store = real_home / "Library" / "Application Support" / "default.store"
        existed = real_store.exists()  # existence only, never opened
        guard = Guard.for_data(self.tmp / "real.sb", DataSection(none=False, file="default.store", redirect="home"),
                               real_home, strict=True)
        code, store, log = self.start(guard, "home")
        self.assertIsNone(code, f"the app ended ({code}): {log}")
        self.assertTrue(store.exists(), "the app made no store in the scratch home")
        self.assertEqual(real_store.exists(), existed)

    def test_the_harness_kills_it_on_the_store_it_opens(self):
        # The counter-check, on scratch data only: the guard names the scratch home's store, as proof 7 names the real one.
        home = self.tmp / "guarded"
        guard = Guard.for_data(self.tmp / "guarded.sb", DataSection(none=False, file="default.store", redirect="home"),
                               home)
        code, store, log = self.start(guard, "guarded")
        self.assertTrue(guard.killed(code), f"not killed by the profile ({code}): {log}")
        self.assertFalse(store.exists(), "the store was made before the kill")


if __name__ == "__main__":
    unittest.main()
