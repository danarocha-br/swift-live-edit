"""`swift-live-edit onboard` (plan 10 step 9): the `live-edit.json` this folder's app needs, worked out from its Xcode project and
its code, and what a run with it would do. Or why it can't run.

It runs without the helper, starts nothing, builds nothing but the generator, and writes nothing in the folder: the file is
Claude's to write, on the user's yes (rule 59). It never opens real data: it only asks whether a file is there (rule 60).

What it can't tell from the code it asks, with the line to read, and never guesses. A config it proposes has been through
the same checks a start makes of one, and the generator's `scan` and `all` into a folder that's thrown away.
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import build, buildsettings, config, datamode, setup
from .paths import Paths
from .reasons import Refusal, data_not_a_file, shared_line

APPLICATION_SUPPORT = ["Library", "Application Support"]
WINDOWS = ("windowGroup", "window")
ANSWERS = ("project", "scheme", "window")  # what a question's choice sets before there's a `data` to check

# The data libraries `survey` can find the opening of, and the `store.kind` that shows it did.
OPENED = {"SwiftData": "swiftData", "CoreData": "coreData", "GRDB": "sqlite", "SQLite": "sqlite", "SQLite3": "sqlite"}
OTHER_DATABASES = ("RealmSwift", "Realm", "FMDB", "ObjectBox", "CouchbaseLiteSwift", "MMKV")  # not SQLite's, or not read
# Modules that keep no data of the app's: `"data": "none"` is proposed only when every other import is one of these, or one
# of the project's own [mine]. A module not here is a question, so the list being short costs a question, never data.
HARMLESS = frozenset("""
    AVFoundation AVKit Accelerate AppIntents AppKit ApplicationServices Carbon Charts Cocoa Combine CoreAudio CoreGraphics
    CoreImage CoreLocation CoreText CoreTransferable CoreVideo CryptoKit Darwin Dispatch Foundation FoundationModels IOKit
    ImageIO LinkPresentation MapKit Metal MetalKit Network OSLog Observation PDFKit PhotosUI QuartzCore QuickLook
    QuickLookUI SceneKit ScreenCaptureKit Security ServiceManagement SpriteKit Swift SwiftUI Symbols TipKit
    UniformTypeIdentifiers UserNotifications Vision WidgetKit os simd
""".split())

COPIED = "Only the database is copied. Other files the app keeps start empty."
SETTINGS = "Its settings start at their defaults."
NO_FILE = "There's no database at `{path}` yet, so the app starts empty."
REAL_FILES = "Files the app remembers, or that you open in it, are your real ones."
ICLOUD = ("The app syncs its data with iCloud, so a copy can't protect it: the first start waits until you press "
          "`Start anyway` on the inspector page (`/swift-live-edit:inspector` opens it).")

# The summary's other lines (plan 10 step 11).
WINDOW = "The window you edit: `{name}` (`{file}`)."
WINDOW_UNNAMED = "The window you edit is the one in `{file}`."
WINDOW_ENTRIES = "The window you edit is the one `entryPoints` names, in {files}."
COPY_OF = "The app runs on a copy of `{path}`."
# The summary's own, not the panel's `NONE_DECLARED`: no file has said it yet, and it says what `"none"` costs (S10-43).
NO_DATA = ("The file below says this app keeps no data files, so a run makes no copy and doesn't keep the app away from "
           "your files.")
REAL_FILE_PLACES = "{note} See {places}."
UNCOMMITTED = f"`{config.FILE_NAME}` stays uncommitted: commit it yourself if you want to keep it with the project."


def propose(worktree: Path | str, candidate: str | bytes | None = None, *, paths: Paths) -> dict:
    """The proposal for `worktree`, or for the config `candidate` would write there. `ok` false: a start would refuse.
    With `config` null there are `questions` left: put each answer's `set` into `partial` and pass it back as `candidate`,
    which is worked out further while it has no `data`."""
    worktree = Path(worktree)
    try:
        answers = _answers(candidate)
        if answers is not None:
            found = _work_out(paths, worktree, answers)
            if found.questions:
                return {"ok": True, "config": None, "partial": found.doc, "summary": found.summary,
                        "questions": found.questions}
            candidate = json.dumps(found.doc, indent=2) + "\n"
        return _checked(paths, worktree, candidate)
    except Refusal as r:
        return {"ok": False, **r.as_json()}
    except (build.BuildFailed, OSError, subprocess.SubprocessError) as e:
        failed = Refusal("onboard-failed", f"I couldn't work out this app's `{config.FILE_NAME}`. Run /swift-live-edit:run again; "
                         f"if it happens again, ask Claude to look at this error: {str(e)[:600]}")
        return {"ok": False, **failed.as_json()}


def _answers(candidate: str | bytes | None) -> dict | None:
    """What is already answered, when `candidate` is no config yet (none, or a `partial` with choices put in). None for a
    file to check as it stands."""
    if candidate is None:
        return {}
    try:
        doc = json.loads(candidate)
    except ValueError:
        return None  # `config.parse` says what's wrong
    if not isinstance(doc, dict) or doc.get("schema") != config.SCHEMA or set(doc) - {"schema", *ANSWERS}:
        return None
    return {k: doc[k] for k in ANSWERS if k in doc}


# MARK: The checks a start makes


def _checked(paths: Paths, worktree: Path, candidate: str | bytes) -> dict:
    raw = candidate.encode("utf-8") if isinstance(candidate, str) else candidate
    cfg = config.parse(worktree, raw)
    facts = config.project_facts(cfg, cache=setup.facts_cache(paths, worktree))
    ctx = setup.Context(paths, worktree, cfg, facts)
    setup.check_config(ctx)
    if cfg.private_home:
        datamode.inside_home(paths, paths.copies)
    build.find_scheme(worktree / facts.project, cfg.scheme, facts.target_name)
    build.check_scheme(worktree / facts.project, facts.project, cfg.scheme)
    if not cfg.data.none:
        _check_real_file(cfg.data.real_file(paths.app_home))
    survey, question = _trial_start(ctx, build.ensure_generator(paths))
    if question:
        return {"ok": True, "config": None, "partial": json.loads(raw), "summary": _summary(ctx, survey),
                "questions": [question]}
    return {"ok": True, "config": json.loads(raw), "text": raw.decode("utf-8"), "summary": _summary(ctx, survey),
            "questions": []}


def _check_real_file(real: Path) -> None:
    """A start copies a regular file only. Asked with `stat`: the file is never opened (rule 60), so a file that isn't a
    database is found at the start, not here."""
    try:
        mode = os.stat(real).st_mode
    except OSError:
        return  # missing or not ours to ask: a start says so itself
    if not stat.S_ISREG(mode):
        raise data_not_a_file(str(real))


def _scan_argv(worktree: Path, folder: str, options: dict) -> list[str]:
    """`<real> <copy> <state> --options <file>`, with the copy, the state and the options all in `folder`."""
    path = Path(folder) / "options.json"
    path.write_text(json.dumps(options))
    return [str(worktree), os.path.join(folder, "copy"), os.path.join(folder, "state"), "--options", str(path)]


def _survey(gen: Path, argv: list[str]) -> dict:
    return setup.run_pass(gen, "survey", [argv[0], *argv[-2:]], "survey-failed")


def _trial_start(ctx: setup.Context, gen: Path) -> tuple[dict, dict | None]:
    """The generator's `survey`, then its part of a start into a folder that's thrown away. With the survey, the question
    that's left when the config doesn't name a window yet: which of several (`window`), or one the generator can't hook by
    itself (`entryPoints`)."""
    with tempfile.TemporaryDirectory(prefix="live-edit-onboard-") as tmp:
        argv = _scan_argv(ctx.worktree, tmp, config.gen_options(ctx.config, ctx.facts, build.RUNTIME_SRC))
        survey = _survey(gen, argv)
        setup.run_pass(gen, "scan", argv, "scan-failed")
        if ctx.config.data.none and survey["appGroups"]:
            _refuse_app_group(ctx, gen)
        refusal = survey.get("refusal")
        if refusal and refusal["id"] == "no-window" and not ctx.config.entry_points:
            return survey, _hand_off(ctx.facts, survey)
        if refusal and refusal["id"] == "several-windows" and not ctx.config.window:
            # Asked, not refused: another question was answered first, or the config is being repaired (plan 10 step 11).
            if which := _window_question(ctx.facts, survey):
                return survey, which
        setup.run_pass(gen, "all", argv, "gen-failed")
        return survey, None


def _refuse_app_group(ctx: setup.Context, gen: Path) -> None:
    """A run with `"data": "none"` has no private home, so no scan of one, and the App Group would stay shared with the
    real app. The private home's scan says so in step 5's own words: an App Group is what it reports first."""
    with tempfile.TemporaryDirectory(prefix="live-edit-onboard-") as tmp:
        options = {**config.gen_options(ctx.config, ctx.facts, build.RUNTIME_SRC), "redirect": "home"}
        setup.run_pass(gen, "scan", _scan_argv(ctx.worktree, tmp, options), "scan-failed")


def _hand_off(facts: config.ProjectFacts, survey: dict) -> dict:
    """The app shows its window another way than a scene the generator hooks (plan 10 Q10): what was found, for Claude to
    read and write `entryPoints` from."""
    app = survey["app"]
    if look := list(survey["ownWindows"]):
        found = f"the code has a window or panel of its own ({_lines(look[:3])})"
    elif scenes := survey["scenes"]:
        names = ", ".join(s["root"] or s["title"] or s["name"] for s in scenes)
        found = f"its scenes are {names} (`{app['file']}`)"
        look = [{"file": app["file"], "line": s["line"]} for s in scenes]
    else:
        found = f"I read no scene in its `body` (`{app['file']}`)"
        look = [{"file": app["file"], "line": app["line"]}]
    if app["delegate"]:
        found += f", and its app delegate is `{app['delegate']}`"
    return _question(
        "entry-points", f"`{facts.app_name}` has no `WindowGroup` or `Window` Swift Live Edit can hook by itself: {found}. Read "
        "that code and add `entryPoints` for the window you want to edit (`reload-start` and `attach-window`).",
        look=look, choices=[])


# MARK: Working it out


@dataclass
class Found:
    doc: dict
    questions: list = field(default_factory=list)
    summary: dict = field(default_factory=dict)


def _question(kind: str, sentence: str, **more) -> dict:
    return {"id": kind, "sentence": sentence, **more}


def _unfinished(worktree: Path, doc: dict, data: dict | str = "none") -> config.Config:
    """The config so far, read by `config.parse` itself: enough to ask the project its facts before `data` is settled."""
    return config.parse(worktree, json.dumps({**doc, "data": data}).encode())


def _shared_schemes(project: Path) -> list[str]:
    """The shared schemes a config can name: the ones offered are ones a start takes."""
    found = (project / "xcshareddata" / "xcschemes").glob("*.xcscheme")
    return sorted(p.stem for p in found if config.scheme_name(p.stem))


def _scheme_for(project: Path, target: str) -> str | None:
    """The shared scheme that runs `target`: the one of that name, or the only one."""
    runs = [s for s in _shared_schemes(project) if buildsettings.scheme_runs(project, s) == target]
    if target in runs:
        return target
    return runs[0] if len(runs) == 1 else None


def _work_out(paths: Paths, worktree: Path, answers: dict) -> Found:
    doc: dict = {"schema": config.SCHEMA, **answers}
    projects = config.projects(worktree)
    if len(projects) > 1 and "project" not in answers:
        names = [str(p.relative_to(worktree)) for p in projects]
        return Found(doc, [_question(
            "project", f"This folder has more than one Xcode project ({', '.join(names)}). Which one is the app you want "
            "to edit?", choices=[{"label": n, "set": {"project": n}} for n in names])])

    skeleton = _unfinished(worktree, doc)
    cache = setup.facts_cache(paths, worktree)
    try:
        facts = config.project_facts(skeleton, cache=cache)
    except Refusal as r:
        if r.id != "project-several-apps":
            raise
        project = config.find_project(skeleton)
        apps = [t.name for t in buildsettings.targets(project, worktree, cache) if t.mac]
        return Found(doc, [_question(
            "scheme", f"`{project.name}` has more than one Mac app: {', '.join(apps)}. Which one do you want to edit?",
            choices=[{"label": n, "set": {"scheme": _scheme_for(project, n) or n}} for n in apps])])

    questions = []
    project = worktree / facts.project
    try:
        build.find_scheme(project, skeleton.scheme, facts.target_name)
        build.check_scheme(project, facts.project, skeleton.scheme)
    except Refusal:
        scheme = _scheme_for(project, facts.target_name)
        schemes = _shared_schemes(project)
        if scheme:
            doc["scheme"] = scheme
        elif len(schemes) > 1:
            questions.append(_question(
                "scheme", f"`{project.name}` shares more than one scheme ({', '.join(schemes)}). Which one builds "
                f"`{facts.target_name}`?", choices=[{"label": n, "set": {"scheme": n}} for n in schemes]))
        elif schemes:
            doc["scheme"] = facts.target_name  # the one shared scheme runs something else: the target's own
        else:
            doc.pop("scheme", None)  # it names one that's gone, and none is shared: the target's own is built

    gen = build.ensure_generator(paths)
    ctx = setup.Context(paths, worktree, skeleton, facts)
    with tempfile.TemporaryDirectory(prefix="live-edit-onboard-") as tmp:
        options = {"appModule": facts.app_module, "scanInclude": config.scan_scope(facts), "redirect": "home",
                   "packages": config.library_scope(facts)}
        if skeleton.window:
            options["window"] = skeleton.window
        argv = _scan_argv(worktree, tmp, options)
        survey = _survey(gen, argv)
        refusal = survey.get("refusal")
        hand_off = None
        if refusal and refusal["id"] == "no-window":
            hand_off = _hand_off(facts, survey)
        elif refusal:
            window = _window_question(facts, survey) if refusal["id"] == "several-windows" else None
            if window is None:
                raise Refusal(refusal["id"], refusal["error"])
            questions.append(window)
        try:
            data, question = _database(ctx, survey)
        except Refusal as r:
            if r.id == "database-unnamed":
                setup.run_pass(gen, "scan", argv, "scan-failed")  # a more exact refusal, when there is one
            raise
        if question:
            questions.append(question)
        if hand_off:  # last: its answer is a config, which `config.parse` reads only once `data` is settled
            questions.append(hand_off)
        if data != "none":  # what the private home folder can't move: refused before any question is asked
            setup.run_pass(gen, "scan", argv, "scan-failed")
        if isinstance(data, dict):  # an App Group in the entitlements alone, which the scan doesn't see
            config.check_app_groups(_unfinished(worktree, doc, data), facts)
    if data is not None:
        doc["data"] = data
    if not questions:
        return Found(doc)
    if isinstance(data, dict):  # settled, with something else still open: the summary says where the database is
        ctx.config = _unfinished(worktree, doc, data)
        ctx.config.data.bundle_id = facts.bundle_id
    return Found(doc, questions, _summary(ctx, survey, open_database=data is None))


def _window_question(facts: config.ProjectFacts, survey: dict) -> dict | None:
    """Which window, by the root view's name, as `window` in the config takes it. None when no name settles one."""
    roots = [s["root"] for s in survey["scenes"] if s["kind"] in WINDOWS and s["content"] and s["root"]]
    names = [r for r in dict.fromkeys(roots) if roots.count(r) == 1 and config.WINDOW_NAME.fullmatch(r)]
    if not names:
        return None
    return _question("window", f"`{facts.app_name}` has several windows ({', '.join(names)}). Which one do you want to "
                     "edit?", choices=[{"label": n, "set": {"window": n}} for n in names])


@dataclass
class Place:
    """Where one `store` of the survey is, when `live-edit.json` can name it."""
    folder: str | None
    file: str
    at: dict


def _named(part: str) -> bool:
    return bool(config.PLAIN_NAME.match(part)) and not part.startswith(".") and part.strip() == part


def _place(store: dict, facts: config.ProjectFacts) -> Place | None:
    """None: `live-edit.json` can't name it (it isn't in Application Support, or is more than one folder deep)."""
    at = _at(store)
    if store["how"] == "standard":
        return Place(None, "default.store", at)
    if store["how"] == "named":
        if store["kind"] == "coreData":
            folder = facts.product_name or facts.app_name
            return Place(folder, f"{store['name']}.sqlite", at) if _named(folder) and _named(store["name"]) else None
        name = f"{store['name']}.store"
        return Place(None, name, at) if _named(name) else None
    parts = [facts.bundle_id or "" if p == "{bundle}" else p.replace("{bundle}", facts.bundle_id or "")
             for p in store["path"]]
    if store["base"] == "home" and parts[:2] == APPLICATION_SUPPORT:
        parts = parts[2:]
    elif store["base"] != "applicationSupport":
        return None
    if not 1 <= len(parts) <= 2 or not all(_named(p) for p in parts):
        return None
    return Place(parts[0] if len(parts) == 2 else None, parts[-1], at)


def _at(use: dict) -> dict:
    return {"file": use["file"], "line": use["line"]}


UNNAMEABLE = "a file whose name `live-edit.json` can't take"


def _folder_of(store: dict) -> str:
    """For a store in the home folder that `live-edit.json` can't name: where it is, or what's wrong, in words."""
    base, path = store.get("base"), store.get("path") or []
    if base in ("documents", "caches"):
        return base.title()
    if base == "home" and path[:2] == APPLICATION_SUPPORT:
        base, path = "applicationSupport", path[2:]
    if base == "home":
        return "your home folder, outside Application Support"
    if base == "applicationSupport" and len(path) > 2:
        return "Application Support, more than one folder deep"
    return UNNAMEABLE


def _unnamed(stores: list[dict]) -> Refusal:
    wheres = [_folder_of(s) for s in stores]
    places = "; ".join(f"`{s['file']}` line {s['line']}, in {where}" for s, where in zip(stores, wheres))
    name = ", under a plain name (letters, digits, spaces, `.`, `_` or `-`)," if UNNAMEABLE in wheres else ""
    return Refusal(
        "database-unnamed",
        f"I can't make a copy of this app's database ({places}): `live-edit.json` can only name one in Application Support, "
        f"at most one folder deep. Keep the database there{name} and I can run the app.")


def _lines(places: list[dict]) -> str:
    return ", ".join(f"`{p['file']}` line {p['line']}" for p in places)


def _data_section(facts: config.ProjectFacts, folder: str | None, file: str) -> dict:
    return {"redirect": "home", **({"base": "container"} if facts.sandboxed else {}),
            **({"folder": folder} if folder else {}), "file": file}


def _database(ctx: setup.Context, survey: dict) -> tuple[dict | str | None, dict | None]:
    """The `data` the config should have, or the question that settles it: `(None, question)`. The code's own words or the
    framework's default place, never a guess. A database no config can name is a refusal; one outside the home folder is the
    scan's (`Scan.swift`)."""
    unread, unnamed, places = [], [], {}
    for store in survey["stores"]:
        at = _at(store)
        if store["how"] == "unread":
            unread.append(at)
        elif (place := _place(store, ctx.facts)) is None:
            unnamed.append(store)
        else:
            places.setdefault((place.folder, place.file), place)

    found = [p.at for p in places.values()]
    elsewhere = [_at(s) for s in unnamed]
    choices = [{"label": f"{p.folder}/{p.file}" if p.folder else p.file, **p.at,
                "set": {"data": _data_section(ctx.facts, p.folder, p.file)}} for p in places.values()]

    def ask(sentence: str, look: list, choices: list = choices) -> tuple[None, dict]:
        return None, _question("database", sentence, look=look, choices=choices)

    if unread:
        return ask(f"I couldn't work out where the app keeps its database from {_lines(unread)}. Read the code there to "
                   "find it.", unread + found + elsewhere)
    if len(places) + bool(unnamed) > 1:
        return ask(f"The code opens more than one database ({_lines(found + elsewhere)}). Which one holds the app's data?",
                   found + elsewhere)
    imports = {}
    for use in survey["imports"]:
        imports.setdefault(use["what"], use)
    kinds = {store["kind"] for store in survey["stores"]}
    # A library whose database isn't read, or one that's read and was never seen opening: what was found may not be it.
    for library, use in imports.items():
        if library in OTHER_DATABASES:
            return ask(f"`{use['file']}` imports {library}, a database I don't read. Does the app keep its data there, and "
                       "where?", [_at(use), *found])
        if library in OPENED and OPENED[library] not in kinds:
            return ask(f"`{use['file']}` imports {library}, but I couldn't find where it opens a database. Read the code to "
                       "find it.", [_at(use), *found])
    if unnamed:
        raise _unnamed(unnamed)
    if places:
        place = next(iter(places.values()))
        return _data_section(ctx.facts, place.folder, place.file), None

    # No database in the code: "none" only when nothing says there could be one. A run with "none" has no private home.
    if survey["diskUses"]:
        look = [_at(u) for u in survey["diskUses"]]
        return ask(f"I found no database, but {_lines(look[:1])} reads or writes files. Does the app keep its data in a file, "
                   "and where?", look)
    own = _own_modules(ctx)
    for library, use in imports.items():
        if library not in HARMLESS and library not in own:
            return ask(f"I found no database, but `{use['file']}` imports {library}, which I don't know. Does the app keep "
                       "its data in a file, and where?", [_at(use)])
    return "none", None


def _own_modules(ctx: setup.Context) -> set[str]:
    """The app's module and its local packages' targets: their sources are in the scope that was read."""
    own = {ctx.facts.app_module}
    for package in ctx.facts.packages:
        own.update(p.name for p in (ctx.config.root / package / "Sources").glob("*") if p.is_dir())
    return own


# MARK: The summary's facts


def _tilde(path: Path, home: Path) -> str:
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def _window(ctx: setup.Context, survey: dict) -> dict | None:
    if ctx.config.entry_points:
        files = sorted({e["file"] for e in ctx.config.entry_points if e["template"] not in config.REDIRECT_TEMPLATES})
        return {"entryPoints": files} if files else None
    index = survey.get("window")
    if index is None:
        return None
    scene = survey["scenes"][index]
    return {"root": scene["root"], "title": scene["title"], "file": survey["app"]["file"], "line": scene["line"]}


def _summary(ctx: setup.Context, survey: dict, open_database: bool = False) -> dict:
    """What the user is told beside the file. `open_database`: a question is still open, so nothing is said of the data."""
    facts, data = ctx.facts, ctx.config.data
    home = ctx.paths.app_home
    database, starts_empty = None, []
    if not open_database and not data.none:
        real = data.real_file(home)
        database = {"path": _tilde(real, home), "exists": os.path.exists(real)}
        if not database["exists"]:
            starts_empty.append(NO_FILE.format(path=database["path"]))
        if ctx.config.private_home:
            starts_empty.append(COPIED)
            if facts.sandboxed:
                starts_empty.append(SETTINGS)
    sandbox_base = "container" if facts.sandboxed else "applicationSupport"
    real_files = [{**_at(u), "what": u["what"]} for u in survey["fileRefs"]]
    summary = {
        "app": {"name": facts.app_name, "target": facts.target_name, "bundleId": facts.bundle_id,
                "sandboxed": facts.sandboxed},
        "window": _window(ctx, survey),
        "database": database,
        "icloud": (icloud := datamode.cloud_stores(ctx)),
        "icloudNote": ICLOUD if icloud else None,
        "startsEmpty": starts_empty,
        "shared": datamode.shared_stores(facts.app_name, data.base if not data.none else sandbox_base),
        "realFiles": real_files,
        "realFilesNote": REAL_FILES if real_files else None,
    }
    return {**summary, "lines": _summary_lines(summary, no_data=not open_database and data.none)}


def _summary_lines(summary: dict, no_data: bool) -> list[str]:
    """The summary in sentences, in the order the skill shows them, above the file (plan 10 step 11)."""
    lines = []
    if window := summary["window"]:
        if "entryPoints" in window:
            lines.append(WINDOW_ENTRIES.format(files=", ".join(f"`{f}`" for f in window["entryPoints"])))
        elif name := window["root"] or window["title"]:
            lines.append(WINDOW.format(name=name, file=window["file"]))
        else:
            lines.append(WINDOW_UNNAMED.format(file=window["file"]))
    if no_data:
        lines.append(NO_DATA)
    elif (database := summary["database"]) and database["exists"]:
        lines.append(COPY_OF.format(path=database["path"]))
    lines += summary["startsEmpty"]
    if summary["shared"]:
        lines.append(shared_line(summary["shared"]))
    if summary["icloudNote"]:
        lines.append(summary["icloudNote"])
    if summary["realFilesNote"]:
        places = ", ".join(f"`{u['file']}` line {u['line']} (`{u['what']}`)" for u in summary["realFiles"])
        lines.append(REAL_FILE_PLACES.format(note=summary["realFilesNote"], places=places))
    return [*lines, UNCOMMITTED]
