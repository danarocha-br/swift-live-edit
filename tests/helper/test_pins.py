import hashlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import pins
from helper.ledger import Ledger
from helper.paths import Paths
from helper.reasons import Refusal


def fake_app_zip() -> bytes:
    """A tiny InjectionNext.app inside a zip, made with ditto like the real release."""
    with tempfile.TemporaryDirectory() as d:
        app = Path(d) / "InjectionNext.app" / "Contents"
        (app / "MacOS").mkdir(parents=True)
        (app / "MacOS" / "InjectionNext").write_text("#!/bin/sh\n")
        (app / "MacOS" / "InjectionNext").chmod(0o755)
        import plistlib
        with open(app / "Info.plist", "wb") as f:
            plistlib.dump({"CFBundleShortVersionString": "2.0.2", "CFBundleVersion": "RC4"}, f)
        out = Path(d) / "x.zip"
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--keepParent", str(Path(d) / "InjectionNext.app"), str(out)], check=True)
        return out.read_bytes()


class PinTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.paths = Paths(home=base / "home", plugin_data=base / "pdata")
        self.zip = fake_app_zip()
        self.pin = pins.Pin(url="https://example.invalid/InjectionNext.zip", size=len(self.zip),
                            sha256=hashlib.sha256(self.zip).hexdigest())

    def tearDown(self):
        self.tmp.cleanup()

    def fetcher(self, data: bytes):
        def fetch(url, dest):
            self.assertEqual(url, self.pin.url)
            Path(dest).write_bytes(data)
        return fetch

    def test_missing_then_install_then_ok(self):
        self.assertEqual(pins.status(self.paths, self.pin)["state"], "missing")
        rec = pins.install(self.paths, pin=self.pin, fetch=self.fetcher(self.zip))
        self.assertEqual(rec["versions"], {"short": "2.0.2", "build": "RC4"})
        self.assertEqual(pins.status(self.paths, self.pin)["state"], "ok")
        self.assertTrue(Ledger(self.paths).has(self.paths.injection_dir))

    def test_one_flipped_byte_is_refused_by_name(self):
        bad = bytearray(self.zip)
        bad[len(bad) // 2] ^= 0xFF
        with self.assertRaises(Refusal) as ctx:
            pins.install(self.paths, pin=self.pin, fetch=self.fetcher(bytes(bad)))
        self.assertEqual(ctx.exception.id, "pin-bad-download")
        self.assertIn("sha256", ctx.exception.sentence)
        self.assertFalse(pins.app_path(self.paths).exists())

    def test_wrong_size_is_refused(self):
        with self.assertRaises(Refusal) as ctx:
            pins.install(self.paths, pin=self.pin, fetch=self.fetcher(self.zip + b"x"))
        self.assertIn("bytes", ctx.exception.sentence)

    def test_a_copy_changed_in_place_is_seen(self):
        pins.install(self.paths, pin=self.pin, fetch=self.fetcher(self.zip))
        exe = pins.app_path(self.paths) / "Contents" / "MacOS" / "InjectionNext"
        exe.write_text("#!/bin/sh\necho changed\n")
        st = pins.status(self.paths, self.pin)
        self.assertEqual((st["state"], st["what"]), ("changed", "app contents"))

    def test_real_pin_constants(self):
        self.assertEqual(pins.SIZE, 13_024_132)
        self.assertEqual(pins.SHA256, "d15862e31df0cffa893cfa37900f60ced957bb3554fcded475af35e4352b52f8")
        self.assertIn("2.0.2RC6/InjectionNext.zip", pins.URL)

    def test_defaults_backup_is_recorded_first_and_kept(self):
        calls = []

        def run(argv):
            calls.append(argv)
            if argv[1] == "export":
                self.assertTrue(Ledger(self.paths).has(self.paths.injection_defaults_backup))
                Path(argv[3]).write_bytes(b"plist")
            return subprocess.CompletedProcess(argv, 0, "", "")

        self.paths.state.mkdir(parents=True)
        dest = pins.backup_defaults(self.paths, run=run)
        self.assertEqual(dest.read_bytes(), b"plist")
        self.assertEqual([c[1] for c in calls], ["read", "export"])
        pins.backup_defaults(self.paths, run=run)  # a second call keeps the first backup
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
