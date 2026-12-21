"""Building the tagged copy (spec 3.2 steps 1, 5 to 8): the generator, xcodebuild, unhide, relink, the command store.

Every command is an argv list; nothing goes through a shell. Ported from the spike's setup.py, unhide.py and cmdlog.py.
"""
from __future__ import annotations

import gzip
import functools
import hashlib
import json
import mmap
import os
import platform
import plistlib
import re
import shlex
import shutil
import threading
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from . import buildsettings
from .ledger import Ledger
from .paths import Paths
from .reasons import Refusal

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
GENERATOR_SRC = PLUGIN_ROOT / "generator"
RUNTIME_SRC = PLUGIN_ROOT / "runtime"


class BuildFailed(Exception):
    pass


# MARK: The generator binary, built from plugin source on first use (14.2 row 6)


@functools.lru_cache(maxsize=1)
def generator_key() -> str:
    """A digest of the generator's sources, so a changed source builds a new binary. Not the plugin version (slice 2): the
    marketplace copy is refreshed by a version bump, and the same sources give the same binary. Computed once per process:
    every splice and scan asks for the generator, and walking the `.build` folders cost 0.2-0.5 s a call (slice 2 step 3)."""
    h = hashlib.sha256()
    files = []
    for dirpath, dirs, names in os.walk(GENERATOR_SRC):
        dirs[:] = [d for d in dirs if not d.startswith(".build")]
        files += [Path(dirpath) / n for n in names if n.endswith(".swift")]
    for p in sorted(files):
        h.update(str(p.relative_to(GENERATOR_SRC)).encode() + b"\0" + p.read_bytes())
    return f"src-{h.hexdigest()[:12]}"


def runtime_key() -> str:
    """A digest of the runtime files the copy carries, so a changed runtime file makes setup stale (slice 2 step 9: a new
    inspector command reached no app, because only the generator was in the fingerprint)."""
    h = hashlib.sha256()
    for p in sorted([*RUNTIME_SRC.glob("*.swift"), *RUNTIME_SRC.glob("notaps/*.swift")]):
        h.update(str(p.relative_to(RUNTIME_SRC)).encode() + b"\0" + p.read_bytes())
    return f"src-{h.hexdigest()[:12]}"


_generator_lock = threading.Lock()


def ensure_generator(paths: Paths, ledger: Ledger | None = None) -> Path:
    """Built once per source hash. One build at a time, and the binary goes in by rename: a binary executed while another
    copy was still writing it kept a bad signature in the kernel's cache, and every later run of it was killed (137)."""
    with _generator_lock:
        return _ensure_generator(paths, ledger)


def _ensure_generator(paths: Paths, ledger: Ledger | None) -> Path:
    ledger = ledger or Ledger(paths)
    key = generator_key()
    folder = paths.generator_dir(key)
    binary = folder / "live-edit-gen"
    if binary.is_file():
        return binary
    ledger.make_dir(folder, 0o755, kind="tool")
    scratch = paths.root / "tools" / "live-edit-gen" / "build"
    ledger.remember("tool", scratch, "SwiftPM scratch folder for the generator")
    r = subprocess.run(
        ["/usr/bin/swift", "build", "-c", "release", "--product", "live-edit-gen", "--package-path", str(GENERATOR_SRC),
         "--scratch-path", str(scratch)],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildFailed("the generator didn't build: " + (r.stdout + r.stderr)[-600:])
    tmp = folder / f".live-edit-gen.{os.getpid()}.tmp"
    shutil.copy2(scratch / "release" / "live-edit-gen", tmp)
    os.replace(tmp, binary)
    return binary


# MARK: xcodebuild


@dataclass
class Product:
    app: Path  # the .app bundle
    executable: Path


def host_arch() -> str:
    return "arm64" if platform.machine() == "arm64" else "x86_64"


def find_scheme(project: Path, configured: str | None, target: str | None = None) -> str:
    """The scheme to build: the config's, else a shared one named for the project, else the only shared one. A project
    that shares none (one made by Xcode today) builds the app target's own scheme, which `xcodebuild` makes on demand,
    one per target (plan 10 step 8: §2's config has no `scheme`)."""
    if configured:
        return configured
    schemes = sorted(p.stem for p in (project / "xcshareddata" / "xcschemes").glob("*.xcscheme"))
    if project.stem in schemes:
        return project.stem
    if len(schemes) == 1:
        return schemes[0]
    if not schemes and target:
        return target
    raise Refusal("scheme-ambiguous", f"I can't tell which scheme to build ({', '.join(schemes) or 'none shared'}). "
                  "Name one as `scheme` in `live-edit.json`.")


def scheme_missing(scheme: str, project_rel: str) -> Refusal:
    return Refusal(
        "scheme-missing",
        f"`live-edit.json` names the scheme `{scheme}`, and `{project_rel}` has no scheme by that name. Update `scheme` in "
        "`live-edit.json`.",
    )


def check_scheme(project: Path, project_rel: str, configured: str | None) -> None:
    """A scheme `live-edit.json` names that isn't there, found before a yes or a repair is offered (plan 10 step 11). One
    that isn't shared is asked of `xcodebuild -list`, which also knows the ones it makes on demand, and writes nothing. A
    file in `xcuserdata` isn't enough: it may be another user's."""
    if not configured or (project / "xcshareddata" / "xcschemes" / f"{configured}.xcscheme").is_file():
        return
    try:
        r = subprocess.run([buildsettings.XCODEBUILD, "-list", "-json", "-project", str(project)], capture_output=True,
                           text=True, timeout=buildsettings.TIMEOUT, stdin=subprocess.DEVNULL)
        schemes = json.loads(r.stdout)["project"]["schemes"]
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return  # not told: the build says so itself
    if configured not in schemes:
        raise scheme_missing(configured, project_rel)


def xcodebuild_argv(project_rel: str, scheme: str, derived_data: Path, sandbox_off: bool = False) -> list[str]:
    # Fixed by the plugin (spec 3b.1 "What is not config"): Debug, host architecture, signing off, -interposable,
    # hardened runtime off in the copy only (here as a command-line setting, so it reaches every target). A sandboxed app's
    # copy also runs with the App Sandbox off (G3, plan 4 step 10): no entitlements are signed in, so the copy can reach its
    # working copy and InjectionNext; the real project and its entitlements file are unchanged.
    argv = [
        "/usr/bin/xcodebuild", "build", "-project", project_rel, "-scheme", scheme, "-configuration", "Debug",
        "-destination", f"platform=macOS,arch={host_arch()}", "-derivedDataPath", str(derived_data),
        "CODE_SIGN_IDENTITY=-", "DEVELOPMENT_TEAM=", "CODE_SIGN_STYLE=Manual", "ENABLE_HARDENED_RUNTIME=NO",
        "EMIT_FRONTEND_COMMAND_LINES=YES", "OTHER_LDFLAGS=-Xlinker -interposable",
    ]
    if sandbox_off:
        argv += ["ENABLE_APP_SANDBOX=NO", "CODE_SIGN_ENTITLEMENTS="]
    return argv


def build(copy: Path, project_rel: str, scheme: str, derived_data: Path, log: Path, clean: bool = False,
          sandbox_off: bool = False) -> dict:
    if clean:
        shutil.rmtree(derived_data / "Build", ignore_errors=True)
        shutil.rmtree(derived_data / "Index.noindex", ignore_errors=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    with open(log, "w") as out:
        try:
            r = subprocess.run(xcodebuild_argv(project_rel, scheme, derived_data, sandbox_off), cwd=copy, stdout=out,
                               stderr=subprocess.STDOUT, timeout=1800)
        except subprocess.TimeoutExpired:
            raise BuildFailed("xcodebuild passed its 30 min failsafe")
    body = log.read_text(errors="ignore")
    if r.returncode != 0:
        errors = [l for l in body.split("\n") if ": error:" in l][:3]
        raise BuildFailed("; ".join(errors) or f"xcodebuild failed, see {log}")
    return {"buildS": round(time.time() - started, 1), "compiled": body.count("swift-frontend -frontend -c "),
            "linked": body.count("\nLd "), "log": str(log)}


def product(derived_data: Path, product_name: str) -> Product:
    """The app that was just built: `<PRODUCT_NAME>.app`. A folder of products can hold others (an earlier start of another
    app), so another `.app` is taken only when it's the only one there."""
    products = derived_data / "Build" / "Products" / "Debug"
    named = products / f"{product_name}.app"
    others = sorted(products.glob("*.app"))
    app = named if named.is_dir() else (others[0] if len(others) == 1 else None)
    if app is None:
        raise BuildFailed(f"no {product_name}.app in {products}" if others else f"no .app in {products}")
    with open(app / "Contents" / "Info.plist", "rb") as f:
        exe = plistlib.load(f)["CFBundleExecutable"]
    return Product(app, app / "Contents" / "MacOS" / exe)


# MARK: Unhide (InjectionLite's Unhider rule, done synchronously by the helper)

_UNHIDE_NAME = re.compile(rb"^_\$s.*(A\d*_|M[cgn])$")


def _symbols(m) -> list | None:
    if struct.unpack_from("<I", m, 0)[0] != 0xFEEDFACF:
        return None
    ncmds = struct.unpack_from("<I", m, 16)[0]
    off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", m, off)
        if cmd == 0x2:  # LC_SYMTAB
            symoff, nsyms, stroff, _strsize = struct.unpack_from("<IIII", m, off + 8)
            out = []
            for i in range(nsyms):
                e = symoff + 16 * i
                strx, ntype, nsect, _ndesc = struct.unpack_from("<IBBH", m, e)
                if nsect == 0 or not ntype & 0x01:
                    continue
                end = m.find(b"\0", stroff + strx)
                name = bytes(m[stroff + strx:end])
                if _UNHIDE_NAME.match(name):
                    out.append((e, name, bool(ntype & 0x10)))
            return out
        off += size
    return []


def unhide(derived_data: Path, dry: bool = False) -> dict:
    """In every object file, a defined `$s…` default-argument generator (A<n>_) or Mc/Mg/Mn that is private extern becomes
    global, once per name, so a reload can reach it. Safe to run after every build."""
    started = time.time()
    root = derived_data / "Build" / "Intermediates.noindex"
    objects = sorted(str(p) for p in root.rglob("*.o")) if root.is_dir() else []

    def config_of(path: str) -> str:
        rel = os.path.relpath(path, root).split(os.sep)
        return rel[1] if len(rel) > 2 else ""

    exported: dict[str, set] = {}
    hidden = []
    for path in objects:
        with open(path, "rb") as f:
            data = f.read()
        for e, name, pext in _symbols(data) or []:
            if pext:
                hidden.append((path, config_of(path), e, name))
            else:
                exported.setdefault(config_of(path), set()).add(name)
    todo: dict[str, list] = {}
    for path, cfg, e, name in hidden:
        seen = exported.setdefault(cfg, set())
        if name in seen:
            continue
        seen.add(name)
        todo.setdefault(path, []).append(e)
    written = 0
    if not dry:
        for path, entries in todo.items():
            with open(path, "r+b") as f:
                m = mmap.mmap(f.fileno(), 0)
                for e in entries:
                    m[e + 4] = 0x0F
                    struct.pack_into("<H", m, e + 6, 0x20)
                    written += 1
                m.flush()
                m.close()
    return {"objects": len(objects), "patchedObjects": len(todo), "symbols": sum(len(v) for v in todo.values()),
            "written": written, "ms": round((time.time() - started) * 1000)}


# MARK: The command store: every file's compile command, whatever Xcode prunes


class Commands:
    """One compile command per source, from every build since the last reset, written as one gzip build log that
    InjectionNext greps. Rewriting that log is also the prime (spec 3.2 step 10)."""

    def __init__(self, store: Path, logs: Path, copy: Path):
        self.store, self.logs, self.copy = store, logs, copy

    def load(self) -> dict:
        try:
            return json.loads(self.store.read_text())
        except FileNotFoundError:
            return {}

    def save(self, data: dict) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, self.store)

    def merge(self, build_log: Path, label: str) -> dict:
        started = time.time()
        store = self.load()
        seen = lines = 0
        for line in open(build_log, errors="ignore"):
            if "swift-frontend -frontend" not in line or " -primary-file " not in line or " -c " not in line:
                continue
            lines += 1
            line = line.strip()
            try:
                argv = shlex.split(line)
            except ValueError:
                continue
            for i, a in enumerate(argv[:-1]):
                if a == "-primary-file":
                    store[argv[i + 1]] = {"line": line, "build": label, "t": started}
                    seen += 1
        prefix = str(self.copy) + "/"
        dropped = [k for k in store if k.startswith(prefix) and not os.path.exists(k)]
        for k in dropped:
            del store[k]
        self.save(store)
        return {"commandLines": lines, "sources": seen, "stored": len(store), "dropped": len(dropped),
                "ms": round((time.time() - started) * 1000)}

    @property
    def log_file(self) -> Path:
        return self.logs / "all.xcactivitylog"

    @staticmethod
    def _plain_input(argv: list[str], i: int) -> bool:
        """`argv[i]` is a Swift file compiled as a plain input, not a flag's value (`-index-file-path X.swift`). `-c` takes
        no value: in Xcode's lines the first input follows it (slice 9 step 16, code review)."""
        return argv[i].endswith(".swift") and (i == 0 or argv[i - 1] == "-c" or not argv[i - 1].startswith("-"))

    @classmethod
    def _module_files(cls, argv: list[str]) -> tuple[str | None, list[str]]:
        """The module name and every Swift file a frontend command compiles together (primaries and plain inputs)."""
        module = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-module-name"), None)
        files = [a for i, a in enumerate(argv) if cls._plain_input(argv, i)
                 or (a.endswith(".swift") and i > 0 and argv[i - 1] == "-primary-file")]
        return module, files

    def _fresh_lines(self, store: dict) -> tuple[list[str], int]:
        """A batch command from an older build stays for the files it still serves, but its list of the module's files is
        old: a file added to the module since (a new runtime file, step 16) is missing, and InjectionNext, which may pick
        that line for any of its primaries, then fails with "cannot find … in scope". Each older line gets its module's
        file list from the newest command of that module: added files appended as plain inputs, gone files removed.

        Slice 9 step 12 (9a finding 5): an older line that names its files one by one, in a module whose newest line has
        Xcode 27's `-filelist`, takes that file list instead (InjectionNext compiled Maccy's `HeaderView.swift` from a
        line of 24 Nov without `LiveEditSrc.swift`, so `__src` passed views through untagged and the file's rows left the
        layer tree). And a file is a primary only in its own newest line: an older batch line that also named it keeps it
        as an input, so InjectionNext can't pick that line for it."""
        unique = list(dict.fromkeys(v["line"] for v in store.values()))
        when = {}
        for v in store.values():
            when[v["line"]] = max(when.get(v["line"], 0), v.get("t", 0))
        parsed, newest = {}, {}
        for line in unique:
            try:
                argv = shlex.split(line)
            except ValueError:
                continue
            module, files = self._module_files(argv)
            parsed[line] = (argv, module, files)
            if module and (module not in newest or when[line] > when[newest[module]]):
                newest[module] = line
        out, patched = [], 0
        for line in unique:
            if line not in parsed:
                out.append(line)
                continue
            argv, module, files = parsed[line]
            owned = {a for i, a in enumerate(argv[1:], 1) if argv[i - 1] == "-primary-file"
                     and a in store and store[a]["line"] != line}
            file_list = "-filelist" in argv
            if module is None or newest.get(module) == line or file_list:
                # The current line, or an older one whose list is the build's file: only another line's primaries change.
                if not owned:
                    out.append(line)
                    continue
                keep = self._demote(argv, owned, file_list)
            elif (new_list := self._file_list(parsed[newest[module]][0])) is not None:
                keep = self._onto_file_list(argv, new_list, owned)
            else:
                current = set(parsed[newest[module]][2])
                have = set(files)
                missing = [f for f in parsed[newest[module]][2] if f not in have]
                gone = {f for f in have if f not in current and not os.path.exists(f)}
                if not missing and not gone and not owned:
                    out.append(line)
                    continue
                keep = [a for i, a in enumerate(argv) if not (a in gone and (i == 0 or argv[i - 1] != "-primary-file"))]
                keep = self._demote(keep, owned, False) + missing
            out.append(shlex.join(keep))
            patched += 1
        return out, patched

    @staticmethod
    def _file_list(argv: list[str]) -> str | None:
        return next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-filelist"), None)

    @staticmethod
    def _demote(argv: list[str], owned: set[str], file_list: bool) -> list[str]:
        """Drop `-primary-file` before a file another line owns: with a file list the file is already in it, so it goes."""
        out: list[str] = []
        skip = False
        for i, a in enumerate(argv):
            if skip:
                skip = False
                continue
            if a == "-primary-file" and i + 1 < len(argv) and argv[i + 1] in owned:
                if file_list:
                    skip = True
                continue
            out.append(a)
        return out

    @classmethod
    def _onto_file_list(cls, argv: list[str], file_list: str, owned: set[str]) -> list[str]:
        """An explicit line onto the newest file list: its own primaries stay, every plain Swift input goes (Xcode refuses
        plain inputs next to a file list), and the list goes where its first input was."""
        out: list[str] = []
        placed = False
        skip = False
        for i, a in enumerate(argv):
            if skip:
                skip = False
                continue
            if a == "-primary-file" and i + 1 < len(argv):
                if argv[i + 1] in owned:
                    skip = True
                    continue
                if not placed:
                    out += ["-filelist", file_list]
                    placed = True
                out += [a, argv[i + 1]]
                skip = True
                continue
            if cls._plain_input(argv, i):
                if not placed:
                    out += ["-filelist", file_list]
                    placed = True
                continue
            out.append(a)
        return out

    def write(self) -> dict:
        started = time.time()
        store = self.load()
        self.logs.mkdir(parents=True, exist_ok=True)
        unique, patched = self._fresh_lines(store)
        tmp = self.logs / ".all.tmp"
        with gzip.open(tmp, "wt") as f:
            f.write("\r".join(unique) + "\r")
        os.replace(tmp, self.log_file)
        return {"lines": len(unique), "sources": len(store), "patched": patched, "ms": round((time.time() - started) * 1000)}

    def reset(self) -> None:
        self.save({})

    def command_for(self, source: str) -> str | None:
        entry = self.load().get(source)
        return entry["line"] if entry else None


# MARK: The runtime in a classic project's app target (plan 4 step 10)

MARK_GROUP = "/* LiveEditRuntime */"


def _pbx_id(text: str) -> str:
    """A stable 24-hex object id for the copy's project, from the item's name."""
    return hashlib.sha1(("live-edit:" + text).encode()).hexdigest()[:24].upper()


def _app_target(pbx: str, target_name: str) -> str | None:
    """The body of the application target named `target_name`, to its own `}`; None when there's none."""
    for body in buildsettings.object_bodies(pbx, "PBXNativeTarget"):
        if re.search(r"\n\s*name = \"?" + re.escape(target_name) + r"\"?;", body) and \
                "com.apple.product-type.application" in body:
            return body
    return None


def add_runtime_to_project(copy: Path, project_rel: str, target_name: str, runtime_folder_rel: str) -> dict:
    """An app with no local package and no synchronized folders (Maccy): the runtime's files sit in the copy's app folder
    but no target knows them. Adds them to the copy's project file only: one group, one file reference and one build file
    each, and the app target's Sources phase. Same ids every time, so a run on a project that has them does nothing."""
    pbx_path = copy / project_rel / "project.pbxproj"
    pbx = pbx_path.read_text(encoding="utf-8")
    folder = copy / runtime_folder_rel
    names = sorted(p.name for p in folder.glob("*.swift"))
    if MARK_GROUP in pbx or not names:
        return {"added": 0, "already": MARK_GROUP in pbx}
    target = _app_target(pbx, target_name)
    if target is None:
        raise RuntimeError(f"no application target `{target_name}` in the copy's project")
    phases = re.search(r"buildPhases = \((.*?)\);", target, re.S).group(1)
    sources = next((pid for pid in re.findall(r"([0-9A-F]{24})", phases)
                    if re.search(pid + r" /\*[^*]*\*/\s*=\s*\{\s*isa = PBXSourcesBuildPhase;", pbx)), None)
    main_group = re.search(r"mainGroup = ([0-9A-F]{24})", pbx).group(1)
    if sources is None:
        raise RuntimeError("the app target has no Sources phase in the copy's project")
    project_dir = (copy / project_rel).parent
    group_path = os.path.relpath(folder, project_dir)
    gid = _pbx_id("group")
    refs, builds = [], []
    for n in names:
        fid, bid = _pbx_id("ref:" + n), _pbx_id("build:" + n)
        refs.append(f"\t\t{fid} /* {n} */ = {{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = {n}; "
                    f"sourceTree = \"<group>\"; }};\n")
        builds.append(f"\t\t{bid} /* {n} in Sources */ = {{isa = PBXBuildFile; fileRef = {fid} /* {n} */; }};\n")
    children = "".join(f"\t\t\t\t{_pbx_id('ref:' + n)} /* {n} */,\n" for n in names)
    group = (f"\t\t{gid} {MARK_GROUP} = {{\n\t\t\tisa = PBXGroup;\n\t\t\tchildren = (\n{children}\t\t\t);\n"
             f"\t\t\tpath = \"{group_path}\";\n\t\t\tsourceTree = SOURCE_ROOT;\n\t\t}};\n")
    for end, add in (("/* End PBXBuildFile section */", "".join(builds)), ("/* End PBXFileReference section */", "".join(refs)),
                     ("/* End PBXGroup section */", group)):
        if end not in pbx:
            raise RuntimeError(f"the copy's project has no `{end}`")
        pbx = pbx.replace(end, add + end, 1)

    def add_child(block_id: str, key: str, line: str, text: str) -> str:
        m = re.search(block_id + r"\s*(?:/\*[^*]*\*/\s*)?=\s*\{", text)
        inner = text[m.end():buildsettings.closing_brace(text, m.end())]
        k = m.end() + inner.index(f"{key} = (") + len(f"{key} = (")
        return text[:k] + "\n" + line.rstrip("\n") + text[k:]

    pbx = add_child(main_group, "children", f"\t\t\t\t{gid} {MARK_GROUP},", pbx)
    pbx = add_child(sources, "files", "".join(f"\t\t\t\t{_pbx_id('build:' + n)} /* {n} in Sources */,\n" for n in names), pbx)
    pbx_path.write_text(pbx, encoding="utf-8")
    return {"added": len(names), "group": group_path}


def mark_interposable(copy: Path, project_rel: str, target_name: str) -> dict:
    """Writes `-Xlinker -interposable` into the copy's app target's Debug `OTHER_LDFLAGS`, the value the build already
    passes on the command line. Without it in the project file, InjectionNext offers to patch the project (in a modal
    alert, or in its log) and doesn't watch until someone does: setup's prime failed four times running on Maccy (plan 4
    step 14) and on the Xcode 27 sample app (plan 10 step 6). The copy only; idempotent."""
    pbx_path = copy / project_rel / "project.pbxproj"
    pbx = pbx_path.read_text(encoding="utf-8")
    target = _app_target(pbx, target_name)
    if target is None:
        raise RuntimeError(f"no application target `{target_name}` in the copy's project")
    list_id = re.search(r"buildConfigurationList = ([0-9A-F]{24})", target).group(1)
    configs = re.search(list_id + r" /\*[^*]*\*/\s*=\s*\{\s*isa = XCConfigurationList;\s*buildConfigurations = \((.*?)\);",
                        pbx, re.S).group(1)
    debug = next((cid for cid in re.findall(r"([0-9A-F]{24}) /\* Debug \*/", configs)), None)
    if debug is None:
        raise RuntimeError("the app target has no Debug configuration in the copy's project")
    m = re.search(debug + r" /\* Debug \*/\s*=\s*\{\s*isa = XCBuildConfiguration;.*?buildSettings\s*=\s*\{", pbx, re.S)
    start, end = m.end(), buildsettings.closing_brace(pbx, m.end())
    settings = pbx[start:end].rstrip(" \t\r\n")  # up to the last setting: the `}` keeps its own line
    end = start + len(settings)
    if "-interposable" in settings:
        return {"interposable": "already"}
    items = '\t\t\t\t\t"-Xlinker",\n\t\t\t\t\t"-interposable",\n'
    lst = re.search(r"\n[ \t]*OTHER_LDFLAGS = \([ \t\r]*\n?", settings)
    one = re.search(r"\n([ \t]*)OTHER_LDFLAGS = (\"(?:\\.|[^\"\\])*\"|[^;\s(]+);", settings)
    if lst:
        lead = "" if lst[0].endswith("\n") else "\n"
        new = settings[:lst.end()] + lead + items + settings[lst.end():]
    elif one:
        new = (settings[:one.start()] + f"\n{one.group(1)}OTHER_LDFLAGS = (\n\t\t\t\t\t{one.group(2)},\n" + items
               + f"{one.group(1)});" + settings[one.end():])
    else:
        new = '\n\t\t\t\tOTHER_LDFLAGS = (\n\t\t\t\t\t"$(inherited)",\n' + items + "\t\t\t\t);" + settings
    pbx = pbx[:start] + new + pbx[end:]
    pbx_path.write_text(pbx, encoding="utf-8")
    return {"interposable": "added"}
