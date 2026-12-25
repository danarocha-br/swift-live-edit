"""The project's build settings, as Xcode itself resolves them (plan 10 step 3).

`xcodebuild -showBuildSettings -json` gives the real bundle id, the sandbox switch, the entitlements file and the platforms,
where the project file holds `$(…)` and leaves the sandbox to a build setting that Xcode 27's Mac templates use instead of an
entitlements file. It builds nothing. It costs about 2 s warm and 18 s the first time on a project with packages (measured,
step 3), so the answer is kept per project, keyed on the project file's time and the `.xcconfig` files it names.

The command is one argv list. Nothing goes through a shell.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Callable

from .reasons import Refusal

XCODEBUILD = "/usr/bin/xcodebuild"
TIMEOUT = 180  # seconds; a project with remote packages the first time [guess, mine]
FORMAT = 2  # the cache file's layout and what it holds: bump it when `Target`, or how it's asked, changes
APPLICATION = "com.apple.product-type.application"
SAID_LIMIT = 300  # characters of Xcode's complaint shown in a refusal


@dataclass(frozen=True)
class Target:
    """What the plugin reads of one application target. The rest of Xcode's six hundred settings is dropped."""
    name: str
    product_name: str
    module: str
    bundle_id: str | None
    sandbox: bool  # `ENABLE_APP_SANDBOX` is YES; the entitlements file is read separately, every time
    entitlements: str | None  # `CODE_SIGN_ENTITLEMENTS`, relative to the project's folder
    platforms: tuple[str, ...]

    @property
    def mac(self) -> bool:
        return "macosx" in self.platforms


def argv(project: Path, sdk: str | None = "macosx") -> list[str]:
    # `-sdk macosx`: a target built for several platforms reports its Mac values. Debug is the configuration the plugin builds.
    return [XCODEBUILD, "-project", str(project), "-showBuildSettings", "-json", "-configuration", "Debug",
            *(["-sdk", sdk] if sdk else []), "-alltargets"]


def _refusal(project: Path, why: str) -> Refusal:
    why = " ".join(why.split())
    if len(why) > SAID_LIMIT:
        why = why[:SAID_LIMIT].rstrip(" ,;:") + "…"
    why = why or "it gave no reason"
    if not why.endswith((".", "!", "?", "…")):
        why += "."
    return Refusal("project-settings-unreadable", f"Xcode couldn't read the build settings of `{project.name}`: {why} Open the project "
                   "in Xcode and see what it says there.")


def _reduce(entries: object) -> list[Target]:
    """The application targets of `xcodebuild`'s answer, once each, by name."""
    if not isinstance(entries, list):
        raise ValueError("not a list")
    found: dict[str, Target] = {}
    for entry in entries:
        settings = entry.get("buildSettings") if isinstance(entry, dict) else None
        if not isinstance(settings, dict) or settings.get("PRODUCT_TYPE") != APPLICATION:
            continue
        name = str(settings.get("TARGET_NAME") or entry.get("target") or "")
        if not name or name in found:
            continue
        product = str(settings.get("PRODUCT_NAME") or name)
        found[name] = Target(
            name=name, product_name=product,
            module=str(settings.get("PRODUCT_MODULE_NAME") or re.sub(r"[^A-Za-z0-9_]", "_", product)),
            bundle_id=settings.get("PRODUCT_BUNDLE_IDENTIFIER") or None,
            sandbox=settings.get("ENABLE_APP_SANDBOX") == "YES",
            entitlements=settings.get("CODE_SIGN_ENTITLEMENTS") or None,
            platforms=tuple(str(settings.get("SUPPORTED_PLATFORMS") or "").split()),
        )
    return sorted(found.values(), key=lambda t: t.name)


# `xcodebuild` prints this note before its error whenever it fails; it says where the result went, not what went wrong.
_RESULT_BUNDLE = re.compile(r"Writing error result bundle to ", re.IGNORECASE)


def _complaint(output: str) -> str:
    """The part of a failed `xcodebuild`'s output that says what went wrong: its first `error:` line (with the line after
    it when it ends in a colon, as "Could not resolve package dependencies:" does), else its first line."""
    said = [line.strip() for line in output.splitlines() if line.strip() and not _RESULT_BUNDLE.search(line)]
    for i, line in enumerate(said):
        if "error:" in line.lower():
            if line.endswith(":") and i + 1 < len(said):
                return f"{line} {said[i + 1]}"
            return line
    return said[0] if said else ""


def ask(project: Path, run: Callable = subprocess.run, sdk: str | None = "macosx") -> list[Target]:
    """Every application target of the project, as Xcode resolves it, or a `Refusal`."""
    try:
        r = run(argv(project, sdk), capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise _refusal(project, "xcodebuild isn't installed.")
    except subprocess.TimeoutExpired:
        raise _refusal(project, f"xcodebuild took longer than {TIMEOUT} seconds.")
    except OSError as e:
        raise _refusal(project, f"xcodebuild didn't run ({e.strerror or e}).")
    except ValueError:  # `text=True` met bytes that aren't UTF-8
        raise _refusal(project, "its answer wasn't text.")
    if r.returncode != 0:
        raise _refusal(project, _complaint(r.stderr or r.stdout or ""))
    try:
        return _reduce(json.loads(r.stdout))
    except ValueError:
        raise _refusal(project, "its answer wasn't build settings.")


# MARK: Reading the project file

# Braces, and what may hold one that doesn't count: a quoted string, a comment of either kind. `//` inside an unquoted value
# (`a//b`) starts none.
_BRACE = re.compile(r'"(?:\\.|[^"\\])*"|/\*.*?\*/|(?<![\w$/:.\-])//[^\n]*|[{}]', re.S)


def closing_brace(pbx: str, start: int) -> int:
    """Where the `{…}` that `start` is inside closes, however the file is indented; the file's end when it never does."""
    depth = 0
    for edge in _BRACE.finditer(pbx, start):
        if edge[0] == "{":
            depth += 1
        elif edge[0] == "}":
            if not depth:
                return edge.start()
            depth -= 1
    return len(pbx)


def object_bodies(pbx: str, isa: str) -> list[str]:
    """What follows `isa` in each object of that kind, up to the object's own `}`."""
    return [pbx[m.end():closing_brace(pbx, m.end())] for m in re.finditer(rf"\bisa = {isa};", pbx)]


# MARK: Keeping the answer


_XCCONFIG = re.compile(r"""(?:path|name)\s*=\s*"?([^";\n]+\.xcconfig)"?\s*;""")
_SKIP = {"build", "DerivedData", "node_modules", "Pods", "Carthage"}
_DEPTH = 4  # folders below the clone's root where an `.xcconfig` the project names is looked for when its path can't be followed
_GAP = r"(?:\s|/\*(?:(?!\*/).)*\*/|//[^\n]*\n)*"  # what may stand between a key, its `=` and its `{`: line breaks too
# Where an object is written, not where it's listed.
_OBJECT = re.compile(rf"(?m)^[ \t]*(?=[0-9A-Fa-f]{{24}}\b{_GAP}={_GAP}\{{)")


def named_configs(pbx: str, project_dir: Path) -> list[Path]:
    """The `.xcconfig` files the project file references, found by following each file reference up through its groups, so a
    configuration in an excluded or deep folder is found too. A reference that can't be followed is left to the walk."""
    objects: dict[str, str] = {}
    for chunk in _OBJECT.split(pbx)[1:]:
        objects[chunk[:24]] = chunk
    parent: dict[str, str] = {}
    for oid, body in objects.items():
        if "isa = PBXGroup;" in body:
            kids = re.search(r"children = \((.*?)\);", body, re.S)
            for kid in re.findall(r"[0-9A-Fa-f]{24}", kids.group(1)) if kids else []:
                parent[kid] = oid

    def field(body: str, key: str) -> str | None:
        m = re.search(rf'\b{key} = (?:"([^"]*)"|([^";\s]+));', body)
        return (m.group(1) if m.group(1) is not None else m.group(2)) if m else None

    found = []
    for oid, body in objects.items():
        if "isa = PBXFileReference;" not in body:
            continue
        path = field(body, "path")
        if not path or not path.endswith(".xcconfig"):
            continue
        tree, parts, cur, seen = field(body, "sourceTree"), [path], oid, {oid}
        while tree == "<group>" and parent.get(cur) not in (None, *seen):  # a file that goes in circles ends the climb
            cur = parent[cur]
            seen.add(cur)
            g = objects[cur]
            if (gp := field(g, "path")) is not None:
                parts.insert(0, gp)
            tree = field(g, "sourceTree")
        if tree == "<absolute>":
            found.append(Path("/".join(parts)))
        elif tree in ("SOURCE_ROOT", "<group>", None):
            found.append(project_dir.joinpath(*parts))
    return found


# What in a project file or an `.xcconfig` says that some target may build for another platform than the Mac.
_OTHER_PLATFORMS = re.compile(
    r"iphoneos|appletvos|watchos|\bxros\b|(?:IPHONEOS|TVOS|WATCHOS|XROS)_DEPLOYMENT_TARGET|SDKROOT = auto")


def _names_other_platforms(project: Path, root: Path) -> bool:
    text, configs = _project_files(project, root)
    for path in configs:
        try:
            text += path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return bool(_OTHER_PLATFORMS.search(text))


def _project_files(project: Path, root: Path) -> tuple[str, list[Path]]:
    """The project file's text and the `.xcconfig` files it names. They're followed through the project's groups; a name
    that can't be followed is looked for by one walk of the clone, a few folders deep."""
    try:
        text = (project / "project.pbxproj").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", []
    configs = [p for p in named_configs(text, project.parent) if p.is_file()]
    wanted = {Path(n).name for n in _XCCONFIG.findall(text)} - {p.name for p in configs}
    if wanted:
        base = len(root.parts)
        for dirpath, dirs, names in os.walk(root):
            here = Path(dirpath)
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP and len(here.parts) - base < _DEPTH]
            configs += [here / n for n in names if n in wanted]
    return text, configs


def _real_platforms(project: Path, found: list[Target], run: Callable) -> list[Target] | None:
    """`-sdk macosx` makes an iPhone-only target say it builds for the Mac, so what each one builds for is asked again without
    it (plan 10 step 10). Only of a project that names another platform: it's a second `xcodebuild`. None when that one
    fails: the first answer stands, and isn't kept."""
    try:
        real = {t.name: t.platforms for t in ask(project, run, sdk=None)}
    except Refusal:
        return None
    return [replace(t, platforms=real.get(t.name) or t.platforms) for t in found]


def key_for(project: Path, root: Path) -> dict:
    """What an answer depends on: the project file, and the `.xcconfig` files it names (a bundle id or the sandbox can live
    in one, and editing it leaves the project file alone)."""
    def stamp(p: Path) -> list:
        st = p.stat()
        return [st.st_mtime_ns, st.st_size]

    def label(p: Path) -> str:
        p = p.resolve()
        return str(p.relative_to(root.resolve())) if p.is_relative_to(root.resolve()) else str(p)

    pbx = project / "project.pbxproj"
    configs = {label(p): stamp(p) for p in _project_files(project, root)[1]}
    return {"format": FORMAT, "project": str(project), "pbx": stamp(pbx) if pbx.exists() else None, "configs": configs}


def config_files(project: Path, root: Path) -> list[Path]:
    """The `.xcconfig` files the project file names: those that are there, and where the missing ones
    `named_configs` can follow would be."""
    text, there = _project_files(project, root)
    return [*there, *(p for p in named_configs(text, project.parent) if p not in there)]


class Cache:
    """One file of answers, for one clone. `before_write` is told the path before it is created (the ledger's record)."""

    def __init__(self, path: Path, before_write: Callable[[Path], None] | None = None):
        self.path = path
        self.before_write = before_write

    def get(self, key: dict) -> list[Target] | None:
        try:
            doc = json.loads(self.path.read_text())
            if doc["key"] != key:
                return None
            return [Target(**{**t, "platforms": tuple(t["platforms"])}) for t in doc["targets"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def last(self) -> list[Target] | None:
        """Whatever was kept last, whether or not the project has changed since. For a restart that must not ask Xcode."""
        try:
            doc = json.loads(self.path.read_text())
            return [Target(**{**t, "platforms": tuple(t["platforms"])}) for t in doc["targets"]]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: dict, targets: list[Target]) -> None:
        """A failure to keep the answer only costs the next start its 2 s."""
        self.write({"key": key, "targets": [asdict(t) for t in targets]})

    def beside(self, name: str) -> "Cache":
        """Another file of answers for the same clone, kept the same way."""
        return Cache(self.path.with_name(name), self.before_write)

    def read(self) -> dict | None:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def write(self, doc: dict) -> None:
        try:
            if self.before_write:
                self.before_write(self.path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(doc, f)
            os.replace(tmp, self.path)
        except OSError:
            pass


def targets(project: Path, root: Path, cache: Cache | None = None, run: Callable = subprocess.run,
            offline: bool = False) -> list[Target]:
    """`offline`: only what was kept (a helper restart finding a running app asks Xcode nothing, which may be slow or fail)."""
    if offline:
        if cache and (kept := cache.last()) is not None:
            return kept
        raise _refusal(project, "there is no kept answer and this isn't the time to ask.")
    key = key_for(project, root) if cache else None
    if cache and (hit := cache.get(key)) is not None:
        return hit
    found = ask(project, run)
    if _names_other_platforms(project, root):
        real = _real_platforms(project, found, run)
        if real is None:
            return found
        found = real
    if cache:
        cache.put(key, found)
    return found


# MARK: Which target is the app


def scheme_file(project: Path, scheme: str) -> Path:
    return project / "xcshareddata" / "xcschemes" / f"{scheme}.xcscheme"


def _scheme_text(project: Path, scheme: str) -> str:
    try:
        return scheme_file(project, scheme).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def scheme_targets(project: Path, scheme: str) -> set[str]:
    """The targets a shared scheme builds, by name; empty when there's no such file."""
    return set(re.findall(r'BlueprintName\s*=\s*"([^"]+)"', _scheme_text(project, scheme)))


def scheme_runs(project: Path, scheme: str) -> str | None:
    """The target a shared scheme *runs* (its Launch action's product), by name. A scheme can reference other targets too, for
    tests or for building, and those say nothing about which app it is."""
    launch = re.search(r"<LaunchAction\b.*?</LaunchAction>", _scheme_text(project, scheme), re.S)
    run = re.search(r"<BuildableProductRunnable\b.*?BlueprintName\s*=\s*\"([^\"]+)\"", launch.group(0), re.S) if launch else None
    return run.group(1) if run else None


def chosen(names: list[str], project: Path, scheme: str | None) -> str | None:
    """Which of `names` (application targets) the config's `scheme` names: by its own name, then by what the shared scheme
    file runs, then by the one target it builds. None when it doesn't settle on one."""
    if not scheme:
        return None
    if scheme in names:
        return scheme
    runs = scheme_runs(project, scheme)
    if runs in names:
        return runs
    built = [n for n in names if n in scheme_targets(project, scheme)]
    return built[0] if len(built) == 1 else None


PLATFORM_NAMES = {"iphoneos": "iOS", "appletvos": "tvOS", "watchos": "watchOS", "xros": "visionOS"}


def no_mac_app(found: list[Target], project: Path) -> Refusal:
    """No application target builds for the Mac: what the project has instead, and what to do (rule 61)."""
    if not found:
        return Refusal("project-no-app", f"`{project.name}` has no application target, so there's no Mac app to run. Start "
                       "Claude in the folder of your Mac app's project.")
    apps = []
    for target in found:
        names = [PLATFORM_NAMES[p] for p in target.platforms if p in PLATFORM_NAMES]
        apps.append(f"`{target.name}` builds for {' and '.join(names) or 'another platform'}")
    return Refusal("project-no-app", f"`{project.name}` has no app for the Mac: {', '.join(apps)}. Swift Live Edit edits SwiftUI "
                   "Mac apps: add a Mac destination to the target in Xcode, or start Claude in a Mac app's folder.")


def pick(found: list[Target], project: Path, scheme: str | None) -> Target:
    """The target that builds for the Mac. With several, the scheme in the config names one; without that, a refusal that
    names them all."""
    macs = [t for t in found if t.mac]
    if not macs:
        raise no_mac_app(found, project)
    if len(macs) == 1:
        return macs[0]
    name = chosen([t.name for t in macs], project, scheme)
    if name:
        return next(t for t in macs if t.name == name)
    raise Refusal("project-several-apps", f"`{project.name}` has more than one Mac app: {', '.join(t.name for t in macs)}. "
                  "Name the one to run as `scheme` in `live-edit.json`.")
