"""Plan 4 step 3: `/swift-live-edit:uninstall` on scratch state (rules 20, 21). A scratch home, a scratch plugin data folder and a
scratch InjectionNext defaults domain `live-edit.test.<random>`, deleted at the end. Never the real domain, never real /tmp.

Spec 12.10 items 7-11, 14.4 rows 73-74, and the dry run."""
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import pins
from helper.ledger import Ledger, ensure_state_folders
from helper.paths import Paths
from helper.uninstall import Uninstall

SCRIPT = support.PLUGIN_ROOT / "scripts" / "uninstall"


def defaults(*a):
    return subprocess.run(["/usr/bin/defaults", *a], capture_output=True, text=True)


def export(domain: str) -> bytes:
    """The domain as `defaults export` writes it to a file (binary), the way the backup was made."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "x.plist"
        subprocess.run(["/usr/bin/defaults", "export", domain, str(f)], capture_output=True)
        return f.read_bytes() if f.exists() else b""


class Scratch:
    """A whole Swift Live Edit install in a scratch folder, every item recorded in the ledger as the product records it."""

    def __init__(self, safety: int = 2):
        self.tmp = Path(tempfile.mkdtemp(prefix="live-edit-uninstall-test-")).resolve()
        self.domain = f"live-edit.test.{secrets.token_hex(4)}"
        assert self.domain != pins.DOMAIN
        self.paths = Paths(home=self.tmp / "home", plugin_data=self.tmp / "pdata")
        p, L = self.paths, Ledger(self.paths)
        ensure_state_folders(p, L)
        # The domain before Swift Live Edit, then the backup, then Swift Live Edit's own writes (as injection.clear_stale does).
        defaults("write", self.domain, "before", "-string", "spike value")
        pins.backup_defaults(p, L, domain=self.domain)
        self.before = p.injection_defaults_backup.read_bytes()
        defaults("write", self.domain, "HotReloadingBuildLogsDir", "-string", str(self.tmp / "logs"))
        defaults("write", self.domain, "mcpServer", "-bool", "YES")
        for name in ("helper.json", "turns.jsonl", "pin.json"):
            L.record("file", p.state / name)
            (p.state / name).write_text("{}")
        L.record("pin", p.injection_dir)
        (p.injection_dir / "InjectionNext.app" / "Contents").mkdir(parents=True)
        (p.injection_dir / "InjectionNext.zip").write_bytes(b"z" * 100)
        gen = p.root / "tools" / "live-edit-gen" / "0.3.0-abc"
        L.make_dir(gen, kind="tool")
        (gen / "live-edit-gen").write_bytes(b"x" * 1000)
        self.wt = self.tmp / "worktree"
        (self.wt / ".git").mkdir(parents=True)
        (self.wt / "App.swift").write_text("// the app's own file\n")
        L.make_dir(p.worktree_dir(self.wt) / "gen")
        dev = p.dev_dir(self.wt)
        L.make_dir(dev.parent, kind="derived-data")
        L.make_dir(dev, kind="derived-data")
        L.make_dir(p.copy_dir(self.wt), kind="copy")
        (p.copy_dir(self.wt) / "App.swift").write_text("// tagged\n")
        L.make_dir(p.derived_data(self.wt), kind="derived-data")
        L.make_dir(self.wt / ".build" / "index-build")
        self.tmpfile = self.tmp / "tmp" / "InjectionNext-control.sock"
        self.tmpfile.parent.mkdir()
        L.record("tmp", self.tmpfile)
        self.tmpfile.write_text("")
        self.gone_wt = self.tmp / "gone-worktree"
        L.record("dir", self.gone_wt / ".build" / "index-build")  # 12.10 item 9: a worktree that no longer exists
        # The copies folder: a working copy with the app's own Backups/, a keyed copy, a -none folder, a partial.
        app = p.copies_app("StandIn")
        for key in ("aaaaaaaaaaaa", "bbbbbbbbbbbb"):
            L.make_dir(p.copies_for("StandIn", key))
            (p.copies_for("StandIn", key) / "x.sqlite").write_bytes(b"s" * 2048)
            (p.copies_for("StandIn", key) / "copy.json").write_text("{}")
        L.make_dir(p.copies_for("StandIn", "aaaaaaaaaaaa") / "Backups")
        (p.copies_for("StandIn", "aaaaaaaaaaaa") / "Backups" / "b1.sqlite").write_bytes(b"b" * 512)
        L.make_dir(p.none_for("StandIn", "cccccccccccc"))
        L.record("tmp", app / ".partial-aaaaaaaaaaaa-1")
        (app / ".partial-aaaaaaaaaaaa-1").mkdir()
        # Per-clone records and the safety copies.
        clone = "0123456789ab"
        L.make_dir(p.apps_dir(clone))
        (p.apps_dir(clone) / "cloud.json").write_text("{}")
        if safety:
            sf = p.safety_for(clone, "aaaaaaaaaaaa")
            L.make_dir(sf)
            for i in range(safety):
                f = sf / f"2026111{i}-120000.sqlite"
                L.record("file", f)
                f.write_bytes(b"q" * 4096)
                f.with_suffix(".json").write_text(json.dumps({"madeAtLocal": f"2026-11-1{i} 12:00:00", "source": "applicationSupport/live-edit-stand-in/x.sqlite"}))
        # Things Swift Live Edit didn't make, beside its own: never deleted.
        self.decoys = [self.tmp / "home" / "Library" / "Developer" / "other-tool" / "keep.txt",
                       self.tmp / "home" / "Library" / "Application Support" / "Other" / "keep.txt",
                       self.tmp / "pdata" / "options.json"]
        for d in self.decoys:
            d.parent.mkdir(parents=True, exist_ok=True)
            d.write_text("not Swift Live Edit's")

    def stop_ok(self):
        return {"ok": True, "line": "Stopped."}

    def u(self, **kw) -> Uninstall:
        return Uninstall(self.paths, self.domain, kw.pop("stop_fn", self.stop_ok), **kw)

    def script(self, *args, pause=None):
        env = {**os.environ, "LIVE_EDIT_DEV": "1", "LIVE_EDIT_DEV_HOME": str(self.paths.home)}
        argv = [sys.executable, str(SCRIPT), "--data", str(self.paths.plugin_data), "--domain", self.domain, *args]
        if pause is None:
            r = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=120)
            return json.loads(r.stdout.strip().splitlines()[-1])
        proc = subprocess.Popen(argv + ["--pause-after", str(pause)], stdout=subprocess.PIPE, text=True, env=env)
        line = proc.stdout.readline()
        os.kill(proc.pid, signal.SIGKILL)  # the test's SIGKILL, at the end of step `pause`
        proc.wait()
        return json.loads(line) if line.strip() else {}

    def tree(self) -> set[str]:
        return {str(Path(dp, n).relative_to(self.tmp)) for dp, dns, fns in os.walk(self.tmp) for n in dns + fns}

    def cleanup(self):
        defaults("delete", self.domain)
        # `defaults delete` leaves an empty plist behind; this scratch domain's file goes too (rule 21).
        f = Path.home() / "Library" / "Preferences" / f"{self.domain}.plist"
        if re.fullmatch(r"Swift Live Edit\.test\.[0-9a-f]{8}", self.domain) and f.is_file() and not f.is_symlink():
            f.unlink()
        shutil.rmtree(self.tmp, ignore_errors=True)


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.s = Scratch()

    def tearDown(self):
        self.s.cleanup()

    def assert_decoys(self):
        for d in self.s.decoys:
            self.assertTrue(d.exists(), f"{d} was deleted")
        self.assertTrue((self.s.wt / "App.swift").exists())

    # 12.10 item 7

    def test_item7_no_answer_deletes_nothing(self):
        before = self.s.tree()
        out = self.s.u().run(None)
        self.assertTrue(out["ask"])
        self.assertEqual(len(out["safety"]), 2)
        self.assertEqual(self.s.tree(), before)
        self.assertEqual(export(self.s.domain).count(b"mcpServer"), 1)  # not restored either

    def test_item7_keep_leaves_only_the_safety_copies(self):
        out = self.s.u().run("keep")
        self.assertTrue(out["ok"], out)
        root = self.s.paths.root
        left = {str(Path(dp, n).relative_to(root)) for dp, dns, fns in os.walk(root) for n in dns + fns}
        self.assertEqual(left, {"apps", "apps/0123456789ab", "apps/0123456789ab/safety", "apps/0123456789ab/safety/aaaaaaaaaaaa",
                                "apps/0123456789ab/safety/aaaaaaaaaaaa/20261110-120000.sqlite",
                                "apps/0123456789ab/safety/aaaaaaaaaaaa/20261110-120000.json",
                                "apps/0123456789ab/safety/aaaaaaaaaaaa/20261111-120000.sqlite",
                                "apps/0123456789ab/safety/aaaaaaaaaaaa/20261111-120000.json"})
        self.assertIn(str(root / "apps" / "0123456789ab" / "safety"), out["line"])
        self.assertFalse(self.s.paths.copies.exists())
        self.assert_decoys()

    def test_item7_delete_leaves_nothing(self):
        out = self.s.u().run("delete")
        self.assertTrue(out["ok"], out)
        self.assertFalse(self.s.paths.state.exists())
        self.assertFalse(self.s.paths.root.exists())
        self.assertFalse(self.s.paths.dev_dir(self.s.wt).parent.exists())
        self.assertFalse((self.s.wt / ".build" / "index-build").exists())
        self.assertFalse(self.s.tmpfile.exists())
        self.assert_decoys()
        self.assertIn("claude plugin uninstall swift-live-edit", out["line"])
        self.assertIn(f"defaults delete {self.s.domain}", out["line"])

    def test_item7_an_unrecognised_top_level_file_is_left_and_reported(self):
        odd = self.s.paths.root / "notes.txt"
        odd.write_text("mine")
        out = self.s.u().run("delete")
        self.assertTrue(odd.exists())
        self.assertTrue(self.s.paths.root.is_dir())
        self.assertIn(str(odd), out["left"])
        self.assertIn("notes.txt", out["line"])

    # 12.10 item 8, 14.4 row 73

    def test_item8_killed_after_each_step_resumes_and_finishes(self):
        for step in range(1, 8):
            s = Scratch()
            try:
                paused = s.script("--answer", "delete", pause=step)
                self.assertEqual(paused.get("paused"), step, f"step {step}: {paused}")
                again = s.script() if s.safety_copies_left() else None
                if again is not None:
                    self.assertTrue(again.get("ask"), f"a resume after step {step} must ask again while a safety copy exists")
                out = s.script("--answer", "delete")
                self.assertTrue(out["ok"], f"step {step}: {out}")
                self.assertFalse(s.paths.root.exists(), f"step {step}")
                self.assertEqual(export(s.domain), s.before, f"step {step}: the domain is not byte-identical")
                for d in s.decoys:
                    self.assertTrue(d.exists())
            finally:
                s.cleanup()

    def test_row73_a_kill_after_step5_still_restores_the_defaults_on_resume(self):
        paused = self.s.script("--answer", "keep", pause=5)
        self.assertEqual(paused.get("paused"), 5)
        self.assertTrue(self.s.paths.injection_defaults_backup.exists())  # kept past step 5 (G5 a)
        defaults("write", self.s.domain, "mcpServer", "-bool", "YES")  # something wrote the domain again meanwhile
        out = self.s.script("--answer", "keep")
        self.assertTrue(out["ok"], out)
        self.assertEqual(export(self.s.domain), self.s.before)

    # 12.10 items 9, 10; 14.4 row 74

    def test_item9_a_missing_worktree_is_skipped_and_reported(self):
        out = self.s.u().run("delete")
        self.assertIn(str(self.s.gone_wt / ".build" / "index-build"), out["missing"])
        self.assertIn("already gone", out["line"])

    def test_item10_the_domain_is_byte_identical_to_its_backup(self):
        self.assertNotEqual(export(self.s.domain), self.s.before)
        self.s.u().run("delete")
        self.assertEqual(export(self.s.domain), self.s.before)

    def test_row74_no_copies_folder_and_no_backups_after_delete(self):
        self.s.u().run("delete")
        self.assertFalse(self.s.paths.copies.exists())
        self.assertTrue(self.s.paths.plugin_data.exists())  # Claude's own folder: `claude plugin uninstall` removes it
        self.assertTrue(self.s.decoys[2].exists())

    def test_a_domain_that_did_not_exist_is_deleted_again(self):
        s = Scratch(safety=0)
        try:
            defaults("delete", s.domain)
            s.paths.injection_defaults_backup.unlink()
            pins.backup_defaults(s.paths, domain=s.domain)  # records "absent"
            defaults("write", s.domain, "mcpServer", "-bool", "YES")
            out = s.u().run(None)  # no safety copies: nothing to ask
            self.assertTrue(out["ok"], out)
            import plistlib
            self.assertEqual(plistlib.loads(export(s.domain)) if export(s.domain) else {}, {})  # `delete` leaves it empty
        finally:
            s.cleanup()

    def test_the_app_that_will_not_close_stops_uninstall_at_step_2(self):
        before = self.s.tree()
        out = self.s.u(stop_fn=lambda: {"ok": False, "refused": True, "line": "StandIn didn't close within 30 s, so nothing else was stopped."}).run("keep")
        self.assertFalse(out["ok"])
        self.assertIn("Uninstall stopped here", out["line"])
        self.assertEqual(self.s.tree(), before)

    def test_the_domain_is_required(self):
        with self.assertRaises(ValueError):
            Uninstall(self.s.paths, "", lambda: {"ok": True})

    # The dry run

    def test_dry_run_lists_exactly_what_the_real_run_deletes(self):
        before = self.s.tree()
        dry = self.s.u(dry_run=True).run(None)
        self.assertTrue(dry["ok"])
        self.assertEqual(self.s.tree(), before)
        self.assertNotEqual(export(self.s.domain), self.s.before)  # not restored
        real = self.s.u().run("delete")
        self.assertEqual(sorted(d["path"] for d in dry["done"]), sorted(d["path"] for d in real["done"]))
        self.assertTrue(all("size" in d for d in dry["done"]))


def _left(self):
    apps = self.paths.root / "apps"
    return apps.is_dir() and any(apps.glob("*/safety/*/*.sqlite"))


Scratch.safety_copies_left = _left

if __name__ == "__main__":
    unittest.main()
