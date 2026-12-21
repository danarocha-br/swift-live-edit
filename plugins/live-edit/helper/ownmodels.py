"""Whose data a copied store is (plan 10 step 7, "Someone else's `default.store`"; built as step 7a).

Unsandboxed apps that give SwiftData no store path all share `~/Library/Application Support/default.store`, and two apps
that name a Core Data container alike share `<name>/<name>.sqlite`. So after the copy, before the app starts on it, every
model in the *copy*, with its columns, must be one of the app's own. If not, the copy is thrown away and the app starts
empty (step 7b wires that in; this module only answers).

The store side: SwiftData and Core Data list their entities in `Z_PRIMARYKEY` (`Z_NAME`, `Z_SUPER`), and keep a root
entity's rows in `Z<NAME>`, one column per stored attribute and per to-one relationship (`Z_PK`, `Z_ENT` and `Z_OPT` are
their own). Read from the copy only, read-only: this never opens a file outside the copies folder.

The app side: its `@Model` classes and the structs they name, from the generator's `survey` (`models`, `structs`), or the
entities of its Core Data model file (`.xcdatamodeld`). Columns are worked out as SwiftData was seen to write them in a
scratch store on 17 Dec 2026: `Z` and the property's name in capitals; none for a to-many relationship; a
Codable struct flattened into a column per stored property of its own. A sub-entity's columns live in its root's table.

Two apps whose models are the same in name and columns can't be told apart: the app then starts on a copy of the other's
data, never on the real file (plan 10 step 7).
"""
from __future__ import annotations

import plistlib
import re
import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

# Tables a SwiftData or Core Data store makes for itself, whatever the model.
OWN_TABLES = {"Z_METADATA", "Z_MODELCACHE", "Z_PRIMARYKEY"}
# SwiftData's history: entities listed in `Z_PRIMARYKEY` (from 16001 in the scratch store) with tables `A<NAME>`.
HISTORY = {"CHANGE", "TRANSACTION", "TRANSACTIONSTRING"}
HISTORY_FIRST_ENT = 16000
# A many-to-many relationship's join table (`Z_2TAGS`): it follows from the entities, so it isn't compared.
JOIN_TABLE = re.compile(r"^Z_\d+[A-Z0-9_]+$")
ROW_COLUMNS = {"Z_PK", "Z_ENT", "Z_OPT"}
# Columns Core Data adds beside a to-one relationship's `Z<REL>`, seen in a scratch store (17 Dec 2026): `Z1_<REL>` when its
# destination has sub-entities (which entity the row points at), and `Z_FOK_<REL>` when the inverse is an ordered to-many.
HELPER_COLUMN = re.compile(r"^Z(?:\d+_|_FOK_)(.+)$")


class NotOurs(Exception):
    """The path given isn't inside the copies folder: this module never reads anything else."""


@dataclass
class Verdict:
    own: bool
    why: str  # "same" | "no-store" | "not-a-store" | "foreign-models" | "columns-differ" | "no-app-models"
    foreign: list[str] = field(default_factory=list)  # models in the copy that aren't the app's
    tables: dict[str, dict] = field(default_factory=dict)  # table → {"missing": [...], "extra": [...]} where columns differ

    def as_json(self) -> dict:
        return {"own": self.own, "why": self.why, "foreign": self.foreign, "tables": self.tables}


# MARK: The store side


@dataclass
class StoreModels:
    entities: set[str]  # the model names the store lists (not SwiftData's history)
    tables: dict[str, set[str]]  # every table → its columns


def read_store(copy_db: Path, copies_root: Path) -> StoreModels | None:
    """The copy's entities and tables. None when it isn't a SwiftData or Core Data store (no `Z_PRIMARYKEY`). Opened
    read-only; refuses a path outside `copies_root`."""
    db = Path(copy_db).resolve()
    if not db.is_relative_to(Path(copies_root).resolve()):
        raise NotOurs(str(copy_db))
    try:
        con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        tables = {name: {row[1] for row in con.execute("SELECT * FROM pragma_table_info(?)", (name,))}
                  for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "Z_PRIMARYKEY" not in tables:
            return None
        rows = list(con.execute("SELECT Z_ENT, Z_NAME FROM Z_PRIMARYKEY"))
    except sqlite3.Error:
        return None
    finally:
        con.close()
    entities = {name for ent, name in rows if not (name in HISTORY and ent > HISTORY_FIRST_ENT)}
    return StoreModels(entities=entities, tables=tables)


# MARK: The app side


@dataclass
class AppModels:
    parents: dict[str, str | None]  # model name → its parent model's name (None for a root)
    columns: dict[str, set[str]]  # model name → the columns of its own properties


def _strip_optional(t: str) -> str:
    t = re.sub(r"\s+", "", t)
    while True:
        if t.endswith("?") or t.endswith("!"):
            t = t[:-1]
        elif t.startswith("Optional<") and t.endswith(">"):
            t = t[len("Optional<"):-1]
        elif t.startswith("Swift.Optional<") and t.endswith(">"):
            t = t[len("Swift.Optional<"):-1]
        else:
            return t


def _element(t: str) -> str | None:
    """`[X]`, `Array<X>`, `Set<X>` (each maybe optional) → X; anything else → None."""
    t = _strip_optional(t)
    if t.startswith("[") and t.endswith("]") and ":" not in t:
        return _strip_optional(t[1:-1])
    m = re.fullmatch(r"(?:Swift\.)?(?:Array|Set|ContiguousArray)<(.+)>", t)
    return _strip_optional(m.group(1)) if m else None


def _last(t: str) -> str:
    return t.split(".")[-1]


def column(name: str) -> str:
    return "Z" + name.upper()


def from_survey(survey: dict) -> AppModels:
    """The app's models from `live-edit-gen survey` (its `models` and `structs`)."""
    models = survey.get("models") or []
    names = {m["name"] for m in models}
    structs: dict[str, list[dict]] = {}
    for s in survey.get("structs") or []:
        structs.setdefault(s["name"], s["properties"])  # the first of a name: two structs alike named are rare [mine]

    def columns_of(props: list[dict], seen: tuple[str, ...]) -> set[str]:
        out: set[str] = set()
        for p in props:
            t = p.get("type")
            if t is None:
                out.add(column(p["name"]))
                continue
            elem = _element(t)
            if elem is not None and _last(elem) in names:
                continue  # to-many: the other side, or a join table, holds it
            base = _last(_strip_optional(t))
            if elem is None and base in structs and base not in seen:
                out |= columns_of(structs[base], seen + (base,))  # a Codable struct, flattened
            else:
                out.add(column(p["name"]))  # an attribute, or a to-one relationship
        return out

    parents = {}
    columns = {}
    for m in models:
        sup = m.get("superclass")
        parents[m["name"]] = _last(sup) if sup and _last(sup) in names else None
        columns[m["name"]] = columns_of(m.get("properties") or [], ())
    return AppModels(parents=parents, columns=columns)


def model_file_contents(model: Path) -> Path | None:
    """The `contents` file of a Core Data model: an `.xcdatamodel`, or an `.xcdatamodeld`'s current version (its
    `.xccurrentversion`, else its only version)."""
    if model.suffix == ".xcdatamodel":
        return model / "contents" if (model / "contents").is_file() else None
    current = model / ".xccurrentversion"
    if current.is_file():
        try:
            name = plistlib.loads(current.read_bytes()).get("_XCCurrentVersionName")
        except Exception:  # noqa: BLE001 - an unreadable marker: fall back to the only version
            name = None
        if name and (model / name / "contents").is_file():
            return model / name / "contents"
    versions = sorted(model.glob("*.xcdatamodel"))
    return versions[0] / "contents" if len(versions) == 1 and (versions[0] / "contents").is_file() else None


class ModelUnreadable(Exception):
    """A Core Data model file the check can't read. Taken as "no model" it would skip the check and keep an unchecked copy,
    so the caller stops instead (`models-unreadable`)."""


def from_core_data(model: Path) -> AppModels:
    """The entities of a Core Data model file: its non-transient attributes and its to-one relationships. Raises
    `ModelUnreadable` when its contents can't be found or parsed."""
    contents = model_file_contents(model)
    if contents is None:
        raise ModelUnreadable(model.name)
    try:
        root = ET.parse(contents).getroot()
    except (ET.ParseError, OSError) as e:
        raise ModelUnreadable(model.name) from e
    parents, columns = {}, {}
    for entity in root.iter("entity"):
        name = entity.get("name")
        if not name:
            continue
        parents[name] = entity.get("parentEntity")
        cols = set()
        for a in entity.findall("attribute"):
            if a.get("transient") != "YES" and a.get("name"):
                cols.add(column(a.get("name")))
        for r in entity.findall("relationship"):
            if r.get("toMany") != "YES" and r.get("transient") != "YES" and r.get("name"):
                cols.add(column(r.get("name")))
        columns[name] = cols
    return AppModels(parents=parents, columns=columns)


def model_files(root: Path, folders: list[str]) -> list[Path]:
    """Core Data model files in the app's folders (in-clone paths), `.xcdatamodeld` first; a version inside one isn't
    counted again."""
    found = []
    for folder in folders:
        base = root / folder
        if not base.is_dir():
            continue
        found += sorted(base.rglob("*.xcdatamodeld"))
        found += [p for p in sorted(base.rglob("*.xcdatamodel")) if p.parent.suffix != ".xcdatamodeld"]
    return found


def app_models(survey: dict | None, core_data: list[Path] = ()) -> AppModels:
    """Both kinds together: a SwiftData app's `@Model` classes and a Core Data app's model files."""
    out = from_survey(survey or {})
    for model in core_data:
        more = from_core_data(model)
        for name, cols in more.columns.items():
            out.columns.setdefault(name, cols)
            out.parents.setdefault(name, more.parents.get(name))
    return out


# MARK: The check


def _root(name: str, parents: dict[str, str | None]) -> str:
    seen = set()
    while parents.get(name) and name not in seen:
        seen.add(name)
        name = parents[name]
    return name


def _helper_of(col: str, expected: set[str]) -> bool:
    """A column Core Data adds beside an expected to-one column (`HELPER_COLUMN`), so not one of the app's own."""
    m = HELPER_COLUMN.match(col)
    return bool(m) and "Z" + m.group(1) in expected


def check(copy_db: Path, copies_root: Path, app: AppModels) -> Verdict:
    """Whether the copy at `copy_db` (inside `copies_root`) holds only the app's own models, each with exactly its columns.
    `own` is False for anything else: a file that isn't a SwiftData or Core Data store, a model that isn't the app's, a
    table the app wouldn't make, or a column missing or extra."""
    if not Path(copy_db).resolve().is_relative_to(Path(copies_root).resolve()):
        raise NotOurs(str(copy_db))
    if not Path(copy_db).is_file():
        return Verdict(own=False, why="no-store")
    if not app.columns:
        return Verdict(own=False, why="no-app-models")
    store = read_store(copy_db, copies_root)
    if store is None:
        return Verdict(own=False, why="not-a-store")
    foreign = sorted(name for name in store.entities if name not in app.columns)
    if foreign:
        return Verdict(own=False, why="foreign-models", foreign=foreign)
    # Each table in the copy is a root model's, a join table, SwiftData's history or the store's own.
    roots = {_root(name, app.parents) for name in store.entities}
    expected: dict[str, set[str]] = {column(r): set() for r in roots}
    for name in store.entities:
        expected[column(_root(name, app.parents))] |= app.columns[name]
    history = {"A" + name for name in HISTORY}
    diffs: dict[str, dict] = {}
    for table, cols in sorted(store.tables.items()):
        if table in OWN_TABLES or table in history or table.startswith("sqlite_") or JOIN_TABLE.match(table):
            continue
        if table not in expected:
            diffs[table] = {"missing": [], "extra": sorted(cols - ROW_COLUMNS), "table": "not the app's"}
            continue
        have = cols - ROW_COLUMNS
        missing = sorted(expected[table] - have)
        extra = sorted(c for c in have - expected[table] if not _helper_of(c, expected[table]))
        if missing or extra:
            diffs[table] = {"missing": missing, "extra": extra}
    for table in sorted(set(expected) - set(store.tables)):
        diffs[table] = {"missing": sorted(expected[table]), "extra": [], "table": "missing"}
    if diffs:
        return Verdict(own=False, why="columns-differ", tables=diffs)
    return Verdict(own=True, why="same")
