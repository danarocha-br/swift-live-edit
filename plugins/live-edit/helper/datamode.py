"""Copy mode and real-data mode (spec 3b.3; plan 3 steps 1, 3, 6 to 9).

Step 1: the folders for the working copies and the safety copies, each recorded in the ledger before it is made, at 0700;
files at 0600, written to a new name and renamed into place; and the sweep of `.partial-*` folders that nothing has written
for 10 minutes.

Nothing here opens the real data folder. Every path is built by `Paths`; a test passes a `Paths` with a scratch home
(plan 3 rule 18).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import time
from pathlib import Path

from .config import REDIRECT_TEMPLATES
from .reasons import Refusal
from .ledger import Ledger, ensure_state_folders
from .paths import Paths

FOLDER_MODE = 0o700
FILE_MODE = 0o600
PARTIAL_AGE = 600.0  # seconds a `.partial-*` folder must sit unwritten before the sweep removes it [mine, unmeasured, 3b.3]


def _log(paths: Paths, row: dict) -> None:
    row = {"t": round(time.time(), 3), **row}
    paths.state.mkdir(parents=True, exist_ok=True)
    with open(paths.state / "datamode.jsonl", "a") as f:
        f.write(json.dumps(row) + "\n")


def check_copies_mode(paths: Paths, ledger: Ledger | None = None) -> dict:
    """`copies/` at 0700, checked on every start; a wider mode is set back and logged (14.4 row 58)."""
    ledger = ledger or Ledger(paths)
    before = stat.S_IMODE(paths.copies.stat().st_mode) if paths.copies.exists() else None
    ensure_state_folders(paths, ledger)
    if before is not None and before != FOLDER_MODE:
        _log(paths, {"event": "copies-mode-reset", "was": oct(before)})
        return {"reset": oct(before)}
    return {}


def ensure_copy_folders(paths: Paths, app: str, ledger: Ledger | None = None) -> Path:
    """`copies/<app-id>/` at 0700, recorded first."""
    ledger = ledger or Ledger(paths)
    check_copies_mode(paths, ledger)
    return ledger.make_dir(paths.copies_app(app), FOLDER_MODE, note="working copies of one app")


def ensure_safety_folder(paths: Paths, clone: str, key: str, ledger: Ledger | None = None) -> Path:
    """`apps/<clone-id>/safety/<key>/` at 0700, every missing level recorded first."""
    ledger = ledger or Ledger(paths)
    ledger.make_dir(paths.apps_dir(clone), FOLDER_MODE, note="per-clone folder")
    ledger.make_dir(paths.safety_root(clone), FOLDER_MODE, note="safety copies")
    return ledger.make_dir(paths.safety_for(clone, key), FOLDER_MODE, note="safety copies of one source")


def make_dir(paths: Paths, folder: Path, note: str | None = None, ledger: Ledger | None = None) -> Path:
    return (ledger or Ledger(paths)).make_dir(folder, FOLDER_MODE, note=note)


def write_private(paths: Paths, target: Path, data: bytes | str, ledger: Ledger | None = None, record: bool = True) -> Path:
    """Write `target` at 0600: a new temporary name opened O_CREAT|O_EXCL, fsynced, renamed into place. The target is
    recorded in the ledger first (once)."""
    ledger = ledger or Ledger(paths)
    if isinstance(data, str):
        data = data.encode("utf-8")
    if record:
        ledger.remember("file", target)
    tmp = target.with_name(f".{target.name}.tmp-{os.getpid()}-{time.monotonic_ns()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, FILE_MODE)
    try:
        try:
            left = memoryview(data)
            while left:  # a nearly full disk writes part and says so: never rename a cut-off file into place
                left = left[os.write(fd, left):]
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(tmp, FILE_MODE)
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return target


def _last_write(folder: Path) -> float:
    """The newest mtime of the folder and anything in it (no symlink is followed)."""
    newest = os.lstat(folder).st_mtime
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        for name in dirnames + filenames:
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except FileNotFoundError:
                pass
    return newest


def _partial_folders(paths: Paths) -> list[Path]:
    """Every `.partial-*` entry a copy may leave: `copies/<app>/.partial-*` (working copies) and
    `apps/<clone>/safety/<key>/.partial-*` (safety copies). No symlink is followed at any level; the caller skips anything
    that is not a real folder."""
    found: list[Path] = []

    def real_subfolders(folder: Path) -> list[Path]:
        if not folder.is_dir() or folder.is_symlink():
            return []
        return [d for d in sorted(folder.iterdir()) if d.is_dir() and not d.is_symlink()]

    for app in real_subfolders(paths.copies):
        found += sorted(app.glob(".partial-*"))
    for clone in real_subfolders(paths.apps_root):
        for key in real_subfolders(paths.safety_root(clone.name)):
            found += sorted(key.glob(".partial-*"))
    return found


def sweep_partials(paths: Paths, now: float | None = None, age: float = PARTIAL_AGE, ledger: Ledger | None = None) -> dict:
    """Delete every `.partial-*` folder, in the copies folder and in each safety folder, that nothing has written for `age`
    seconds; leave younger ones (a copy may be running). Runs at helper start and before every copy (3b.3). A finished
    safety copy (`<stamp>.sqlite` and its `.json`) is never touched: only rotation removes those (rule 19)."""
    ledger = ledger or Ledger(paths)
    now = time.time() if now is None else now
    swept, kept = [], []
    for p in _partial_folders(paths):
        if p.is_symlink() or not p.is_dir():
            continue
        if now - _last_write(p) >= age:
            ledger.forget(p, f"partial sweep: nothing written for {age:g} s")
            shutil.rmtree(p)
            swept.append(str(p))
        else:
            kept.append(str(p))
    if swept:
        _log(paths, {"event": "partial-sweep", "swept": swept, "kept": kept})
    return {"swept": swept, "kept": kept}


# MARK: Partials and the working copy (step 2; used by steps 3 and 6)


def new_partial(paths: Paths, app: str, key: str, ledger: Ledger | None = None) -> Path:
    """A fresh `.partial-<key>-<stamp>` folder at 0700 beside the working copy (recorded as `tmp` first)."""
    ledger = ledger or Ledger(paths)
    ensure_copy_folders(paths, app, ledger)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{os.getpid()}-{time.monotonic_ns() % 1_000_000}"
    p = paths.partial_for(app, key, stamp)
    ledger.record("tmp", p, "copy being made")
    p.mkdir(mode=FOLDER_MODE)
    return p


def copy_record(dest: Path) -> dict | None:
    try:
        return json.loads((dest / "copy.json").read_text())
    except (FileNotFoundError, ValueError):
        return None


def install_first(paths: Paths, app: str, key: str, partial: Path, result: dict, ledger: Ledger | None = None) -> Path:
    """Rename a finished partial into place as the working copy when none exists, and write `copy.json` (made at, method,
    tries, size, integrity). Never replaces an existing working copy (that is `Refresh copy`, step 6)."""
    ledger = ledger or Ledger(paths)
    dest = paths.copies_for(app, key)
    if dest.exists():
        raise FileExistsError(str(dest))
    ledger.remember("dir", dest, "working copy")
    ledger.forget(partial, "renamed into place as the working copy")
    os.rename(partial, dest)
    os.chmod(dest, FOLDER_MODE)
    rec = {"madeAt": time.time(), "madeAtLocal": time.strftime("%F %T"), "method": result.get("method"),
           "tries": result.get("tries"), "size": result.get("size"), "integrity": result.get("integrity"),
           "file": result.get("file"), "ms": result.get("ms")}
    write_private(paths, dest / "copy.json", json.dumps(rec), ledger, record=False)
    return dest


# MARK: Copy mode in setup (step 3)

def shared_stores(app_name: str, base: str) -> list[str]:
    """"Shared with your real app" by rule (plan 4 step 9, §9 item 13). The build uses the installed app's bundle id. Both
    unsandboxed (`applicationSupport`): UserDefaults, the Keychain and any permission granted to the app. A sandboxed app
    (`container`) whose tagged copy runs unsandboxed: its defaults live in the container, the copy's outside it, so only the
    Keychain is shared [inferred; step 12 checks the copy's defaults file by its path]."""
    if base == "container":
        return ["Keychain"]
    return ["UserDefaults", "Keychain", "any permission you granted it"]
CONFIRM_WINDOW = 15.0  # seconds before `copy-not-confirmed` replaces "Starting on a copy…" [mine, unmeasured, 3b.3]


def key_for(data) -> str:
    from .paths import source_key  # noqa: PLC0415
    return source_key(data.base, data.folder or "", data.file)


def folder_key(data) -> str:
    """The working-copy folder's name. A private home (plan 10 step 7) has its own: the app's bundle id is in it, so two
    projects with the same name never share a home, and it differs from the redirect-entry layout's, so switching an app
    between the two keeps the other layout's copy instead of taking it for a leftover. The plan's `key` stays `key_for`."""
    if not on_home(None, data):
        return key_for(data)
    from .paths import source_key  # noqa: PLC0415
    return "home-" + source_key(f"home/{getattr(data, 'bundle_id', None) or ''}/{data.base}", data.folder or "", data.file)


def source_for(paths: Paths, data, app: str):
    """The engine's source, built by the plugin from the declared names only (3b.2 name rules)."""
    from .datacopy import Source  # noqa: PLC0415
    return Source(file=data.real_file(paths.app_home), app=app, lock=data.real_lock(paths.app_home))


def ensure_copy(paths: Paths, data, app_id: str, app_name: str, ledger: Ledger | None = None, say=None,
                confirmed_large: bool = False, own=None) -> dict:
    """Setup's copy step (after step 1's checks, before step 2). Makes a copy only when no working copy exists for this app
    and source (F7). Returns the data plan the launch uses; raises a `Refusal` when the copy fails (rule 16: no launch).

    An app on the private home folder (plan 10 step 7): the working-copy folder is the app's home, and the file goes where
    the app looks for it there (`home_layout`). `own` gives the app's models (`ownmodels.AppModels`) for the check of a store
    in the shared Application Support (`own_verdict`); a copy that fails it is thrown away and the app starts empty."""
    from . import datacopy  # noqa: PLC0415
    from .reasons import COPY_IN_PROGRESS  # noqa: PLC0415
    ledger = ledger or Ledger(paths)
    if data.none:
        return {"mode": "none"}
    key, fkey = key_for(data), folder_key(data)
    dest = home_for(paths, app_id, fkey) if on_home(None, data) else paths.copies_for(app_id, fkey)
    working = working_file(dest, data)
    rec = copy_record(dest)
    home = redirect_field(data)
    if rec is not None and working.is_file():
        real = data.real_file(paths.app_home)
        gone = {} if os.path.exists(real) else {"sourceGone": str(real)}  # asked with `stat`, never opened (rule 60)
        return {"mode": "copy", "key": key, "folder": str(working.parent), "file": data.file, "copy": rec, "made": False,
                "source": data.declared, "base": data.base, **home, **home_field(dest, data), **gone}
    sweep_partials(paths, ledger=ledger)
    src = source_for(paths, data, app_name)
    partial = new_partial(paths, app_id, fkey, ledger)
    if say:
        say(COPY_IN_PROGRESS)
    try:
        result = datacopy.make_copy(src, partial, confirmed_large=confirmed_large, ledger=ledger)
    except datacopy.Missing as m:
        folder, empty = empty_folder(paths, data, app_id, fkey, ledger, "empty data folder for a missing source")
        return {"mode": "no-file", "key": key, "folder": str(folder), "file": data.file, "missing": str(m),
                "source": data.declared, "base": data.base, **home, **home_field(empty, data)}
    if dest.exists():  # a leftover with no copy.json or no file: never used, replaced whole
        ledger.forget(dest, "leftover working copy replaced")
        shutil.rmtree(dest)
    verdict = checked(paths, data, partial, own, ledger)
    if verdict is not None and not verdict.own:
        folder, empty = empty_folder(paths, data, app_id, fkey, ledger, "empty data folder: the copy wasn't this app's data")
        return {"mode": "not-own", "key": key, "folder": str(folder), "file": data.file, "notOwn": verdict.as_json(),
                "real": str(data.real_file(paths.app_home)), "source": data.declared, "base": data.base, **home,
                **home_field(empty, data)}
    if on_home(None, data):
        home_layout(Path(result.partial), data)
    dest = install_first(paths, app_id, fkey, Path(result.partial), result.as_json(), ledger)
    out = {"mode": "copy", "key": key, "folder": str(working.parent), "file": data.file, "copy": copy_record(dest),
           "made": True, "result": result.as_json(), "source": data.declared, "base": data.base, **home,
           **home_field(dest, data)}
    if not result.lock_declared:
        out["lockNotDeclared"] = True
    return out


# MARK: The private home folder (plan 10 step 7)


def home_for(paths: Paths, app_id: str, key: str) -> Path:
    """The private home folder of an app on `"redirect": "home"`: its working-copy folder, `copies/<app>/<key>`, with its
    mode, its ledger lines, `Refresh copy` and uninstall. Refused outside the user's home folder (`inside_home`)."""
    folder = paths.copies_for(app_id, key)
    inside_home(paths, folder)
    return folder


def inside_home(paths: Paths, folder: Path) -> None:
    """InjectionNext takes the app's connection only when the app's home folder starts with its own (it sends
    `NSHomeDirectory()` as its key). A private home outside the user's home would start and never connect, so it's refused
    before anything is copied. The home folder itself isn't private, so it's refused too (the guard would stop the app)."""
    from .reasons import private_home_outside  # noqa: PLC0415
    real_home = Path(os.path.realpath(paths.home))
    real = Path(os.path.realpath(folder))
    if real == real_home or not real.is_relative_to(real_home):
        raise private_home_outside(str(folder), str(paths.home))


def working_file(dest: Path, data) -> Path:
    """Where the working copy's file is: in the working-copy folder, or, for an app on the private home folder, where the
    app looks for it inside that home (`DataSection.private_file`): `<home>/Library/Application Support/<folder>/<file>`."""
    return data.private_file(dest) if on_home(None, data) else dest / data.file


def home_field(dest: Path, data) -> dict:
    """The plan's `home`: the folder the launch gives the app as its home (`CFFIXED_USER_HOME`, `HOME`, `LIVE_EDIT_HOME`)."""
    return {"home": str(dest)} if on_home(None, data) else {}


def home_layout(partial: Path, data) -> None:
    """A finished partial (one checked file at its top) laid out as a home before it's renamed into place: the file moves to
    `working_file`, each folder on the way made at 0700. Nothing else is in a home: the app makes the rest itself."""
    target = working_file(partial, data)
    folder = partial
    for part in target.parent.relative_to(partial).parts:
        folder = folder / part
        folder.mkdir(mode=FOLDER_MODE, exist_ok=True)
        os.chmod(folder, FOLDER_MODE)
    os.replace(partial / data.file, target)


def empty_folder(paths: Paths, data, app_id: str, key: str, ledger: Ledger, note: str) -> tuple[Path, Path]:
    """The empty folder a run with no copy launches on (14.4 rows 55, 75), and the folder made for it. For an app on the
    private home folder it's an empty home, with the folder the app's file would be in made already."""
    made = paths.none_for(app_id, key)
    if not on_home(None, data):
        return ledger.make_dir(made, FOLDER_MODE, note=note), made
    inside_home(paths, made)
    ledger.make_dir(made, FOLDER_MODE, note=note)
    return ledger.make_dir(working_file(made, data).parent, FOLDER_MODE), made


def checked(paths: Paths, data, partial: Path, own, ledger: Ledger):
    """The store check on a copy just made (`own_verdict`). A copy that isn't the app's, or that can't be checked (the
    app's models unreadable), is forgotten and removed here; the caller says why."""
    try:
        verdict = own_verdict(paths, data, Path(partial) / data.file, own)
    except Refusal:
        drop_partial(partial, ledger, "not checked: the app's models couldn't be read")
        raise
    if verdict is not None and not verdict.own:
        drop_partial(partial, ledger, "not this app's data: thrown away")
    return verdict


def drop_partial(partial: Path, ledger: Ledger, note: str) -> None:
    ledger.forget(partial, note)
    shutil.rmtree(partial, ignore_errors=True)


def own_verdict(paths: Paths, data, copy_db: Path, own):
    """Plan 10 step 7, someone else's `default.store`: only for an app on the private home folder whose data is in the shared
    Application Support (a container is the app's own). None when nothing is checked: no `own`, another kind of app, or an
    app with no SwiftData or Core Data model (a GRDB or plain SQLite app would otherwise start empty every time)."""
    from . import ownmodels  # noqa: PLC0415
    if own is None or not on_home(None, data) or data.base != "applicationSupport":
        return None
    app = own()
    if not app.columns:
        return None
    return ownmodels.check(copy_db, paths.copies, app)


def redirect_field(data) -> dict:
    """The config's `redirect`, carried in a copy plan (plan 10 step 7), so the data line and the gate know the app runs on
    the private home folder without the config at hand."""
    return {"redirect": data.redirect} if getattr(data, "redirect", None) else {}


def on_home(plan: dict | None, data=None) -> bool:
    """The app runs on the private home folder (`"redirect": "home"`), from its plan or, after a restart, its config."""
    return (plan or {}).get("redirect") == "home" or getattr(data, "redirect", None) == "home"


def real_button(plan: dict, blocked: str | None, app_name: str = "the app") -> dict:
    """`Use real data…` (step 8): copy mode only; disabled with `data-code-unknown` when no data code is known, and with
    `real-data-home` for an app on the private home folder (plan 10 step 7; `data_line` leaves it out there)."""
    from .reasons import DATA_CODE_UNKNOWN, real_data_home  # noqa: PLC0415
    label = "Use real data again…" if plan.get("steppedBack") or plan.get("again") else "Use real data…"
    if on_home(plan):
        return {"label": label, "enabled": False, "title": real_data_home(app_name), "note": real_data_home(app_name)}
    if not plan.get("dataCode"):
        return {"label": label, "enabled": False, "title": DATA_CODE_UNKNOWN, "note": DATA_CODE_UNKNOWN}
    return {"label": label, "enabled": not blocked, "confirm": "/api/real-data-confirm", **({"title": blocked} if blocked else {})}


def data_line(plan: dict | None, watch, app_name: str, now: float | None = None, blocked: str | None = None) -> dict:
    """One line at a time (14.4 row 56): "Starting on a copy…" → after 15 s `copy-not-confirmed` → the copy line once the
    check after launch has seen the private file open. A missing source shows only `no-data-file`."""
    from .reasons import (LOCK_NOT_DECLARED, NONE_DECLARED, STARTING_ON_COPY, copy_mode_line,  # noqa: PLC0415
                          copy_not_confirmed, no_data_file, shared_line)
    if not plan:
        return {}
    mode = plan.get("mode")
    if mode == "none":
        return {"id": "none-declared", "kind": "Information", "text": NONE_DECLARED}
    if mode == "real":
        from .reasons import real_data_banner  # noqa: PLC0415
        return {"id": "real-data-banner", "kind": "Information", "colour": "real",
                "text": real_data_banner(app_name, made_hm(plan.get("safety"))),
                "buttons": [{"label": "Back to copy", "enabled": not blocked, "route": "/api/back-to-copy",
                             **({"title": blocked} if blocked else {})}]}
    if mode == "not-own":
        # Plan 10 step 7: the copy held data that isn't this app's (`ownmodels.check`); it was thrown away, the app runs
        # with no data. `notOwn` is the verdict, `real` the real file's path as the user knows it.
        from .reasons import not_own_detail, not_own_store  # noqa: PLC0415
        verdict = plan.get("notOwn") or {}
        detail = not_own_detail(app_name, verdict)  # for Claude: the sentence leaves the store's names out (S10-31)
        return {"id": "copy-not-own", "kind": "Information",
                "text": not_own_store(app_name, plan.get("real") or plan.get("source", ""), verdict),
                **({"detail": detail} if detail else {})}
    if mode == "no-file":
        out = {"id": "no-data-file", "kind": "Information", "text": no_data_file(plan.get("missing", ""))}
        if plan.get("base") == "container":  # H2: the unsandboxed copy reads the plain preferences, file or not
            from .reasons import default_settings  # noqa: PLC0415
            out["text"] += " " + default_settings(app_name)
        return out
    now = time.time() if now is None else now
    if watch is not None and watch.confirmed_at is not None:
        made = time.localtime((plan.get("copy") or {}).get("madeAt", now))
        out = {"id": "copy-mode", "kind": "Information", "text": copy_mode_line(f"{made.tm_hour}:{made.tm_min:02d}"),
               "buttons": [{"label": "Refresh copy", "enabled": not blocked, "route": "/api/refresh",
                            **({"title": blocked} if blocked else {})},
                           real_button(plan, blocked, app_name)]}
        if plan.get("base") == "container":
            # H2 (plan 5 step 9): the unsandboxed copy of a sandboxed app reads the plain preferences, not the container's,
            # so it runs with default settings; real data is not offered on such an app.
            from .reasons import default_settings, real_data_container  # noqa: PLC0415
            out["buttons"] = out["buttons"][:1]
            out["text"] += " " + default_settings(app_name)
            out["realNote"] = real_data_container(app_name)
        if on_home(plan):
            # Plan 10 step 7 (§8 row 3): an app on the private home folder isn't offered real data; its own reason wins.
            from .reasons import real_data_home  # noqa: PLC0415
            out["buttons"] = out["buttons"][:1]
            out["realNote"] = real_data_home(app_name)
        if blocked:
            out["blocked"] = blocked
        shared = shared_stores(app_name, plan.get("base", "applicationSupport"))
        if shared:
            out["shared"] = shared_line(shared)
        if plan.get("lockNotDeclared"):
            out["note"] = LOCK_NOT_DECLARED
        if not plan.get("dataCode") and len(out["buttons"]) > 1:  # only while `Use real data…` is offered
            out["codeNote"] = out["buttons"][1]["note"]
        return out
    started = watch.started if watch is not None else now
    if now - started >= CONFIRM_WINDOW:
        return {"id": "copy-not-confirmed", "kind": "Information", "text": copy_not_confirmed(app_name)}
    return {"id": "starting-on-copy", "kind": "Information", "text": STARTING_ON_COPY}


# MARK: Refresh copy (step 6)


def made_hm(rec: dict | None) -> str:
    t = time.localtime((rec or {}).get("madeAt", time.time()))
    return f"{t.tm_hour}:{t.tm_min:02d}"


def refresh_copy(paths: Paths, data, app_id: str, app_name: str, ledger: Ledger | None = None, say=None,
                 confirmed_large: bool = False, own=None) -> dict:
    """`Refresh copy` (3b.3): always a new copy, made into a partial while the old app keeps running. A failure removes the
    partial, keeps the old copy and raises `copy-kept-old`. Success returns the plan with `pending` (the partial), swapped
    in by `swap_in` only after the app has stopped (setup step 2). With no working copy yet it is a plain first copy. A new
    copy that isn't the app's data (`own_verdict`) is a failure too: the old copy, which passed, stays."""
    from . import datacopy  # noqa: PLC0415
    from .reasons import (COPY_IN_PROGRESS, copy_kept_old, models_unreadable, no_data_file, not_own_detail,  # noqa: PLC0415
                          not_own_store)
    ledger = ledger or Ledger(paths)
    if data.none:
        return {"mode": "none"}
    key, fkey = key_for(data), folder_key(data)
    dest = home_for(paths, app_id, fkey) if on_home(None, data) else paths.copies_for(app_id, fkey)
    working = working_file(dest, data)
    old = copy_record(dest)
    if old is None or not working.is_file():
        return ensure_copy(paths, data, app_id, app_name, ledger, say=say, confirmed_large=confirmed_large, own=own)
    sweep_partials(paths, ledger=ledger)
    partial = new_partial(paths, app_id, fkey, ledger)
    if say:
        say(COPY_IN_PROGRESS)
    try:
        result = datacopy.make_copy(source_for(paths, data, app_name), partial, confirmed_large=confirmed_large,
                                    ledger=ledger)
    except datacopy.Missing as m:
        raise copy_kept_old(no_data_file(str(m)), made_hm(old), "no-data-file")
    except Refusal as r:
        if r.id == "copy-large":
            raise
        raise copy_kept_old(r.sentence, made_hm(old), r.id)
    real = str(data.real_file(paths.app_home))
    try:
        verdict = checked(paths, data, partial, own, ledger)
    except Refusal as r:  # models-unreadable: the app keeps its old copy
        raise copy_kept_old(models_unreadable(app_name, real, r.extra.get("what", ""), refresh=True).sentence,
                            made_hm(old), r.id)
    if verdict is not None and not verdict.own:
        raise copy_kept_old(not_own_store(app_name, real, verdict.as_json(), refresh=True), made_hm(old), "copy-not-own",
                            not_own_detail(app_name, verdict.as_json()))
    return {"mode": "copy", "key": key, "folder": str(working.parent), "file": data.file, "copy": old, "made": False,
            "source": data.declared, "base": data.base, "pending": result.partial, "result": result.as_json(),
            **({} if result.lock_declared else {"lockNotDeclared": True}),
            **redirect_field(data), **home_field(dest, data)}


def swap_in(paths: Paths, plan: dict, ledger: Ledger | None = None) -> dict:
    """After the app stopped: the new database replaces the working copy's, the old `-wal`, `-shm` and `-journal` go, the
    copy's own `Backups/` and lock file stay, `copy.json` is rewritten. Nothing outside the copies folder is touched."""
    ledger = ledger or Ledger(paths)
    pending = Path(plan.pop("pending"))
    dest = Path(plan["folder"])
    name = plan["file"]
    if not str(pending).startswith(str(paths.copies)) or not str(dest).startswith(str(paths.copies)):
        raise RuntimeError("refresh paths outside the copies folder")
    for suffix in ("-wal", "-shm", "-journal"):
        Path(str(dest / name) + suffix).unlink(missing_ok=True)
    os.replace(pending / name, dest / name)
    os.chmod(dest / name, FILE_MODE)
    ledger.forget(pending, "refreshed copy swapped in")
    shutil.rmtree(pending)
    r = plan.get("result") or {}
    rec = {"madeAt": time.time(), "madeAtLocal": time.strftime("%F %T"), "method": r.get("method"), "tries": r.get("tries"),
           "size": r.get("size"), "integrity": r.get("integrity"), "file": name, "ms": r.get("ms"), "refreshed": True}
    # `copy.json` is at the top of the working-copy folder: the private home itself for an app on the private home folder.
    write_private(paths, Path(plan.get("home") or dest) / "copy.json", json.dumps(rec), ledger, record=False)
    plan["copy"], plan["made"] = rec, True
    return {"swapped": True, "removedSides": True}


# MARK: Real-data mode (step 8)

MARKER = "live-edit:real-data"  # the generator's `realDataMarker` (EntryPoints.swift): the redirect line steps aside
REAL_FOLDER_VARIABLE = "LIVE_EDIT_REAL_FOLDER"  # the generator's `realFolderVariable`: `dataRedirectInit` reads it with the marker
SAFETY_KEEP = 3  # the last 3 safety copies per source (rule 19)
# iCloud in the code (spec 3b.2's list). `cloudKitDatabase:` is SwiftData's `ModelConfiguration` argument (slice 10 step 7):
# any value but `.none` syncs. `.none` may be spelled out (`SwiftData.ModelConfiguration.CloudKitDatabase.none`) and have
# comments before it. `CKContainer` is CloudKit used directly; `forUbiquityContainerIdentifier` is iCloud Drive.
_GAP = r"(?:\s|/\*(?:[^*]|\*(?!/))*\*/|//[^\n]*(?:\n|$))*"  # spaces, line breaks and comments
_NO_SYNC = (rf"{_GAP}(?:(?:SwiftData{_GAP}\.{_GAP})?ModelConfiguration{_GAP}\.{_GAP})?(?:CloudKitDatabase{_GAP})?"
            rf"\.{_GAP}none\b")
CLOUD_PATTERN = (r"^\s*import\s+CloudKit\b|NSUbiquitousKeyValueStore|\.cloudKitDatabase\b|NSPersistentCloudKitContainer"
                 rf"|\bcloudKitDatabase\s*:(?!{_NO_SYNC})"
                 r"|\bCKContainer\b|\bforUbiquityContainerIdentifier\b")
# The iCloud entitlements (spec 3b.2): any of these with a value that isn't empty. SwiftData syncs by itself
# (`cloudKitDatabase` defaults to `.automatic`) once the app has an iCloud container, so the entitlement alone is a sync.
CLOUD_ENTITLEMENTS = ("com.apple.developer.icloud-services", "com.apple.developer.icloud-container-identifiers",
                      "com.apple.developer.ubiquity-container-identifiers", "com.apple.developer.ubiquity-kvstore-identifier")


def scope_files(ctx) -> list[str]:
    """In-clone paths of the Swift files in the scan's scope (the app target's folders and the local packages' `Sources`, or
    the package targets the app links: `config.scan_scope`), tests left out, as the generator scans them."""
    from . import config  # noqa: PLC0415
    root = ctx.config.root
    out = []
    # An app with no folder-synced target and no local package (the stand-in's hand-written project) has an empty default
    # scope: then every Swift file in the clone counts. More detection means more step-backs, or a refused `none`: the safe
    # side.
    patterns = config.scan_scope(ctx.facts) or ["**"]
    skip = {".build", "DerivedData", "build", "Pods", "Carthage"}
    for pattern in patterns:
        base = root / pattern.removesuffix("**").removesuffix("/")
        for p in base.rglob("*.swift") if base.is_dir() else []:
            if any(part.startswith(".") or part in skip for part in p.relative_to(root).parts[:-1]):
                continue
            rel = str(p.relative_to(root))
            if "/Tests/" in f"/{rel}" or rel.lower().split("/")[-2:-1] == ["tests"]:
                continue
            out.append(rel)
    return sorted(set(out))


def data_code_set(ctx) -> list[str]:
    """`data.code` plus detection (3b.2): a file importing one of the five data frameworks, a file naming the declared data
    file as a string, and the `dataRedirect` entries' anchor files."""
    import re  # noqa: PLC0415
    from .config import data_import  # noqa: PLC0415
    data = ctx.config.data
    if data.none:
        return []
    found = set(data.code)
    found.update(e["file"] for e in ctx.config.entry_points if e.get("template") in REDIRECT_TEMPLATES)
    name = f'"{data.file}"'
    for rel in scope_files(ctx):
        try:
            src = (ctx.config.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if data_import(src) or name in src or data.file in re.findall(r'"([^"\n]*)"', src):
            found.add(rel)
    return sorted(found)


def cloud_entitlement(ctx) -> str | None:
    """The in-clone path of the app's entitlements file when it names iCloud, else None. The file comes from step 3's
    facts (`CODE_SIGN_ENTITLEMENTS`, relative to the project's folder). A file that is missing, outside the clone or
    unreadable says nothing, as for the sandbox (`config._entitlements_sandboxed`)."""
    import plistlib  # noqa: PLC0415
    facts = getattr(ctx, "facts", None)
    name = getattr(facts, "entitlements", None)
    if not name:
        return None
    root = ctx.config.root.resolve()
    ent = ((root / facts.project).parent / name).resolve()
    if not (ent.is_file() and ent.is_relative_to(root)):
        return None
    try:
        values = plistlib.loads(ent.read_bytes())
    except Exception:  # noqa: BLE001 - an unreadable file names nothing
        return None
    if not isinstance(values, dict) or not any(values.get(key) for key in CLOUD_ENTITLEMENTS):
        return None
    return str(ent.relative_to(root))


def cloud_stores(ctx) -> list[str]:
    """Declared `data.cloud` values, and a detected iCloud use named by its file (code or entitlements), so a newly
    detected one asks again. Detection runs also for `"data": "none"` (Q15: the hold stays)."""
    import re  # noqa: PLC0415
    stores = set(ctx.config.data.cloud) if not ctx.config.data.none else set()
    ent = cloud_entitlement(ctx)
    if ent:
        stores.add(f"icloud ({ent})")
    pat = re.compile(CLOUD_PATTERN, re.M)
    for rel in scope_files(ctx):
        try:
            if pat.search((ctx.config.root / rel).read_text(encoding="utf-8", errors="replace")):
                stores.add(f"icloud ({rel})")
        except OSError:
            continue
    return sorted(stores)


def check_cloud(paths: Paths, ctx, clone: str) -> None:
    """The cloud hold (3b.3): any store not yet answered `Start anyway` for this app holds the start."""
    from .reasons import cloud_store  # noqa: PLC0415
    stores = cloud_stores(ctx)
    if not stores:
        return
    try:
        answered = set(json.loads(paths.cloud_record(clone).read_text()).get("stores", []))
    except (FileNotFoundError, ValueError):
        answered = set()
    new = [s for s in stores if s not in answered]
    if new:
        raise cloud_store(ctx.facts.app_name, new)


def answer_cloud(paths: Paths, ctx, clone: str, ledger: Ledger | None = None) -> dict:
    ledger = ledger or Ledger(paths)
    make_dir(paths, paths.apps_dir(clone), "per-clone folder", ledger)
    try:
        answered = set(json.loads(paths.cloud_record(clone).read_text()).get("stores", []))
    except (FileNotFoundError, ValueError):
        answered = set()
    stores = sorted(answered | set(cloud_stores(ctx)))
    write_private(paths, paths.cloud_record(clone), json.dumps({"app": ctx.facts.app_name, "stores": stores,
                                                                "at": time.strftime("%F %T")}), ledger)
    return {"stores": stores}


def _sha(path: Path) -> str | None:
    import hashlib  # noqa: PLC0415
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def fingerprint(ctx, codes: list[str]) -> dict:
    """The data-code files' sha256 and the `data` section's, as the real-data run started on them (step 9 compares)."""
    import dataclasses  # noqa: PLC0415
    import hashlib  # noqa: PLC0415
    section = json.dumps(dataclasses.asdict(ctx.config.data), sort_keys=True, default=str)
    return {"files": {rel: _sha(ctx.config.root / rel) for rel in codes},
            "data": hashlib.sha256(section.encode()).hexdigest()}


def real_file(paths: Paths, data) -> tuple[Path, str]:
    """The declared path the plugin builds, and where it resolves (a symlinked source shows its target, C9)."""
    p = data.real_file(paths.app_home)
    return p, os.path.realpath(p)


def safety_list(paths: Paths, clone: str, key: str) -> list[Path]:
    folder = paths.safety_for(clone, key)
    return sorted(folder.glob("*.sqlite")) if folder.is_dir() else []


def _stamp_date(p: Path) -> str:
    try:
        return time.strftime("%-d %b %Y, %H:%M", time.strptime(p.stem, "%Y%m%d-%H%M%S"))
    except ValueError:
        return p.stem


def confirm(paths: Paths, ctx, clone: str) -> dict:
    """The real-data confirm (8.5), with the resolved real path and the rotation sentence when 3 exist."""
    app, data = ctx.facts.app_name, ctx.config.data
    declared, resolved = real_file(paths, data)
    text = (f"Run {app} on your real data? Changes you try can be saved to `{data.file}` (`{resolved}`). A safety copy is "
            f"made and checked first. Quit the installed {app} before you continue. Safety copies are kept until you run "
            "`/swift-live-edit:uninstall`.")
    have = safety_list(paths, clone, key_for(data))
    replaces = None
    if len(have) >= SAFETY_KEEP:
        replaces = _stamp_date(have[0])
        text += f" This replaces the safety copy from {replaces}."
    return {"text": text, "buttons": ["Cancel", "Run on real data"], "declared": str(declared), "resolved": resolved,
            "symlinked": str(declared) != resolved, "replaces": replaces, "draft": True}


def holders(paths: Paths, data, app_name: str) -> dict:
    """Before the safety copy (3b.3): the lock test when a lock is declared (shared, non-blocking, released at once), and
    always the OS's list of who has the file, its `-wal` or its `-shm` open (`lsof -- <files>`, which opens and locks
    nothing). Returns {"refusal": Refusal | None, "lock": ..., "holders": [{pid, command}]}."""
    import subprocess  # noqa: PLC0415
    from . import datacopy  # noqa: PLC0415
    from .reasons import data_held_by_other, installed_app_open  # noqa: PLC0415
    declared, resolved = real_file(paths, data)
    lock_state = "undeclared"
    if data.lock:
        lock_state, fd = datacopy.probe_lock(data.real_lock(paths.app_home))
        datacopy.release(fd)
    files = [f for f in (resolved, resolved + "-wal", resolved + "-shm") if os.path.lexists(f)]
    found: list[dict] = []
    if files:
        r = subprocess.run(["/usr/sbin/lsof", "-nP", "-Fpc", "--", *files], capture_output=True, text=True)
        pid = None
        for line in r.stdout.splitlines():
            if line.startswith("p"):
                pid = int(line[1:])
            elif line.startswith("c") and pid is not None:
                if not any(h["pid"] == pid for h in found):
                    found.append({"pid": pid, "command": line[1:]})
    refusal = None
    others = [h for h in found if not h["command"].lower().startswith(app_name.lower()[:9])]
    if others:
        refusal = data_held_by_other(others[0]["command"], data.file)
    elif found or lock_state == "open":
        refusal = installed_app_open(app_name)
    return {"refusal": refusal, "lock": lock_state, "holders": found, "files": len(files)}


def make_safety_copy(paths: Paths, ctx, clone: str, ledger: Ledger | None = None, hooks: dict | None = None) -> dict:
    """The safety copy (3b.3): same engine, normally the closed path, folded into one standalone `.sqlite`, checked; then
    the rotation keeps the last 3 per source. A failed copy is deleted, does not count, and raises (the run stops)."""
    from . import datacopy  # noqa: PLC0415
    from .reasons import Refusal, safety_copy_failed  # noqa: PLC0415
    ledger = ledger or Ledger(paths)
    data = ctx.config.data
    key = key_for(data)
    sweep_partials(paths, ledger=ledger)
    folder = ensure_safety_folder(paths, clone, key, ledger)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    partial = folder / f".partial-{stamp}-{os.getpid()}"
    ledger.record("tmp", partial, "safety copy being made")
    partial.mkdir(mode=FOLDER_MODE)
    try:
        result = datacopy.make_copy(source_for(paths, data, ctx.facts.app_name), partial, standalone=True, hooks=hooks,
                                    ledger=ledger)
    except datacopy.Missing as m:
        raise safety_copy_failed(f"no file at {m}")
    except Refusal as r:
        if r.id in ("copy-check-failed", "copy-busy", "copy-too-slow"):
            raise safety_copy_failed(r.extra.get("detail") or r.id)
        raise
    target = folder / f"{stamp}.sqlite"
    n = 1
    while target.exists():
        target = folder / f"{stamp}-{n}.sqlite"
        n += 1
    ledger.record("file", target, "safety copy")
    os.replace(partial / result.file, target)
    os.chmod(target, FILE_MODE)
    ledger.forget(partial, "safety copy moved out")
    shutil.rmtree(partial)
    meta = {"madeAt": time.time(), "madeAtLocal": time.strftime("%F %T"), "size": target.stat().st_size,
            "integrity": result.integrity, "method": result.method, "source": f"{data.base}/{data.declared}"}
    write_private(paths, target.with_suffix(".json"), json.dumps(meta), ledger)
    removed = rotate(paths, clone, key, ledger)
    return {"file": str(target), "removed": removed, **meta}


def rotate(paths: Paths, clone: str, key: str, ledger: Ledger | None = None) -> list[str]:
    """Rule 19: the only automatic deletion of a safety copy. Oldest first, down to the last 3; a ledger line first."""
    ledger = ledger or Ledger(paths)
    have = safety_list(paths, clone, key)
    removed = []
    for old in have[:max(0, len(have) - SAFETY_KEEP)]:
        ledger.record("removed", old, "safety copy rotation (last 3 kept)")
        old.unlink()
        old.with_suffix(".json").unlink(missing_ok=True)
        removed.append(old.name)
    return removed


def names_app(rec: dict | None, running: dict) -> bool:
    """Whether the real-data record names this running app: by its pid, or, for a record written just before a launch that
    never got the pid (a full disk, a helper that died), as the only app that can have come from that launch: setup stops
    the old one first."""
    if not rec:
        return False
    return rec.get("pid") == running["pid"] or (rec.get("pid") is None and bool(rec.get("launching")))


def not_applied(app_rec: dict | None) -> str | None:
    """Why nothing is applied to this app, or None: its real-data run is over and it is still to close."""
    if not (app_rec or {}).get("ending"):
        return None
    from .reasons import real_data_not_applied  # noqa: PLC0415
    return real_data_not_applied(app_rec.get("appName") or "The app")


def on_real_data(paths: Paths, worktree: Path, app_rec: dict | None = None) -> bool:
    """Whether the app that is up runs on real data, so its run has not ended (F9): the helper's own record of the app says
    so, or the real-data record names it (a launch may have failed to write its pid there)."""
    from . import appctl  # noqa: PLC0415
    from .paths import clone_id  # noqa: PLC0415
    running = appctl.running(paths)
    if not running:
        return False
    if app_rec and app_rec.get("pid") == running["pid"] and (app_rec.get("data") or {}).get("mode") == "real":
        return True
    try:
        real = read_record(paths, clone_id(worktree))
    except ValueError:  # not a git clone, so no run was ever recorded for it
        return False
    return names_app(real, running)


def read_record(paths: Paths, clone: str) -> dict | None:
    try:
        return json.loads(paths.real_data_record(clone).read_text())
    except (FileNotFoundError, ValueError):
        return None


def write_record(paths: Paths, clone: str, rec: dict, ledger: Ledger | None = None) -> None:
    ledger = ledger or Ledger(paths)
    make_dir(paths, paths.apps_dir(clone), "per-clone folder", ledger)
    write_private(paths, paths.real_data_record(clone), json.dumps(rec), ledger)


def save_record(paths: Paths, clone: str, rec: dict, app_name: str) -> None:
    """`write_record`, or the refusal: no start on real data that the record doesn't hold, since a restarted helper knows
    the app by the record alone."""
    try:
        write_record(paths, clone, rec)
    except OSError as e:
        from .reasons import real_data_not_recorded  # noqa: PLC0415
        raise real_data_not_recorded(app_name, str(e)) from e


def keep_record(paths: Paths, clone: str, app_name: str) -> None:
    """A Rebuild that stays on real data writes the record again before the old app is stopped, so a record that can't be
    written leaves that app as it is. With no record there is nothing to keep (`real_plan` refuses)."""
    rec = read_record(paths, clone)
    if rec:
        save_record(paths, clone, rec, app_name)


def mark_launch(paths: Paths, worktree: Path, app_name: str) -> None:
    """Right before an app is launched on real data, the old one stopped: the record says a launch is coming, or nothing is
    launched. `record_pid` adds the pid; until then `names_app` knows the app by this mark."""
    from .paths import clone_id  # noqa: PLC0415
    clone = clone_id(worktree)
    rec = read_record(paths, clone)
    if not rec:
        raise RuntimeError("no confirmed real-data run")
    save_record(paths, clone, {**rec, "pid": None, "launching": time.time()}, app_name)


def record_pid(paths: Paths, worktree: Path, pid: int) -> None:
    """The app the real-data run launched: what `on_real_data` and a helper restart know it by."""
    from .paths import clone_id  # noqa: PLC0415
    clone = clone_id(worktree)
    write_record(paths, clone, {**(read_record(paths, clone) or {}), "pid": pid, "launchedAt": time.time()})


def clear_record(paths: Paths, clone: str, why: str) -> bool:
    p = paths.real_data_record(clone)
    if p.exists():
        Ledger(paths).forget(p, f"real-data run ended: {why}")
        p.unlink(missing_ok=True)
        _log(paths, {"event": "real-data-ended", "why": why})
        return True
    return False


def is_data_code(ctx, rel: str, text: str | None, codes: list[str]) -> bool:
    """In the set the run started with, or detected now in the new text (a detected file a declared list omits counts)."""
    from .config import data_import  # noqa: PLC0415
    if rel in codes or rel in ctx.config.data.code:
        return True
    if not text:
        return False
    if data_import(text):
        return True
    return f'"{ctx.config.data.file}"' in text


def fingerprint_changes(ctx, rec: dict) -> list[str]:
    """What changed since the real-data run started: data-code files (changed, new or gone) and the `data` section."""
    before = rec.get("fingerprint") or {}
    codes = sorted(set(rec.get("dataCode") or []) | set(data_code_set(ctx)))
    now = fingerprint(ctx, codes)
    changed = [f for f in codes if now["files"].get(f) != (before.get("files") or {}).get(f)]
    if now["data"] != before.get("data"):
        changed.insert(0, "live-edit.json")
    return changed


def real_plan(paths: Paths, ctx, clone: str) -> dict:
    """A real-data launch plan: only when the record (written after the confirm and a good safety copy) exists."""
    rec = read_record(paths, clone)
    if not rec or rec.get("mode") != "real":
        raise RuntimeError("no confirmed real-data run")
    declared, resolved = real_file(paths, ctx.config.data)
    # `realFolder`: the plugin-built folder the app gets as LIVE_EDIT_REAL_FOLDER with the marker. A container app's copy
    # runs unsandboxed (G3), so its own default path would be the plain folder, not the container (plan 4 step 12).
    return {"mode": "real", "file": ctx.config.data.file, "resolved": resolved, "safety": rec.get("safety"),
            "realFolder": str(declared.parent),
            "source": ctx.config.data.declared, "key": key_for(ctx.config.data)}


# MARK: The helper's routes for real-data mode (step 8)


class RealData:
    def __init__(self, helper):
        self.h = helper
        self.stepped_back: dict | None = None  # the last step-back, for "Use real data again…"
        self.pending = False  # a step-back inside a turn: the Rebuild on the copy waits for the turn to close
        self.quitting = False  # a data-code change is waiting for the app's quit: the run's end is that call's to do

    def _turn_busy(self) -> bool:
        r = self._routes()
        return bool(r is not None and r.turn_busy())

    def on_tree_changes(self, ctx, batch: list[dict]) -> bool:
        """Step 9 (3b.3): in a real-data run, the first change the watcher sees to a data-code file, held in a turn or not,
        from Claude, a hand edit or Xcode, ends the run before anything of it applies: the quit event at once, the record
        cleared, the notice that it waits. Outside a turn the Rebuild on the copy runs at once and takes the change; inside one the app
        stays closed until the turn closes. An app that doesn't close keeps its record and takes no change until it has
        closed. Returns True when the batch is taken (nothing goes to the apply queue)."""
        from .paths import clone_id  # noqa: PLC0415
        if self.pending:
            return True  # the app is closed; the Rebuild after the turn takes these files too
        app = self.h.app_rec or {}
        plan = app.get("data") or {}
        if plan.get("mode") != "real":
            return False
        if app.get("ending"):
            return True  # its run is over and it is still to close: nothing more goes into it
        clone = clone_id(self.h.worktree)
        rec = read_record(self.h.paths, clone) or {}
        hits = [b["rel"] for b in batch if is_data_code(ctx, b["rel"], b.get("new"), rec.get("dataCode") or [])]
        if not hits:
            return False
        t = time.time()
        # Before the quit is waited for: from here on nothing is applied to the app (`not_applied`).
        self.quitting = True
        self.h.app_rec = {**app, "ending": {"files": hits}}
        try:
            stop = self._quit()
        finally:
            self.quitting = False
        if stop.get("open"):
            from .reasons import data_code_not_closed  # noqa: PLC0415
            self.say_stuck(data_code_not_closed(Path(hits[0]).name, app.get("appName") or "The app"))
            self.h.log("real_data_step_back_stuck", files=hits, **stop)
            return True
        busy = self._step_back(clone, plan, hits)
        self.h.log("real_data_step_back", files=hits, inTurn=busy, stopS=round(time.time() - t, 2), **stop)
        return True

    def _step_back(self, clone: str, plan: dict, hits: list[str]) -> bool:
        """The app has closed: the run ends for a data-code change, and the Rebuild on the copy runs now or, inside a turn,
        once it closes. Returns whether a turn held it."""
        from .reasons import data_code_step_back  # noqa: PLC0415
        self._run_ended(clone, plan, f"data code changed: {hits[0]}")
        name = Path(hits[0]).name
        self.stepped_back = {"kind": "edit", "file": name, "files": hits, "at": time.time()}
        r = self._routes()
        if r is not None:
            self.unsay_stuck()
            r.notices.replace("step-back", data_code_step_back(name), realAgain=True)
        busy = self._turn_busy()
        if busy:
            self.pending = True
        elif r is not None:
            r.rebuild(real=False)
        return busy

    def say_stuck(self, text: str) -> None:
        """The line for a real-data app that didn't close; dropped once it has, or a new build is up."""
        r = self._routes()
        if r is not None:
            r.notices.replace("real-data-stuck", text)

    def unsay_stuck(self) -> None:
        r = self._routes()
        if r is not None:
            r.notices.drop("real-data-stuck")

    def _quit(self) -> dict:
        """The quit event, TERM after its wait. `open`: the app is still running."""
        from . import appctl  # noqa: PLC0415
        try:
            return appctl.stop(self.h.paths, quit_event=self.h.quit_app if self.h.app["conn"] else None)
        except (RuntimeError, OSError) as e:  # OSError: it may have gone between the look and the signal
            return {"error": str(e), **({"open": True} if appctl.running(self.h.paths) else {})}

    def _run_ended(self, clone: str, plan: dict, why: str) -> None:
        clear_record(self.h.paths, clone, why)
        app = {k: v for k, v in (self.h.app_rec or {}).items() if k != "ending"}
        self.h.app_rec = {**app, "data": {**plan, "mode": "stepped-back"}, "watch": None}

    def _ending_tick(self, clone: str, ending: dict) -> str | None:
        """An app that didn't close: the helper sends it nothing more and ends the run once it has closed, unless a setup
        is running (its step 2 closes the app and clears the record itself)."""
        from . import appctl  # noqa: PLC0415
        r = self._routes()
        if self.quitting or self.h.stopping or self.h.setup["running"] or (r is not None and r.rebuilding) \
                or appctl.running(self.h.paths):
            return None
        self.h.log("real_data_app_closed", files=ending["files"])
        if ending["files"]:
            self._step_back(clone, self.h.app_rec["data"], ending["files"])
            return "back"
        # After a helper restart: nothing to rebuild, the next run is on the copy.
        clear_record(self.h.paths, clone, "helper restart: the app has closed")
        self.h.app_rec = None
        self.unsay_stuck()
        return "closed"

    def after_rebuild(self) -> None:
        """After a Rebuild that left the app running as asked (a good one, or a failed one with the app still on real data):
        a branch step-back adds its notice; any real-data line goes once real data runs."""
        from .reasons import stepped_back_branch  # noqa: PLC0415
        plan = (self.h.app_rec or {}).get("data") or {}
        r = self._routes()
        sb = plan.get("steppedBack")
        if sb and r is not None:
            self.stepped_back = {**sb, "at": time.time()}
            r.notices.replace("stepped-back-branch", stepped_back_branch(sb["files"]), realAgain=True)
        if plan.get("mode") == "real" and r is not None:
            r.notices.drop("step-back", "stepped-back-branch")

    def _ctx(self):
        from . import setup  # noqa: PLC0415
        return setup.context(self.h.paths, self.h.worktree)

    def _routes(self):
        return getattr(self.h.edits, "routes", None) if self.h.edits is not None else None

    def _gate(self) -> dict | None:
        """Copy mode only, a data-code set, no turn open (switching runs the Rebuild sequence, F8), no rebuild running."""
        from .reasons import DATA_CODE_UNKNOWN, TURN_BUSY  # noqa: PLC0415
        plan = (self.h.app_rec or {}).get("data") or {}
        if self.h.worktree is None or plan.get("mode") != "copy":
            return {"ok": False, "error": "Use real data… works only while the app runs on a copy"}
        ctx = self._ctx()
        data = getattr(getattr(ctx, "config", None), "data", None)
        if on_home(plan, data):
            # Plan 10 step 7 (§8 row 3): never on the private home folder's apps, whatever the page asks.
            from .reasons import real_data_home  # noqa: PLC0415
            return {"ok": False, "id": "real-data-home", "sentence": real_data_home(ctx.facts.app_name)}
        if plan.get("base") == "container" or getattr(data, "base", None) == "container":
            # H2: from the config itself too, so a helper restart (whose plan comes back from data.json) can't lose it.
            from .reasons import real_data_container  # noqa: PLC0415
            return {"ok": False, "id": "real-data-container", "sentence": real_data_container(ctx.facts.app_name)}
        if not plan.get("dataCode"):
            return {"ok": False, "id": "data-code-unknown", "sentence": DATA_CODE_UNKNOWN}
        r = self._routes()
        if r is not None and r.turn_busy():
            return {"ok": False, "id": "turn-busy", "sentence": TURN_BUSY}
        if r is not None and r.rebuilding:
            return {"ok": False, "error": "a rebuild is already running"}
        return None

    def confirm(self, _data=None) -> dict:
        from .paths import clone_id  # noqa: PLC0415
        refused = self._gate()
        if refused:
            return refused
        return {"ok": True, **confirm(self.h.paths, self._ctx(), clone_id(self.h.worktree))}

    def start(self, _data=None) -> dict:
        """`Run on real data`: the holder check, the safety copy, the record, then the Rebuild sequence with the marker."""
        from .paths import clone_id  # noqa: PLC0415
        from .reasons import Refusal  # noqa: PLC0415
        refused = self._gate()
        if refused:
            return refused
        ctx = self._ctx()
        clone = clone_id(self.h.worktree)
        app = ctx.facts.app_name
        held = holders(self.h.paths, ctx.config.data, app)
        self.h.log("real_data_holders", lock=held["lock"], holders=[{"pid": x["pid"], "command": x["command"]}
                                                                    for x in held["holders"]])
        if held["refusal"] is not None:
            return {"ok": False, **held["refusal"].as_json(), "holders": held["holders"]}
        try:
            safety = make_safety_copy(self.h.paths, ctx, clone)
        except Refusal as r:
            self.h.log("safety_copy_refused", id=r.id)
            return {"ok": False, **r.as_json()}
        codes = data_code_set(ctx)
        session = None
        turns = getattr(self.h, "turns", None)
        if turns is not None:
            row = turns.sessions.pinned_row()
            session = {"session": row.get("session"), "pid": row.get("pid")} if row else None
        rec = {"mode": "real", "started": time.time(), "startedLocal": time.strftime("%F %T"), "pid": None,
               "key": key_for(ctx.config.data), "session": session, "fingerprint": fingerprint(ctx, codes),
               "dataCode": codes, "safety": {k: safety[k] for k in ("file", "madeAt", "size", "integrity")}}
        try:
            save_record(self.h.paths, clone, rec, app)
        except Refusal as r:
            self.h.log("real_data_record_refused", error=r.extra.get("detail"))
            return {"ok": False, **r.as_json()}
        self.h.log("real_data_start", safety=Path(safety["file"]).name, removed=safety["removed"], codes=len(codes))
        self.stepped_back = None
        out = self._routes().rebuild(real=True)
        return {**out, "safety": Path(safety["file"]).name, "removed": safety["removed"]}

    def back(self, _data=None) -> dict:
        """`Back to copy` (F9): the Rebuild sequence on the copy; setup clears the record once the app has stopped."""
        plan = (self.h.app_rec or {}).get("data") or {}
        if plan.get("mode") != "real":
            return {"ok": False, "error": "not a real-data run"}
        return self._routes().rebuild(real=False)

    def cloud_start(self, _data=None) -> dict:
        from .paths import clone_id  # noqa: PLC0415
        if self.h.worktree is None:
            return {"ok": False, "error": "no app set up yet"}
        return {"ok": True, **answer_cloud(self.h.paths, self._ctx(), clone_id(self.h.worktree))}

    def session_watch(self, every: float = 2.0) -> None:
        """F9: the pinned Claude session that started the real-data run is gone → back on the copy."""
        while True:
            time.sleep(every)
            try:
                self.session_tick()
            except Exception as e:  # noqa: BLE001
                self.h.log("real_data_session_watch_error", error=f"{type(e).__name__}: {e}")

    def session_tick(self) -> str | None:
        from .datacheck import process_alive  # noqa: PLC0415
        from .paths import clone_id  # noqa: PLC0415
        r = self._routes()
        if self.pending and not self._turn_busy() and r is not None and not r.rebuilding:
            # Step 9: the turn that changed data code has closed: the Rebuild on the copy runs by itself.
            self.pending = False
            self.h.log("real_data_step_back_rebuild")
            r.rebuild(real=False)
            return "rebuild"
        app = self.h.app_rec or {}
        plan = app.get("data") or {}
        if plan.get("mode") != "real" or self.h.worktree is None:
            return None
        clone = clone_id(self.h.worktree)
        if app.get("ending"):
            return self._ending_tick(clone, app["ending"])
        rec = read_record(self.h.paths, clone) or {}
        pid = (rec.get("session") or {}).get("pid")
        r = self._routes()
        if not pid or process_alive(pid) or r is None or r.rebuilding:
            return None
        self.h.log("real_data_session_gone", pid=pid)
        # The app closes before the Rebuild: one that fails ahead of "stop app" leaves the app up, and with no session it
        # may not stay on real data.
        stop = self._quit()
        if stop.get("open"):
            self.h.log("real_data_session_quit_failed", error=stop["error"])
            return None  # the record stays: the next look tries again
        self._run_ended(clone, plan, "the session ended")
        if self._turn_busy():
            self.pending = True
        else:
            r.rebuild(real=False)
        return "back"


def install(helper, web) -> RealData:
    import threading  # noqa: PLC0415
    rd = RealData(helper)
    helper.real_data = rd
    if getattr(helper, "edits", None) is not None:
        helper.edits.on_changes = rd.on_tree_changes
    web.routes["/api/real-data-confirm"] = rd.confirm
    web.routes["/api/real-data-start"] = rd.start
    web.routes["/api/back-to-copy"] = rd.back
    web.routes["/api/cloud-start"] = rd.cloud_start
    threading.Thread(target=rd.session_watch, name="real-data-session", daemon=True).start()
    return rd
