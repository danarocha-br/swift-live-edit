"""`live-edit.json`: read, checked strictly, refused by name (spec 3b.1, 3b.2; plan step 4).

The file is inert JSON. Nothing in it is ever run or passed through a shell: values reach `xcodebuild` and the generator as
separate argv items. It is read only at `run` and at Rebuild.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import buildsettings, linked
from .reasons import CONFIG_MISSING, DATA_MISSING, REDIRECT_MISSING, Refusal

FILE_NAME = "live-edit.json"
SCHEMA = 1
SIZE_CAP = 64 * 1024  # [guess] (3b.1)
LIST_CAP = 64  # [guess, mine]: no ticket gives the entry cap
NAMES_CAP = 50  # plan 5 step 8: `components` and `tokens` take at most 50 entries
TOKEN_FAMILIES = {"spacing", "radius", "fontSize", "weight", "colour", "size"}
TYPE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")

TOP_KEYS = {"schema", "entryPoints", "data", "project", "scheme", "copy", "tag", "tokens", "components", "passAlong",
            "pictures", "window"}
COPY_KEYS = {"extra"}
TAG_KEYS = {"include", "exclude"}
DATA_KEYS = {"folder", "file", "base", "lock", "backups", "code", "cloud", "redirect"}
ENTRY_KEYS = {"template", "file", "anchor", "args"}
TEMPLATES = {"reload-start", "attach-window", "hold-keep-open", "root-id", "dataRedirect", "dataRedirectInit"}
REDIRECT_TEMPLATES = {"dataRedirect", "dataRedirectInit"}  # dataRedirectInit: a stored property's initializer (plan 4 step 10)
DATA_REDIRECTS = {"home"}  # plan 10 rule 58: the private home folder is the only value
SIDE_SUFFIXES = ("-wal", "-shm")  # SQLite's files beside the database
DATA_BASES = {"applicationSupport", "container"}  # container: plan 4 step 9 (G3)
BUNDLE_ID = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")  # plain reverse-DNS; at most 255 characters [mine]
CLOUD_VALUES = {"icloud"}
DATA_IMPORTS = ("GRDB", "SQLite3", "SQLite", "CoreData", "SwiftData")  # [guess] (3b.2)
# An import of one of them, however it is written: after attributes (`@preconcurrency`), an access level (`private`), an
# import kind (`import struct GRDB.Row`) or another statement's `;`. Group 1 is the library. Read through `data_import`.
_DATA_IMPORT_LINE = re.compile(
    r"^(?:[^\n]*;)?[ \t]*(?:@\w+(?:\([^)\n]*\))?\s+)*(?:(?:public|package|internal|fileprivate|private)\s+)?"
    r"import\s+(?:(?:typealias|struct|class|enum|protocol|let|var|func)\s+)?(" + "|".join(DATA_IMPORTS) + r")\b", re.M)
# Where a comment or a string starts, in the order Swift reads them. Three quotes open a string only at a line's end.
_NOT_CODE = re.compile(r'//[^\n]*|/\*|(?P<hashes>#*)(?P<quotes>"""(?=[ \t\r]*\n)|")')
_COMMENT_EDGE = re.compile(r"/\*|\*/")

# The window's root view: a type name, or nested ones (`App.LibraryView`). Matched whole (`fullmatch`): a `$` would let a
# trailing newline through, and the name ends up in generated Swift.
WINDOW_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
PLAIN_NAME = re.compile(r"^[A-Za-z0-9 ._-]{1,64}$")  # 64 is [guess] (3b.2)
SCHEME_BYTES = 255 - len(".xcscheme")  # a scheme is a file of its name, and a file's name has 255 bytes


def scheme_name(value: object) -> bool:
    """Whether `value` can be a scheme's name: anything that names its `.xcscheme` file, spaces, hyphens and punctuation
    included (Xcode takes them all). No `/`, so it stays a name in that folder; no control characters or line breaks, which
    no name has and a sentence shouldn't carry. It only ever reaches `xcodebuild` as one argument of its own."""
    if not isinstance(value, str) or not value or "/" in value:
        return False
    if any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in value):
        return False
    return len(value.encode("utf-8")) <= SCHEME_BYTES


@dataclass
class DataSection:
    none: bool
    folder: str | None = None  # None only with `redirect`: the file sits directly in the base
    file: str | None = None
    base: str = "applicationSupport"
    lock: str | None = None
    backups: str | None = None
    code: list[str] = field(default_factory=list)
    cloud: list[str] = field(default_factory=list)
    redirect: str | None = None  # "home": the private home folder keeps the app off its real data (rule 58)

    bundle_id: str | None = None  # container only: the app target's bundle id, read from the project, never the config

    # Where things are. The plugin builds every path from the declared names; no caller joins one itself.

    def real_base(self, home: Path) -> Path:
        if self.base == "container":
            if not self.bundle_id:
                raise Refusal("data-no-bundle-id", "I couldn't read the app's bundle id from the project, so I can't build "
                              "its container path.")
            return home / "Library" / "Containers" / self.bundle_id / "Data" / "Library" / "Application Support"
        return home / "Library" / "Application Support"

    def plain_base(self, home: Path) -> Path:
        """Where an unsandboxed build of the app keeps the same folder: the tagged copy of a container app runs with the
        sandbox off (G3), so its own default path is the plain one."""
        return home / "Library" / "Application Support"

    @property
    def declared(self) -> str:
        """The file as the config names it, relative to the base: `<folder>/<file>`, or `<file>` with no folder."""
        assert not self.none and self.file
        return f"{self.folder}/{self.file}" if self.folder else self.file

    def real_folder(self, home: Path) -> Path:
        """The folder the real file sits in. `applicationSupport`: `~/Library/Application Support/<folder>`. `container` (a
        sandboxed app, G3): `~/Library/Containers/<bundle id>/Data/Library/Application Support/<folder>`. With no folder it's
        the base itself: Application Support is shared with other apps, so a caller must never take it as this app's own."""
        assert not self.none and self.base in DATA_BASES
        base = self.real_base(home)
        return base / self.folder if self.folder else base

    def real_file(self, home: Path) -> Path:
        assert not self.none and self.file
        return self.real_folder(home) / self.file

    def real_lock(self, home: Path) -> Path | None:
        return self.real_folder(home) / self.lock if self.lock else None

    def side_files(self, home: Path) -> list[Path]:
        """The real file's `-wal` and `-shm`."""
        real = self.real_file(home)
        return [real.with_name(real.name + suffix) for suffix in SIDE_SUFFIXES]

    def private_file(self, private_home: Path) -> Path:
        """Where the app looks for the file inside a private home folder (`CFFIXED_USER_HOME`). The copy runs with the
        sandbox off (G3), so even a container app looks in the plain Application Support there."""
        assert not self.none and self.file
        folder = self.plain_base(private_home)
        return (folder / self.folder if self.folder else folder) / self.file


@dataclass
class Config:
    root: Path
    schema: int
    entry_points: list[dict]
    data: DataSection
    project: str | None = None
    scheme: str | None = None
    copy_extra: list[str] = field(default_factory=list)
    tag_include: list[str] | None = None
    tag_exclude: list[str] = field(default_factory=list)
    checksum: str = ""
    components: list[str] | None = None  # plan 5 step 8 (spec 9.10 rule 1): module or folder names; None = not given
    tokens: list[dict] = field(default_factory=list)  # spec 9.10 rule 1: [{type, file, family}]
    # Plan 8 step 16 (#20, rule 49): false, and the helper takes no In the app picture of this app. Off unless the app's
    # live-edit.json says true (step 20): on a large app a picture cost a median 52 ms of the app's main thread and up to 759 ms
    # (step 19), past the 50/100 ms bar, so pictures wait for a later slice.
    pictures: bool = False
    # Plan 10 step 4: the type name of the window's root view, for an app with several windows. A plain name, never code.
    window: str | None = None

    @property
    def private_home(self) -> bool:
        """`"redirect": "home"`: the app runs on a private home folder, behind the guard (rule 58)."""
        return self.data is not None and self.data.redirect is not None


def _line_of(text: str, needle: str) -> int:
    """1-based line of the first `"needle"` key in the raw text, for refusals that name a line."""
    m = re.search(r'"' + re.escape(needle) + r'"\s*:', text)
    return text.count("\n", 0, m.start()) + 1 if m else 1


def _bad(text: str, key: str, sentence_tail: str) -> Refusal:
    return Refusal("config-bad", f"`{FILE_NAME}` line {_line_of(text, key.split('.')[-1])}: {sentence_tail}")


def _unknown(text: str, key: str) -> Refusal:
    return _bad(text, key, f"unknown entry `{key}`")


def _check_keys(text: str, obj: dict, allowed: set[str], prefix: str = "") -> None:
    for k in obj:
        if k not in allowed:
            raise _unknown(text, prefix + k)


def _in_clone(root: Path, rel: object, text: str, key: str, must_exist: bool = False, glob: bool = False) -> str:
    """Relative, no `..`, and after resolving symlinks still inside the clone (3b.1 "Checks on values")."""
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise _bad(text, key, f"`{key}` must be a path inside this folder.")
    parts = Path(rel).parts
    if rel.startswith(("/", "~")) or ".." in parts:
        raise _bad(text, key, f"`{key}` `{rel}` isn't a path inside this folder.")
    probe = rel
    if glob:  # check the fixed part before the first wildcard
        fixed = []
        for p in parts:
            if any(c in p for c in "*?["):
                break
            fixed.append(p)
        probe = os.path.join(*fixed) if fixed else "."
    resolved = (root / probe).resolve()
    real_root = root.resolve()
    if resolved != real_root and real_root not in resolved.parents:
        raise _bad(text, key, f"`{key}` `{rel}` isn't a path inside this folder.")
    if must_exist and not (root / rel).exists():
        raise Refusal("copy-extra-missing", f"`{rel}` is listed in `copy.extra` but isn't in this folder.")
    return rel


def _str_list(text: str, value: object, key: str) -> list:
    if not isinstance(value, list):
        raise _bad(text, key, f"`{key}` must be a list.")
    if len(value) > LIST_CAP:
        raise _bad(text, key, f"`{key}` has more than {LIST_CAP} entries.")
    return value


def read(root: Path) -> Config:
    """Reads and checks `<root>/live-edit.json`, or raises a `Refusal`."""
    path = root / FILE_NAME
    if not path.is_file():
        raise Refusal("config-missing", CONFIG_MISSING)
    return parse(root, path.read_bytes())


def parse(root: Path, raw: bytes) -> Config:
    """`read`'s checks on the bytes of a config that may not be written yet (`onboard`, plan 10 step 9)."""
    import hashlib

    if len(raw) > SIZE_CAP:
        raise Refusal("config-bad", f"`{FILE_NAME}` is larger than 64 KB.")
    try:
        text = raw.decode("utf-8")
        doc = json.loads(text)
    except UnicodeDecodeError:
        raise Refusal("config-bad", f"`{FILE_NAME}` isn't UTF-8 text.")
    except json.JSONDecodeError as e:
        raise Refusal("config-bad", f"`{FILE_NAME}` line {e.lineno}: {e.msg}")
    if not isinstance(doc, dict):
        raise Refusal("config-bad", f"`{FILE_NAME}` line 1: the file must hold one JSON object.")
    _check_keys(text, doc, TOP_KEYS)

    if "schema" not in doc:
        raise _bad(text, "schema", "missing entry `schema`")
    if doc["schema"] != SCHEMA:
        raise _bad(text, "schema", f"`schema` is `{doc['schema']}`; this plugin reads schema {SCHEMA}")

    eps = doc.get("entryPoints")
    if (not eps and not _runs_without_entries(doc.get("data"))) or (not eps and eps not in (None, [])):
        raise Refusal("config-missing", CONFIG_MISSING)  # as ever: no entries, and nothing else that finds the window
    entries = _str_list(text, eps, "entryPoints") if eps else []
    for i, e in enumerate(entries):
        key = f"entryPoints[{i}]"
        if not isinstance(e, dict):
            raise _bad(text, "entryPoints", f"`{key}` must be an object")
        _check_keys(text, e, ENTRY_KEYS, key + ".")
        for k in ("template", "file", "anchor"):
            if not isinstance(e.get(k), str) or not e[k].strip():
                raise _bad(text, "entryPoints", f"`{key}` needs `{k}`")
        if e["template"] not in TEMPLATES:
            raise _bad(text, "template", f"`{e['template']}` isn't an entry-point template I know")
        if "\n" in e["anchor"]:
            raise _bad(text, "anchor", f"`{key}.anchor` must be one line")
        _in_clone(root, e["file"], text, key + ".file")
        args = e.get("args", {})
        if not isinstance(args, dict):
            raise _bad(text, "args", f"`{key}.args` must be an object")
        for name, value in args.items():
            if not isinstance(value, str) or not IDENTIFIER.match(value) or not IDENTIFIER.match(name):
                raise _bad(text, name if isinstance(name, str) else "args", f"`{key}.args.{name}` must be a plain name")

    if "data" not in doc:
        raise Refusal("data-missing", DATA_MISSING)
    data = _data(text, doc["data"], root)
    redirect_entry = next((e["template"] for e in entries if e["template"] in REDIRECT_TEMPLATES), None)
    if data.redirect and redirect_entry:  # rule 58: one way of keeping off the real data, never two
        raise Refusal("redirect-and-entry", f"`data.redirect` and a `{redirect_entry}` entry are both in `{FILE_NAME}`. "
                      "Each app has one way of keeping off its real data: keep one of them.")
    window = doc.get("window")
    if "window" in doc:
        if not isinstance(window, str) or len(window) > 64 or not WINDOW_NAME.fullmatch(window):
            raise _bad(text, "window", "`window` must be the plain name of the window's root view, such as `LibraryView`.")
        if any(e["template"] == "attach-window" for e in entries):
            raise Refusal("window-and-attach", f"`window` and an `attach-window` entry are both in `{FILE_NAME}`. The entry "
                          "already names the window: keep one of them.")
    if not data.none and not data.redirect and not redirect_entry:
        raise Refusal("redirect-missing", REDIRECT_MISSING)
    for e in entries:
        # The template writes `file` as a string literal: it must be the checked `data.file`, nothing else.
        if e["template"] == "dataRedirectInit" and (data.none or e.get("args", {}).get("file") != data.file):
            raise _bad(text, "dataRedirectInit", "the `dataRedirectInit` entry's `file` must be `data.file`")

    project = doc.get("project")
    if project is not None:
        project = _in_clone(root, project, text, "project")
    scheme = doc.get("scheme")
    if scheme is not None and not scheme_name(scheme):
        raise _bad(text, "scheme", "`scheme` must be a scheme's name, with no `/` and no line breaks or other control "
                   "characters")

    copy_extra: list[str] = []
    if "copy" in doc:
        if not isinstance(doc["copy"], dict):
            raise _bad(text, "copy", "`copy` must be an object")
        _check_keys(text, doc["copy"], COPY_KEYS, "copy.")
        for p in _str_list(text, doc["copy"].get("extra", []), "copy.extra"):
            copy_extra.append(_in_clone(root, p, text, "copy.extra", must_exist=True))

    tag_include = None
    tag_exclude: list[str] = []
    if "tag" in doc:
        if not isinstance(doc["tag"], dict):
            raise _bad(text, "tag", "`tag` must be an object")
        _check_keys(text, doc["tag"], TAG_KEYS, "tag.")
        if "include" in doc["tag"]:
            tag_include = [_in_clone(root, p, text, "tag.include", glob=True) for p in _str_list(text, doc["tag"]["include"], "tag.include")]
        tag_exclude = [_in_clone(root, p, text, "tag.exclude", glob=True) for p in _str_list(text, doc["tag"].get("exclude", []), "tag.exclude")]

    if "passAlong" in doc and not isinstance(doc["passAlong"], (dict, list)):
        raise _bad(text, "passAlong", "`passAlong` must be an object or a list")
    pictures = doc.get("pictures", False)
    if not isinstance(pictures, bool):
        raise _bad(text, "pictures", "`pictures` must be true or false.")  # final (round 8)
    components = None
    if "components" in doc:
        components = []
        names = _str_list(text, doc["components"], "components")
        if len(names) > NAMES_CAP:
            raise _bad(text, "components", f"`components` has more than {NAMES_CAP} entries.")
        for v in names:
            if isinstance(v, str) and "/" in v:
                components.append(_in_clone(root, v.rstrip("/"), text, "components"))
            elif isinstance(v, str) and TYPE_NAME.match(v) and ".." not in v:
                components.append(v)
            else:
                raise _bad(text, "components", f"`components` entry `{v}` isn't a module or folder name.")
    tokens: list[dict] = []
    if "tokens" in doc:
        entries = _str_list(text, doc["tokens"], "tokens")
        if len(entries) > NAMES_CAP:
            raise _bad(text, "tokens", f"`tokens` has more than {NAMES_CAP} entries.")
        for t in entries:
            if not isinstance(t, dict) or set(t) - {"type", "file", "family"} or not {"type", "file"} <= set(t):
                raise _bad(text, "tokens", "each `tokens` entry is `{\"type\", \"file\", \"family\"}`.")
            if not isinstance(t["type"], str) or not TYPE_NAME.match(t["type"]):
                raise _bad(text, "tokens", f"`tokens` type `{t['type']}` isn't a type name.")
            rel = _in_clone(root, t["file"], text, "tokens")
            if not rel.endswith(".swift") or not (root / rel).is_file():
                raise _bad(text, "tokens", f"`tokens` file `{rel}` isn't a Swift file in this folder.")
            fam = t.get("family")
            if fam is not None and fam not in TOKEN_FAMILIES:
                raise _bad(text, "tokens", f"`tokens` family `{fam}` isn't one of {', '.join(sorted(TOKEN_FAMILIES))}.")
            tokens.append({"type": t["type"], "file": rel, "family": fam})

    return Config(
        root=root, schema=SCHEMA, entry_points=entries, data=data, project=project, scheme=scheme,
        copy_extra=copy_extra, tag_include=tag_include, tag_exclude=tag_exclude,
        checksum=hashlib.sha256(raw).hexdigest(), components=components, tokens=tokens, pictures=pictures, window=window,
    )


def _runs_without_entries(value: object) -> bool:
    """Entry points are optional when something else finds the window: an app that keeps no data, or one on the private home
    folder. Only whether `redirect` is there is asked; the section is checked in full afterwards."""
    return value == "none" or (isinstance(value, dict) and "redirect" in value)


def _data(text: str, value: object, root: Path) -> DataSection:
    if value == "none":
        return DataSection(none=True)
    if not isinstance(value, dict):
        raise _bad(text, "data", "`data` must be an object or \"none\"")
    _check_keys(text, value, DATA_KEYS, "data.")
    redirect = None
    if "redirect" in value:
        redirect = value["redirect"]
        if not isinstance(redirect, str) or redirect not in DATA_REDIRECTS:
            raise Refusal("data-bad-redirect", f"`data.redirect` `{redirect}` isn't one I know. The only one is `home`.")
    if "folder" not in value and not redirect:
        raise Refusal("data-folder-missing", "`data.folder` is missing. It can be left out only with `\"redirect\": "
                      "\"home\"`: add the folder, or add `redirect`.")
    if "file" not in value:
        raise _bad(text, "data", "missing entry `data.file`")
    base = value.get("base", "applicationSupport")
    if base not in DATA_BASES:
        raise Refusal("data-bad-base", f"`data.base` `{base}` isn't one I know. It must be `applicationSupport` or "
                      "`container`.")
    for k in ("folder", "file", "lock", "backups"):
        if k in value:
            v = value[k]
            if not isinstance(v, str) or not PLAIN_NAME.match(v) or v.startswith(".") or v.strip() != v:
                kind = "file" if k in ("file", "lock") else "folder"
                raise Refusal("data-bad-name", f"`data.{k}` `{v}` isn't a plain {kind} name.")
    code = [_in_clone(root, p, text, "data.code") for p in _str_list(text, value.get("code", []), "data.code")]
    cloud = _str_list(text, value.get("cloud", []), "data.cloud")
    for c in cloud:
        if c not in CLOUD_VALUES:
            raise _bad(text, "cloud", f"`data.cloud` `{c}` isn't one I know. The only one is `icloud`")
    return DataSection(
        none=False, folder=value.get("folder"), file=value["file"], base=base, lock=value.get("lock"),
        backups=value.get("backups"), code=code, cloud=cloud, redirect=redirect,
    )


def _end_of(src: str, m: re.Match) -> int | None:
    """Where the comment or string that starts at `m` ends, or None when it never does."""
    if m["quotes"] is None:
        if m[0] != "/*":
            return m.end()  # a line comment
        depth, at = 1, m.end()
        while depth:  # Swift's block comments nest
            edge = _COMMENT_EDGE.search(src, at)
            if edge is None:
                return None
            depth += 1 if edge[0] == "/*" else -1
            at = edge.end()
        return at
    one_line = m["quotes"] == '"'
    # An escape (`\"`, or `\#"` in a raw string), the closing quotes, or the end of a one-line string's line.
    edges = re.compile(rf'\\{m["hashes"]}.|{m["quotes"]}{m["hashes"]}' + (r"|\n" if one_line else ""), re.S)
    for edge in edges.finditer(src, m.end()):
        if one_line and edge[0].endswith("\n"):
            return None
        if edge[0].startswith('"'):
            return edge.end()
    return None


def data_import(src: str) -> str | None:
    """The data library this Swift file imports, or None. One rule for every detection. Comments and strings are blanked
    first, so an import shown in one doesn't count. One that never closes isn't blanked: missing a real import would open
    the app's real data, and counting one too many only asks a question."""
    out, at = [], 0
    while m := _NOT_CODE.search(src, at):
        end = _end_of(src, m)
        if end is None:
            end = m.end()
            out.append(src[at:end])
        else:
            out.append(src[at:m.start()] + re.sub(r"[^\n]", " ", src[m.start():end]))
        at = end
    found = _DATA_IMPORT_LINE.search("".join(out) + src[at:])
    return found.group(1) if found else None


def check_none_contradicted(config: Config, swift_files: list[str]) -> None:
    """`"data": "none"` is refused when detection finds data code (3b.2). `swift_files` are in-clone paths in scope."""
    if not config.data.none:
        return
    for rel in swift_files:
        try:
            src = (config.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        library = data_import(src)
        if library:
            raise Refusal(
                "data-none-contradicted",
                f"`data` says none, but `{rel}` imports {library}. Say where the data is.",
            )


# MARK: The default tag scope and app module, from the Xcode project (3b.1 `tag.include` default, 14.4 row 9)


def projects(root: Path) -> list[Path]:
    """The Xcode projects in the folder and one level below it."""
    return sorted(root.glob("*.xcodeproj")) + sorted(root.glob("*/*.xcodeproj"))


def find_project(config: Config) -> Path:
    if config.project:
        if not (config.root / config.project).is_dir():
            raise Refusal(
                "project-missing",
                f"`{FILE_NAME}` names the project `{config.project}`, and there's no project at that path. Update "
                f"`project` in `{FILE_NAME}`.",
            )
        return config.root / config.project
    found = projects(config.root)
    if not found:
        raise _no_project(config.root)
    if len(found) > 1:
        names = ", ".join(str(p.relative_to(config.root)) for p in found)
        raise Refusal(
            "project-ambiguous",
            f"I found {len(found)} Xcode projects ({names}). Name one as `project` in `{FILE_NAME}`.",
        )
    return found[0]


def _no_project(root: Path) -> Refusal:
    """Says what is there instead: a Swift package or a workspace alone builds no app the plugin can run."""
    patterns = ("Package.swift", "*/Package.swift", "*.xcworkspace", "*/*.xcworkspace")
    others = [p for pattern in patterns for p in sorted(root.glob(pattern))]
    only = f", only {', '.join(f'`{p.relative_to(root)}`' for p in others[:3])}" if others else ""
    return Refusal(
        "no-xcode-project",
        f"I found no Xcode project (`.xcodeproj`) in this folder or one below it{only}. Swift Live Edit builds your app from its "
        "Xcode project: start Claude in the folder that has it, or make one for the app in Xcode.",
    )


@dataclass
class ProjectFacts:
    project: str  # in-clone path of the .xcodeproj
    app_module: str
    app_folders: list[str]  # synchronized root groups of the app target
    packages: list[str]  # local package folders
    bundle_id: str | None = None  # the app target's Debug PRODUCT_BUNDLE_IDENTIFIER, as Xcode resolves it
    classic: bool = False  # no synchronized folders: new files reach a target only through the project file (Maccy)
    sandboxed: bool = False  # the build setting or the entitlements file turns the App Sandbox on (the tagged copy turns it off, G3)
    target_name: str | None = None  # the app target's name as written in the project
    product_name: str | None = None  # PRODUCT_NAME
    entitlements: str | None = None  # CODE_SIGN_ENTITLEMENTS, as the project names it (relative to the project's folder)
    platforms: list[str] = field(default_factory=list)  # SUPPORTED_PLATFORMS of the app target
    app_groups: list[str] | None = field(default_factory=list)  # the entitlements' App Groups; None: a file is named but
    #                                                               can't be read (plan 10 step 5: refused with `redirect`)
    linked_globs: list[str] | None = None  # the package folders the app is built from; None: all their `Sources`
    narrowed: bool = False  # the scan reads only those: a private home, or no data (not with `dataRedirect` entries)
    app_name: str = ""  # the app's identity: the target's name as a plain identifier. Working copies, the data line and the
    #                     process are named by it, so it stays what it was before step 3. `app_module` is the Swift module.

    def __post_init__(self) -> None:
        if not self.app_name:
            self.app_name = self.app_module


def check_bundle_id(value: str | None) -> str:
    """A container path is built from it, so it must be one plain reverse-DNS name (letters, digits, `.`, `-`)."""
    if not value or len(value) > 255 or not BUNDLE_ID.match(value) or ".." in value:
        raise Refusal("data-bad-bundle-id", f"The app's bundle id `{value}` isn't one I can build a container path from.")
    return value


@dataclass
class Layout:
    """What the project file says about where the code is. Build settings don't carry it."""
    proj: Path
    folders: list[str]
    packages: list[str]
    classic: bool
    app_names: list[str]  # the application targets' names as the project file writes them, for the classic fallback


def project_layout(config: Config) -> Layout:
    proj = find_project(config)
    pbx = (proj / "project.pbxproj").read_text(encoding="utf-8", errors="replace")
    project_dir = proj.parent
    folders = []
    for block in buildsettings.object_bodies(pbx, "PBXFileSystemSynchronizedRootGroup"):
        m = re.search(r"\n\s*path = \"?([^\";]+)\"?;", block)
        if m:
            rel = os.path.relpath(project_dir / m.group(1), config.root)
            if not rel.lower().rstrip("/").endswith("tests"):
                folders.append(rel)
    packages = []
    for m in re.finditer(r"isa = XCLocalSwiftPackageReference;\s*relativePath = \"?([^\";]+)\"?;", pbx):
        packages.append(os.path.relpath(os.path.normpath(project_dir / m.group(1)), config.root))
    names = []
    for block in buildsettings.object_bodies(pbx, "PBXNativeTarget"):
        if 'productType = "com.apple.product-type.application"' in block:
            m = re.search(r"\n\s*name = \"?([^\";]+)\"?;", block)
            if m:
                names.append(m.group(1))
    return Layout(proj, folders, packages, "PBXFileSystemSynchronizedRootGroup" not in pbx, names)


def classic_folder(config: Config, layout: Layout, names: list[str]) -> list[str]:
    """No synchronized folders [mine]: the folder named like the app target, beside the project, is the app's folder
    (Maccy, the stand-in). Its Swift files are the default scope and the runtime's place when there's no package."""
    if layout.classic and not layout.folders:
        for name in names:
            if (layout.proj.parent / name).is_dir():
                return [os.path.relpath(layout.proj.parent / name, config.root)]
    return []


def scope_of(config: Config) -> list[str]:
    """`default_scope` without asking Xcode anything: it needs only the project file's layout."""
    layout = project_layout(config)
    selected = buildsettings.chosen(layout.app_names, layout.proj, config.scheme)  # the same app as `project_facts` picks
    folders = layout.folders or classic_folder(config, layout, [selected] if selected else layout.app_names)
    return default_scope(ProjectFacts(str(layout.proj.relative_to(config.root)), "", sorted(folders), sorted(layout.packages)))


APP_GROUPS_KEY = "com.apple.security.application-groups"
SANDBOX_KEY = "com.apple.security.app-sandbox"


def _entitlements(root: Path, project_dir: Path, entitlements: str | None) -> dict | None:
    """The entitlements file the project names, read; `{}` when it names none. None when it names one that is missing,
    outside the clone or can't be read."""
    if not entitlements:
        return {}
    ent = (project_dir / entitlements).resolve()
    if not (ent.is_file() and ent.is_relative_to(root.resolve())):
        return None
    import plistlib  # noqa: PLC0415
    try:
        doc = plistlib.loads(ent.read_bytes())
    except Exception:  # noqa: BLE001 - any damage: not read
        return None
    return doc if isinstance(doc, dict) else None


def _app_groups(doc: dict | None) -> list[str] | None:
    if doc is None:
        return None
    groups = doc.get(APP_GROUPS_KEY) or []
    return [str(g) for g in groups] if isinstance(groups, list) else None


def check_app_groups(config: Config, facts: ProjectFacts) -> None:
    """Plan 10 step 5, Q8: an app on the private home folder that gives SwiftData no path (no `data.folder`: its store is
    SwiftData's default), with an App Group in its entitlements, is refused at start. SwiftData then puts the default store in
    the first App Group's folder, which the private home doesn't move, and the app's data isn't where a copy is made from. A
    file that can't be read counts as one that may hold a group (rule 57: fail closed). An app that names its folder builds
    its own path; an App Group it uses in code is the scan's case 6. Today's configs, with their own redirect, are not asked."""
    if not config.private_home or config.data.folder is not None:
        return
    if facts.app_groups is None:
        raise Refusal(
            "entitlements-unreadable",
            f"The project names `{facts.entitlements}` as the app's entitlements, but I couldn't read its App Groups, so I "
            "can't tell whether the app keeps its data in one. Fix the file or its path in Xcode, then run /swift-live-edit:run again.",
        )
    if facts.app_groups:
        raise Refusal(
            "app-group-entitlement",
            f"`{facts.entitlements}` gives the app the App Group `{facts.app_groups[0]}`, and SwiftData keeps a store with no "
            "path of its own in that group's folder, which a run on a private copy can't move. So I can't run this app yet: "
            "ask Claude whether the app still needs the App Group.",
        )


def project_facts(config: Config, cache: buildsettings.Cache | None = None, run=subprocess.run,
                  offline: bool = False) -> ProjectFacts:
    """The facts a setup works from. Where the code is comes from the project file. The rest (bundle id, sandbox,
    entitlements, platforms, product and module name) comes from Xcode's own build settings (plan 10 step 3), kept in `cache`
    for the next start. The entitlements file is read every time: it's cheap, and it can change without the project."""
    layout = project_layout(config)
    proj = layout.proj
    project_dir = proj.parent
    app = buildsettings.pick(buildsettings.targets(proj, config.root, cache, run, offline), proj, config.scheme)
    folders = layout.folders or classic_folder(config, layout, [app.name])
    entitlements_doc = _entitlements(config.root, project_dir, app.entitlements)
    sandboxed = app.sandbox or (entitlements_doc or {}).get(SANDBOX_KEY) is True  # unreadable: not taken as on
    if config.data and not config.data.none and (config.data.base == "container" or config.data.redirect == "home"):
        # from the project, never from the config (G3); a private home's folder name uses it too (plan 10 step 7)
        config.data.bundle_id = check_bundle_id(app.bundle_id)
    linked_globs = None
    if layout.packages and config.data:
        linked_globs = linked.sources(proj, config.root, sorted(layout.packages), cache=cache, run=run, offline=offline)
    return ProjectFacts(str(proj.relative_to(config.root)), app.module, sorted(folders), sorted(layout.packages),
                        app.bundle_id, linked_globs=linked_globs,
                        narrowed=bool(config.data and (config.data.none or config.private_home)), classic=layout.classic,
                        sandboxed=sandboxed, target_name=app.name,
                        product_name=app.product_name, entitlements=app.entitlements, platforms=list(app.platforms),
                        app_groups=_app_groups(entitlements_doc),
                        app_name=re.sub(r"[^A-Za-z0-9_]", "_", app.name))


def _package_sources(package: str) -> str:
    return os.path.normpath(os.path.join(package, "Sources"))  # a package at the root is ".", which no glob matches


def default_scope(facts: ProjectFacts) -> list[str]:
    """The app target's folders and every local package's `Sources`, minus tests (the generator drops test paths)."""
    return [f"{f}/**" for f in facts.app_folders] + [f"{_package_sources(p)}/**" for p in facts.packages]


def scan_scope(facts: ProjectFacts) -> list[str]:
    """What the generator reads for refusals and its survey, and the helper for data code: the default scope, without the
    package targets the app doesn't link (plan 10 step 10). Only for an app on the private home folder, or with no data: a
    `dataRedirect` app's scan reads what it always did."""
    return built_scope(facts) if facts.linked_globs is not None and facts.narrowed else default_scope(facts)


def built_scope(facts: ProjectFacts) -> list[str]:
    """The code the app is built from: its folders and the package targets it links (every one that's found, when that
    can't be told), or the default scope when the packages weren't asked about."""
    if facts.linked_globs is None:
        return default_scope(facts)
    return ([f"{f}/**" for f in facts.app_folders] + facts.linked_globs) or default_scope(facts)


def _within(folder: str, parent: str) -> bool:
    return parent == "." or folder == parent or folder.startswith(parent + "/")


def library_scope(facts: ProjectFacts) -> list[str]:
    """Each local package's `Sources` (and the target folders read of them), for the generator: a `@main` or a `main.swift`
    there is a tool's or a preview app's, not where this app starts (plan 10 step 10). Not one that shares a folder with the
    app target's own: then nothing says whose a file is, and it counts."""
    apps = [os.path.normpath(f) for f in facts.app_folders]
    read = (g.removesuffix("**").rstrip("/") or "." for g in facts.linked_globs or [])  # "**": the clone's root
    folders = [*map(_package_sources, facts.packages), *read]
    return [f"{s}/**" for s in dict.fromkeys(folders) if not any(_within(a, s) or _within(s, a) for a in apps)]


def gen_options(config: Config, facts: ProjectFacts, runtime_source: Path | None) -> dict:
    """The generator's options (its `GenOptions`), from the checked config and the project facts."""
    scope = default_scope(facts)
    opts: dict = {
        "tagInclude": config.tag_include if config.tag_include is not None else scope,
        "tagExclude": config.tag_exclude,
        "scanInclude": scan_scope(facts),
        "appModule": facts.app_module,
        "copyExtra": config.copy_extra,
        "liveOverride": True,  # the value override (spec 4.2, plan step 15)
        "entryPoints": [  # may be empty: the generator then finds the window itself (plan 10 step 5)
            {"template": e["template"], "file": e["file"], "anchor": e["anchor"], "args": e.get("args", {})}
            for e in config.entry_points
        ],
    }
    if packages := library_scope(facts):
        opts["packages"] = packages
    if config.private_home:
        opts["redirect"] = config.data.redirect  # the guard and the window hook go into the App (rule 57)
    if config.window:
        opts["window"] = config.window
    if runtime_source is not None:
        opts["runtimeSource"] = str(runtime_source)
    if len(facts.app_folders) == 1:
        opts["runtimeAppFolder"] = facts.app_folders[0]  # used only when no local package can hold the runtime
    if not config.data.none:
        opts["data"] = {"file": config.data.file, **({"folder": config.data.folder} if config.data.folder else {})}
    if (built := built_scope(facts)) != opts["scanInclude"]:  # for the outside-home check: a test-support library's database isn't the app's
        opts["storeInclude"] = built
    return opts
