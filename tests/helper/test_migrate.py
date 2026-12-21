"""The one-time move of the state folder from the old plugin id. Scratch homes only."""
from __future__ import annotations

import fcntl
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401 - puts the plugin on sys.path
from helper import migrate
from helper.ledger import Ledger
from helper.paths import Paths


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.paths = Paths(home=Path(self.tmp.name).resolve(), plugin_data=Path(self.tmp.name).resolve() / "data")
        self.old = migrate.old_root(self.paths)

    def make_old(self):
        safety = self.old / "apps" / "c1" / "safety" / "k1"
        safety.mkdir(parents=True)
        (safety / "Storage.sqlite").write_bytes(b"precious")
        (safety / "copy.json").write_text(json.dumps({"from": f"{self.old}/x"}))
        (self.old / "state" / "run").mkdir(parents=True)
        (self.old / "apps" / "c1" / "real-data.json").write_text(json.dumps({"safety": f"{safety}/Storage.sqlite"}))
        (self.old / "ledger.jsonl").write_text(json.dumps({"ts": 1, "kind": "dir", "path": f"{self.old}/state"}) + "\n")
        return safety

    def test_it_moves_the_folder_and_keeps_the_safety_copies_as_they_were(self):
        safety = self.make_old()
        inode = (safety / "Storage.sqlite").stat().st_ino
        record = (safety / "copy.json").read_bytes()
        line = migrate.run(self.paths)
        self.assertIn("moved", line)
        self.assertFalse(self.old.exists())
        kept = self.paths.safety_for("c1", "k1")
        self.assertEqual((kept / "Storage.sqlite").read_bytes(), b"precious")
        self.assertEqual((kept / "Storage.sqlite").stat().st_ino, inode)  # moved, not copied
        self.assertEqual((kept / "copy.json").read_bytes(), record)  # nothing under safety/ is rewritten
        self.assertEqual([e["path"] for e in Ledger(self.paths).entries()], [str(self.paths.state)])
        self.assertIn(str(kept), self.paths.real_data_record("c1").read_text())
        self.assertIn("moved", (self.paths.state / "migration.log").read_text())
        self.assertIsNone(migrate.run(self.paths))

    def test_it_refuses_when_both_folders_exist(self):
        self.make_old()
        self.paths.root.mkdir(parents=True)
        (self.paths.root / "ledger.jsonl").write_text("{}\n")
        with self.assertRaises(migrate.Refused) as refused:
            migrate.run(self.paths)
        self.assertIn("`live-edit` holds apps, ledger.jsonl, state (1 safety copy).", str(refused.exception))
        self.assertIn("`swift-live-edit` holds ledger.jsonl (0 safety copies).", str(refused.exception))
        self.assertIn("Delete neither", str(refused.exception))
        self.assertTrue((self.old / "apps" / "c1" / "safety" / "k1" / "Storage.sqlite").exists())
        self.assertEqual((self.paths.root / "ledger.jsonl").read_text(), "{}\n")

    def test_a_new_folder_with_no_files_does_not_block_the_move(self):
        self.make_old()
        (self.paths.state / "run").mkdir(parents=True)
        (self.paths.root / ".DS_Store").write_bytes(b"x")
        self.assertIn("moved", migrate.run(self.paths))
        self.assertTrue((self.paths.safety_for("c1", "k1") / "Storage.sqlite").exists())

    def test_a_link_in_the_new_folder_is_not_empty(self):
        self.make_old()
        self.paths.root.mkdir(parents=True)
        (self.paths.root / "apps").symlink_to(self.old / "apps")
        with self.assertRaises(migrate.Refused):
            migrate.run(self.paths)
        self.assertTrue((self.paths.root / "apps").is_symlink())

    def test_records_escaped_by_json_are_rewritten_under_a_non_ascii_home(self):
        home = Path(self.tmp.name).resolve() / "jo\u00e3o"
        self.paths = Paths(home=home, plugin_data=home / "data")
        self.old = migrate.old_root(self.paths)
        self.make_old()
        migrate.run(self.paths)
        record = json.loads(self.paths.real_data_record("c1").read_text())
        self.assertEqual(record["safety"], str(self.paths.safety_for("c1", "k1") / "Storage.sqlite"))
        self.assertEqual(json.loads(self.paths.ledger.read_text())["path"], str(self.paths.state))

    def test_two_at_once_move_it_once_and_neither_fails(self):
        code = ("import sys, time\nfrom pathlib import Path\nsys.path.insert(0, sys.argv[1])\n"
                "from helper import migrate\nfrom helper.paths import Paths\n"
                "h = Path(sys.argv[2])\np = Paths(home=h, plugin_data=h / 'data')\n"
                "time.sleep(max(0, float(sys.argv[3]) - time.time()))\nprint(migrate.run(p) or '')\n")
        plugin = str(Path(migrate.__file__).resolve().parent.parent)
        for i in range(8):
            home = Path(self.tmp.name).resolve() / f"h{i}"
            self.paths = Paths(home=home, plugin_data=home / "data")
            self.old = migrate.old_root(self.paths)
            self.make_old()
            at = str(time.time() + 0.3)
            runs = [subprocess.Popen([sys.executable, "-B", "-c", code, plugin, str(home), at], stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True) for _ in range(2)]
            said = [p.communicate(timeout=60) for p in runs]
            self.assertEqual([p.returncode for p in runs], [0, 0], [e for _, e in said])
            self.assertEqual(sum("moved" in out for out, _ in said), 1, said)

    def test_the_old_helper_cannot_start_while_the_folder_moves(self):
        self.make_old()
        lock = self.old / "state" / "run" / "helper.lock"
        rename, seen = os.rename, []

        def moving(a, b):
            fd = os.open(lock, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append("taken")
            except OSError:
                seen.append("held")
            finally:
                os.close(fd)
            rename(a, b)

        with mock.patch("os.rename", moving):
            migrate.run(self.paths)
        self.assertEqual(seen, ["held"])

    def test_a_move_waits_for_the_one_before_it(self):
        self.make_old()
        fd = os.open(self.paths.root.parent, os.O_RDONLY)
        fcntl.flock(fd, fcntl.LOCK_EX)
        t = threading.Thread(target=migrate.run, args=(self.paths,))
        t.start()
        t.join(0.5)
        self.assertTrue(self.old.is_dir())
        os.close(fd)
        t.join(30)
        self.assertFalse(self.old.exists())

    def test_it_refuses_while_the_old_app_is_open(self):
        self.make_old()
        app = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(app.wait)
        self.addCleanup(app.kill)
        (self.old / "state" / "run" / "app.json").write_text(json.dumps({"pid": app.pid, "executable": "/bin/sleep"}))
        with self.assertRaises(migrate.Refused):
            migrate.run(self.paths)
        self.assertTrue(self.old.is_dir())

    def test_an_unreadable_process_record_is_not_a_crash(self):
        self.make_old()
        (self.old / "state" / "run" / "app.json").write_text("[]")
        self.assertIn("moved", migrate.run(self.paths))

    def test_a_new_helpers_stopped_is_corrected_while_the_old_one_runs(self):
        self.make_old()
        script = Path(migrate.__file__).resolve().parent.parent / "scripts" / "stop"
        checked = runpy.run_path(str(script), run_name="stop_script")["checked"]
        reply = {"ok": True, "line": "Stopped."}
        self.assertEqual(checked(self.paths, reply), reply)
        fd = os.open(self.old / "state" / "run" / "helper.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertFalse(checked(self.paths, reply)["ok"])
        self.assertIn("/live-edit:stop", checked(self.paths, reply)["line"])

    def test_stop_does_not_say_stopped_while_the_old_helper_runs(self):
        self.make_old()
        fd = os.open(self.old / "state" / "run" / "helper.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        script = Path(migrate.__file__).resolve().parent.parent / "scripts" / "stop"
        env = dict(os.environ, LIVE_EDIT_DEV="1", LIVE_EDIT_DEV_HOME=str(self.paths.home), PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, str(script), "--data", str(self.paths.plugin_data)], env=env,
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("/live-edit:stop", json.loads(out.stdout)["line"])

    def test_it_refuses_while_the_old_helper_runs(self):
        self.make_old()
        fd = os.open(self.old / "state" / "run" / "helper.lock", os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaises(migrate.Refused):
            migrate.run(self.paths)
        self.assertTrue(self.old.is_dir())
        self.assertFalse(self.paths.root.exists())

    def test_it_finishes_an_interrupted_move(self):
        self.make_old()
        self.old.rename(self.paths.root)
        self.assertIn("interrupted", migrate.run(self.paths))
        self.assertNotIn(f"{self.old}/", self.paths.ledger.read_text())

    def test_nothing_to_do_creates_nothing(self):
        self.assertIsNone(migrate.run(self.paths))
        self.assertFalse(self.paths.root.exists())


if __name__ == "__main__":
    unittest.main()
