"""The pinned InjectionNext (spec 3.6, 3.7; plan step 5).

Downloaded only on the user's yes in chat, checked by size and sha256, unpacked with `ditto` into the plugin's own folder, and
run from there by path. The zip is kept beside the app so every stale setup can check the sha256 again; a digest of the
unpacked app catches a copy changed in place (for example by InjectionNext's own updater).
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .ledger import Ledger
from .paths import INJECTION_PIN, Paths
from .reasons import Refusal

URL = f"https://github.com/johnno1962/InjectionNext/releases/download/{INJECTION_PIN}/InjectionNext.zip"
SIZE = 13_024_132
SHA256 = "d15862e31df0cffa893cfa37900f60ced957bb3554fcded475af35e4352b52f8"
DOMAIN = "com.johnholdsworth.InjectionNext"
LICENCE = (
    "InjectionNext is MIT-licensed (© 2024 John Holdsworth); it bundles fishhook (BSD-3), Quick and Nimble (Apache-2.0), "
    "CwlPreconditionTesting (ISC), DLKit, InjectionLite, SwiftRegex5, SwiftTrace, Fortify and Popen (MIT)."
)
ASK = (
    f"Swift Live Edit needs InjectionNext {INJECTION_PIN} to reload your edits. May I download it from {URL} "
    f"({SIZE:,} bytes, checked by sha256) into ~/Library/Application Support/swift-live-edit/InjectionNext/{INJECTION_PIN}/? "
    + LICENCE
)


@dataclass(frozen=True)
class Pin:
    url: str = URL
    size: int = SIZE
    sha256: str = SHA256


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_digest(app: Path) -> str:
    """sha256 over every file's relative path, mode and bytes, and every symlink's target, in sorted order."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(app):
        dirnames.sort()
        for name in sorted(filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]):
            p = Path(dirpath) / name
            rel = str(p.relative_to(app))
            h.update(rel.encode() + b"\0")
            if p.is_symlink():
                h.update(b"L" + os.readlink(p).encode())
            else:
                h.update(b"F%o" % (p.stat().st_mode & 0o777))
                h.update(sha256_of(p).encode())
    return h.hexdigest()


def app_path(paths: Paths) -> Path:
    return paths.injection_dir / "InjectionNext.app"


def zip_path(paths: Paths) -> Path:
    return paths.injection_dir / "InjectionNext.zip"


def record_path(paths: Paths) -> Path:
    return paths.injection_dir / "pin.json"


def bundle_versions(app: Path) -> dict:
    with open(app / "Contents" / "Info.plist", "rb") as f:
        info = plistlib.load(f)
    return {"short": info.get("CFBundleShortVersionString"), "build": info.get("CFBundleVersion")}


def quarantine(app: Path) -> str | None:
    r = subprocess.run(["/usr/bin/xattr", "-p", "com.apple.quarantine", str(app)], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def status(paths: Paths, pin: Pin = Pin()) -> dict:
    """`missing`, `ok`, or `changed` with what was found against what is needed. Run on every stale setup."""
    app, z, rec = app_path(paths), zip_path(paths), record_path(paths)
    if not (app.is_dir() and z.is_file() and rec.is_file()):
        return {"state": "missing"}
    record = json.loads(rec.read_text())
    found = sha256_of(z)
    if found != pin.sha256:
        return {"state": "changed", "what": "zip sha256", "found": found, "needed": pin.sha256}
    versions = bundle_versions(app)
    if versions != record["versions"]:
        return {"state": "changed", "what": "bundle version", "found": versions, "needed": record["versions"]}
    digest = tree_digest(app)
    if digest != record["digest"]:
        return {"state": "changed", "what": "app contents", "found": digest, "needed": record["digest"]}
    return {"state": "ok", "versions": versions, "quarantine": record.get("quarantine")}


def default_fetch(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)


def install(paths: Paths, ledger: Ledger | None = None, pin: Pin = Pin(),
            fetch: Callable[[str, Path], None] = default_fetch) -> dict:
    """Downloads, checks and unpacks the pin. Call only after the user said yes in chat. Refuses by name on a bad download."""
    ledger = ledger or Ledger(paths)
    target = paths.injection_dir
    ledger.make_dir(target.parent, 0o755, kind="dir")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        z = Path(tmp) / "InjectionNext.zip"
        fetch(pin.url, z)
        size = z.stat().st_size
        if size != pin.size:
            raise Refusal(
                "pin-bad-download",
                f"The InjectionNext download is {size:,} bytes, not the {pin.size:,} the pin says. Nothing was installed.")
        digest = sha256_of(z)
        if digest != pin.sha256:
            raise Refusal(
                "pin-bad-download",
                f"The InjectionNext download's sha256 is {digest[:12]}…, not the pinned {pin.sha256[:12]}…. Nothing was installed.")
        unpacked = Path(tmp) / "unpacked"
        r = subprocess.run(["/usr/bin/ditto", "-x", "-k", str(z), str(unpacked)], capture_output=True, text=True)
        if r.returncode != 0:
            raise Refusal("pin-bad-download", f"The InjectionNext zip didn't unpack: {r.stderr.strip()[:200]}")
        apps = sorted(unpacked.rglob("InjectionNext.app"))
        if not apps:
            raise Refusal("pin-bad-download", "The InjectionNext zip has no InjectionNext.app.")
        if target.exists():
            ledger.forget(target, "replaced by a fresh unpack of the pin")
            shutil.rmtree(target)
        ledger.remember("pin", target, f"InjectionNext {INJECTION_PIN}")
        target.mkdir(mode=0o755)
        os.rename(apps[0], app_path(paths))
        os.rename(z, zip_path(paths))
    app = app_path(paths)
    record = {
        "pin": INJECTION_PIN, "url": pin.url, "sha256": pin.sha256, "versions": bundle_versions(app),
        "digest": tree_digest(app), "quarantine": quarantine(app),
    }
    record_path(paths).write_text(json.dumps(record, indent=2))
    return record


# MARK: Other copies running


def running_injection(paths: Paths) -> list[dict]:
    """InjectionNext processes, each marked ours (our pinned app) or not. Another copy is never killed (spec 3.6)."""
    r = subprocess.run(["/bin/ps", "-axo", "pid=,comm="], capture_output=True, text=True)
    ours = str(app_path(paths).resolve())
    out = []
    for line in r.stdout.splitlines():
        pid, _, comm = line.strip().partition(" ")
        comm = comm.strip()
        if comm.endswith("/InjectionNext.app/Contents/MacOS/InjectionNext") or comm == "InjectionNext":
            out.append({"pid": int(pid), "path": comm, "ours": comm.startswith(ours + "/")})
    return out


# MARK: The defaults domain backup (spec 3.6, 3.8)


def backup_defaults(paths: Paths, ledger: Ledger | None = None,
                    run: Callable[[list[str]], subprocess.CompletedProcess] | None = None, domain: str = DOMAIN) -> Path:
    """Exports the InjectionNext defaults domain into `state/` before the first write. Idempotent: an existing backup is
    kept, because it holds the state before Swift Live Edit first touched the domain. `domain` is a parameter (plan 4 rule 21):
    `defaults` ignores `$HOME`, so tests pass a scratch domain and never touch the real one."""
    ledger = ledger or Ledger(paths)
    dest = paths.injection_defaults_backup
    if dest.exists():
        return dest
    run = run or (lambda argv: subprocess.run(argv, capture_output=True, text=True))
    exists = run(["/usr/bin/defaults", "read", domain]).returncode == 0
    note = (
        "domain existed before Swift Live Edit's first write (on the user's Mac it holds the spikes' state, not a clean one)"
        if exists else "domain did not exist before Swift Live Edit's first write"
    )
    ledger.record("defaults-backup", dest, note)
    if exists:
        r = run(["/usr/bin/defaults", "export", domain, str(dest)])
        if r.returncode != 0:
            raise Refusal("defaults-backup-failed", f"I couldn't back up InjectionNext's settings: {r.stderr.strip()[:200]}")
    else:
        dest.write_text(json.dumps({"absent": True}))
    os.chmod(dest, 0o600)
    return dest
