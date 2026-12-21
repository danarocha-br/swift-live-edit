"""The kill path, on the stand-in app only (plan step 6). Never on Tidepool's real folder."""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import wait_for
from helper import datacheck

OPENER = Path(__file__).resolve().parent / "fixtures" / "open_and_wait.swift"


def build_stand_in(out: Path) -> Path:
    exe = out / "stand-in"
    subprocess.run(["/usr/bin/swiftc", "-O", str(OPENER), "-o", str(exe)], check=True,
                   capture_output=True)
    return exe


class DataCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.exe = build_stand_in(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_stand_in(self, open_path: Path, delay="0.6"):
        log = self.base / f"out-{time.time()}.txt"
        p = subprocess.Popen([str(self.exe)], env={"STANDIN_OPEN": str(open_path), "STANDIN_DELAY": delay},
                             stdout=open(log, "w"), stderr=subprocess.STDOUT)
        return p, log

    def test_a_real_file_open_is_killed_quickly(self):
        real_base = self.base / "AppSupport"
        (real_base / "StandInData").mkdir(parents=True)
        private = self.base / "private"
        private.mkdir()
        p, out = self.run_stand_in(real_base / "StandInData" / "standin.sqlite")
        killed = []
        w = datacheck.watch(p.pid, home=self.base, folder_name="StandInData", private_folder=private,
                            data_file="standin.sqlite", log=self.base / "lsof-kill.jsonl", app_name="StandIn",
                            real_base=real_base, on_kill=killed.append)
        p.wait(timeout=15)
        self.assertEqual(p.returncode, -9)
        wait_for(lambda: killed)  # the watcher's thread reports just after the kill
        self.assertEqual(killed[0].id, "real-file-open")
        opened = float(out.read_text().split(" at ")[1].split()[0])
        rows = [json.loads(l) for l in open(self.base / "lsof-kill.jsonl")]
        kill_row = next(r for r in rows if r["event"] == "killed")
        latency = kill_row["t"] - opened
        print(f"\n[kill path] opened→killed {latency * 1000:.0f} ms, looks {w.looks}")
        # Killed by the first look that could see the file: at most one look already under way (0.05 s of slack for its row's
        # timestamp) may miss it. Counted in looks, not seconds, because how long `lsof` takes depends on the machine's load.
        missed = [r for r in rows if r["event"] == "look" and not r["real"] and r["t"] > opened + 0.05]
        self.assertLessEqual(len(missed), 1)
        # And the looks were the fast ones: the interval itself, and a time the slow interval couldn't meet.
        self.assertLessEqual(datacheck.FAST, 0.25)
        self.assertLess(latency, datacheck.SLOW / 2)
        self.assertNotIn("exited normally", out.read_text())

    def test_the_private_file_confirms_and_nothing_is_killed(self):
        real_base = self.base / "AppSupport2"
        (real_base / "StandInData").mkdir(parents=True)
        private = self.base / "private2"
        private.mkdir()
        p, _ = self.run_stand_in(private / "standin.sqlite", delay="0.3")
        w = datacheck.watch(p.pid, home=self.base, folder_name="StandInData", private_folder=private,
                            data_file="standin.sqlite", log=self.base / "lsof-ok.jsonl", app_name="StandIn",
                            real_base=real_base)
        self.assertTrue(w.wait_confirmed(10))
        self.assertIsNone(w.killed)
        w.stop()
        p.terminate()
        p.wait(timeout=5)

    def test_folder_compare_ignores_case(self):
        prefix = datacheck.real_folder(Path("/Users/x"), "Tidepool", base=Path("/tmp"))
        self.assertTrue("/private/tmp/tidepool/tidepool.sqlite".startswith(prefix) or
                        "/tmp/tidepool/tidepool.sqlite".startswith(prefix))


if __name__ == "__main__":
    unittest.main()


class SymlinkedFolderTests(DataCheckTests):
    """E7 (slice 3 step 11): a real folder that is a symlink still counts, through its resolved path."""

    def test_open_through_a_symlinked_real_folder_is_killed(self):
        target = self.base / "elsewhere-target"
        target.mkdir(exist_ok=True)
        support_dir = self.base / "SupportLink"
        support_dir.mkdir(exist_ok=True)
        link = support_dir / "StandInLinked"
        if not link.exists():
            link.symlink_to(target)
        private = self.base / "private-link"
        private.mkdir(exist_ok=True)
        p, _ = self.run_stand_in(link / "standin.sqlite", delay="0.4")
        w = datacheck.watch(p.pid, home=self.base, folder_name="StandInLinked", private_folder=private,
                            data_file="standin.sqlite", log=self.base / "lsof-link.jsonl", app_name="StandIn",
                            real_base=support_dir)
        end = time.time() + 5
        while time.time() < end and not w.killed:
            time.sleep(0.05)
        w.stop()
        if p.poll() is None:
            p.kill()
        p.wait()
        self.assertIsNotNone(w.killed, "a real file opened through a symlinked folder was not seen")
