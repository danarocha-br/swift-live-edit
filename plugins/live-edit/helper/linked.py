"""Which of the local packages' folders the app is built from (plan 10 step 10): what the project's targets link, and what
those targets depend on. A test-support library nothing links, or a tool, is code the app never runs, so no refusal comes
from it.

Leaving code out that the app does run is the worse mistake, so a folder is left out only when all of it can be told. With
a project record that isn't understood, another project in the workspace, a package SwiftPM can't read, a linked product
no package declares, or a target folder that's missing, spelled another way or holds a symlink, everything is read: every
local package's `Sources` and every target folder that's found, never less than a told answer would."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

XCRUN = "/usr/bin/xcrun"
TEST_PRODUCTS = ("com.apple.product-type.bundle.unit-test", "com.apple.product-type.bundle.ui-testing")
# Where SwiftPM looks for a target that names no `path`, in its order.
TARGET_ROOTS = ("Sources", "Source", "src", "srcs")
NOTHING_TO_READ = ("binary", "plugin")  # target types with no code of the app's
RECORD = r"(\w+)(?:[ \t]*/\*[^\n]*?\*/)?\s*=\s*\{\s*isa = "  # a project file's object: its key, then what it is


class _Unsure(Exception):
    pass


def sources(project: Path, root: Path, packages: list[str], cache=None, run=subprocess.run,
            offline: bool = False) -> list[str]:
    """The globs (from the clone's root) to read of the local packages (`packages`: those the project names).
    Only SwiftPM's answers are kept (beside `cache`, the build settings'), each until that package's manifests change: the
    project file and the folders are looked at every time. A helper restart (`offline`) asks SwiftPM nothing."""
    manifests: dict[Path, dict] = {}  # filled as far as it goes: a package only another one names is found through it
    try:
        complete = _manifests(root, packages, cache.beside("linked-sources.json") if cache else None, run, offline, manifests)
        if complete and not _other_projects(project, root):
            pbx = (project / "project.pbxproj").read_text(encoding="utf-8", errors="replace")
            return _globs(root, linked_products(pbx), manifests)
    except (_Unsure, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return _everything(root, packages, manifests)


def _everything(root: Path, packages: list[str], manifests: dict[Path, dict]) -> list[str]:
    """Every local package's `Sources`, and each target's folder that can be found, test targets aside."""
    listed = [Path(os.path.normpath(root / p)) for p in packages]
    folders = {folder / "Sources" for folder in (*listed, *manifests)}
    for package, doc in manifests.items():
        for target in doc.get("targets", []):
            if target.get("type") in ("test", *NOTHING_TO_READ):
                continue
            inside = target.get("path") or _default_folder(package, target.get("name", ""))
            if inside:
                folders.add(Path(os.path.normpath(package / inside)))
    return sorted(_glob(root, f) for f in folders if not any(p in folders for p in f.parents))


def _glob(root: Path, folder: Path) -> str:
    """A folder's glob, from the clone's root: `**` for the root itself, since `./**` matches nothing."""
    inside = os.path.relpath(folder, root)
    return "**" if inside == "." else inside + "/**"


def _other_projects(project: Path, root: Path) -> bool:
    """A workspace with another project in it: a framework built there may be what links a package's product."""
    for workspace in {*root.glob("*.xcworkspace"), *project.parent.glob("*.xcworkspace")}:
        data = workspace / "contents.xcworkspacedata"
        text = data.read_text(errors="replace") if data.is_file() else ""
        if set(re.findall(r'location\s*=\s*"(?:[^"]*[/:])?([^"/:]+\.xcodeproj)"', text)) - {project.name}:
            return True
    return False


def linked_products(pbx: str) -> list[tuple[str, bool]]:
    """Each package product the project records, except those only test bundles list: `(name, from a remote package)`."""
    if "projectReferences" in pbx:  # a sub-project's targets link what isn't written here
        raise _Unsure
    remote = set(re.findall(RECORD + r"XCRemoteSwiftPackageReference;", pbx))
    records = {}
    for key, body in re.findall(RECORD + r"XCSwiftPackageProductDependency;(.*?)\};", pbx, re.S):
        name = re.search(r"productName = \"?([^\";]+)\"?;", body)
        package = re.search(r"\bpackage = (\w+)", body)
        records[key] = (name.group(1) if name else "", bool(package) and package.group(1) in remote)
    # No record at all, one that wasn't parsed, or a link to one that isn't there: the file says something not understood.
    if (not records or len(records) != pbx.count("isa = XCSwiftPackageProductDependency;")
            or set(re.findall(r"\bproductRef = (\w+)", pbx)) - records.keys()):
        raise _Unsure
    by_tests, by_others = set(), set()
    # To the target's own `}`, however it's indented: a target holds no other braces.
    targets = re.findall(r"isa = PBXNativeTarget;(.*?)\};", pbx, re.S)
    # One that runs into the next object, or stops short of its product type, isn't understood.
    if len(targets) != pbx.count("isa = PBXNativeTarget;") or any(
            "isa = " in t or t.count("productType = ") != 1 for t in targets):
        raise _Unsure
    for block in targets:
        listed = re.search(r"packageProductDependencies = \((.*?)\);", block, re.S)
        keys = re.findall(r"\w+", re.sub(r"/\*.*?\*/", "", listed.group(1))) if listed else []
        tests = any(f'productType = "{kind}"' in block for kind in TEST_PRODUCTS)
        (by_tests if tests else by_others).update(keys)
    left_out = by_tests - by_others
    return [record for key, record in records.items() if key not in left_out and not record[0].startswith("plugin:")]


def _stamps(package: Path) -> dict:
    out = {}
    for manifest in sorted(package.glob("Package*.swift")):
        st = manifest.stat()
        out[manifest.name] = [st.st_mtime_ns, st.st_size]
    return out


def _dump(package: Path, run) -> dict | None:
    """`swift package dump-package`: the manifest as SwiftPM reads it, or None if it can't. It resolves nothing and writes
    nothing in the folder."""
    with tempfile.TemporaryDirectory(prefix="live-edit-manifest-") as scratch:
        r = run([XCRUN, "swift", "package", "--package-path", str(package), "--scratch-path", scratch, "dump-package"],
                capture_output=True, text=True, timeout=120)
    return json.loads(r.stdout) if r.returncode == 0 else None


def _manifests(root: Path, packages: list[str], cache, run, offline: bool, manifests: dict[Path, dict]) -> bool:
    """Every local package's manifest into `manifests`, the ones only another package names included; False when one
    couldn't be read. What SwiftPM said is kept, "can't read it" too, so that asking for the project's facts doesn't run it
    each time."""
    kept = (cache.read() if cache else None) or {}
    asked, complete = False, True
    to_read = [Path(os.path.normpath(root / p)) for p in packages]
    try:
        while to_read:
            folder = to_read.pop()
            if folder in manifests:
                continue
            entry = kept.get(str(folder))
            if entry is None or (not offline and entry["stamps"] != _stamps(folder)):
                if offline:
                    complete = False
                    continue
                entry = kept[str(folder)] = {"stamps": _stamps(folder), "manifest": _dump(folder, run)}
                asked = True
            if entry["manifest"] is None:
                complete = False
                continue
            manifests[folder] = entry["manifest"]
            to_read += [Path(os.path.normpath(folder / d["path"]))
                        for dependency in entry["manifest"]["dependencies"] for d in dependency.get("fileSystem", [])]
    finally:
        if asked and cache:
            cache.write(kept)  # a failure to keep it only costs the next start a second a package
    return complete


def _globs(root: Path, products_linked: list[tuple[str, bool]], manifests: dict[Path, dict]) -> list[str]:
    targets = {(folder, t["name"]): t for folder, doc in manifests.items() for t in doc["targets"]}
    products: dict[str, list] = {}
    for folder, doc in manifests.items():
        for product in doc["products"]:
            products.setdefault(product["name"], []).extend((folder, t) for t in product["targets"])

    wanted = []
    for name, remote in products_linked:
        if name in products:
            wanted += products[name]
        elif not remote:
            raise _Unsure  # a local product that none of these packages declares
    reached = set()
    while wanted:
        key = wanted.pop()
        if key in reached:
            continue
        reached.add(key)
        folder = key[0]
        for dependency in targets[key]["dependencies"]:  # a condition on one is ignored: it's read
            [(kind, value)] = dependency.items()
            name = value[0]
            if kind == "target" or (kind == "byName" and (folder, name) in targets):
                wanted.append((folder, name))
            elif kind in ("byName", "product"):
                wanted += products.get(name, [])  # else a remote package's
            else:
                raise _Unsure

    globs = set()
    for folder, name in reached:
        target = targets[folder, name]
        if target.get("type") in NOTHING_TO_READ:
            continue
        if any(os.path.normpath(s).startswith("..") for s in target.get("sources") or []):
            raise _Unsure
        globs.add(_glob(root, folder / _target_folder(folder, target)))
    return sorted(globs)


def _default_folder(package: Path, name: str) -> str | None:
    """Where SwiftPM looks for a target that names no `path`: the first of its source folders that's there, and in it the
    target's own, or the folder itself for a package with one target."""
    base = next((b for b in TARGET_ROOTS if (package / b).is_dir()), None)
    if base is None:
        return None
    return f"{base}/{name}" if (package / base / name).is_dir() else base


def _target_folder(package: Path, target: dict) -> str:
    """A target's folder, from its package's: there, spelled as the manifest has it, and with no symlink in or under it
    (SwiftPM follows one, the scan doesn't)."""
    if target.get("path") is not None:
        inside = os.path.normpath(target["path"])
        if inside == "." or inside.startswith(".."):
            raise _Unsure
    else:
        inside = _default_folder(package, target["name"])
        if inside is None:
            raise _Unsure
    at = package
    for part in inside.split("/"):
        if part not in os.listdir(at):
            raise _Unsure
        at = at / part
        if at.is_symlink():
            raise _Unsure
    for base, folders, files in os.walk(at):
        if any(os.path.islink(os.path.join(base, n)) for n in (*folders, *files)):
            raise _Unsure
    return inside
