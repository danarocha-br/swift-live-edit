"""Setup (spec 3.2, 3.4; plan steps 6 and 7): config and data checks, the copy and the scan, the build, unhide, relink,
the command store, and the launch with the check after launch. Every step is timed.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import appctl, build, buildsettings, config, datacheck, datamode, envkeys, injection, pins
from . import stop as stop_mod
from .ledger import Ledger, ensure_state_folders
from .paths import Paths
from .reasons import APP_DIDNT_CLOSE, APP_DIDNT_CLOSE_QUESTION, STOPPED, Refusal, copy_failed_first_run


class SetupFailed(Exception):
    def __init__(self, step: str, message: str, refusal: Refusal | None = None):
        super().__init__(f"{step}: {message}")
        self.step, self.message, self.refusal = step, message, refusal


def load() -> float:
    return os.getloadavg()[0]


@dataclass
class Run:
    kind: str
    say: Callable[[str], None] = print
    steps: list = field(default_factory=list)
    started: float = field(default_factory=time.time)
    built: dict = field(default_factory=dict)  # the branch the copy was made from (slice 9 step 12)

    def step(self, name: str, fn: Callable, *a, **k):
        t, l0 = time.time(), load()
        self.say(f"[setup] {name} …")
        entry: dict = {"step": name, "load": round(l0, 1)}
        try:
            out = fn(*a, **k)
            entry["ok"] = True
            if isinstance(out, dict):
                # Objects in the app record stay out of the printed row: the process, and the watch on what it opens, whose
                # findings are the "check after launch" step's.
                entry.update({k2: v for k2, v in out.items() if k2 not in ("process", "watch")})
            return out
        except Refusal as r:
            entry.update(ok=False, refusal=r.as_json())
            raise SetupFailed(name, r.sentence, r)
        except (build.BuildFailed, RuntimeError, OSError, subprocess.SubprocessError) as e:
            entry.update(ok=False, error=str(e)[:600])
            raise SetupFailed(name, str(e)[:600])
        finally:
            entry["s"] = round(time.time() - t, 2)
            self.steps.append(entry)
            self.say(f"[setup] {name}: {'ok' if entry.get('ok') else 'FAILED'} in {entry['s']} s")

    def row(self, ok: bool, error: str | None = None) -> dict:
        return {"kind": self.kind, "ok": ok, "error": error, "totalS": round(time.time() - self.started, 1),
                "load0": self.steps[0]["load"] if self.steps else None, "load1": round(load(), 1), "steps": self.steps,
                "time": time.strftime("%F %T"), **({"built": self.built} if self.built else {})}


@dataclass
class Context:
    """What one worktree's setup works with."""
    paths: Paths
    worktree: Path
    config: config.Config
    facts: config.ProjectFacts

    @property
    def wt(self) -> Path:
        return self.paths.worktree_dir(self.worktree)

    @property
    def copy(self) -> Path:
        return self.paths.copy_dir(self.worktree)

    @property
    def gen_state(self) -> Path:
        return self.paths.gen_state_dir(self.worktree)

    @property
    def derived_data(self) -> Path:
        return self.paths.derived_data(self.worktree)

    @property
    def commands(self) -> build.Commands:
        cmds = self.paths.commands_dir(self.worktree)
        return build.Commands(cmds / "commands.json", self.paths.command_logs(self.worktree), self.copy)

    @property
    def manifest(self) -> Path:
        return self.gen_state / "manifest.json"

    @property
    def app_id(self) -> str:
        return self.facts.app_name

    def runtime_module(self) -> str | None:
        try:
            return json.loads((self.gen_state / "gen-state.json").read_text())["runtime"]["module"]
        except (FileNotFoundError, KeyError, TypeError, ValueError):
            return None


def facts_cache(paths: Paths, worktree: Path) -> buildsettings.Cache:
    """Xcode's answer about this clone's project, kept in the worktree's own state folder. The folder and the file are in
    the ledger before they are made, so uninstall finds them (a first start reads the config before it makes any folder)."""
    def record(path: Path) -> None:
        ledger = Ledger(paths)
        ledger.make_dir(path.parent, 0o755)
        ledger.remember("file", path, "what Xcode and SwiftPM said about the project")

    return buildsettings.Cache(paths.facts_cache(worktree), before_write=record)


def context(paths: Paths, worktree: Path, run=subprocess.run, offline: bool = False) -> Context:
    """`offline`: for a helper restart that finds an app still running, which must not wait for Xcode (or fail without it)."""
    cfg = config.read(worktree)
    facts = config.project_facts(cfg, cache=facts_cache(paths, worktree), run=run, offline=offline)
    return Context(paths, worktree, cfg, facts)


def files_read(ctx: Context) -> list[Path]:
    """The files `context` works from, and each package's folder: a watcher asks for it again when one of them changes. What
    isn't here is seen only by asking again: a second project or a workspace, a package's target folder or a path the config
    names that comes or goes, and the manifest of a package only another package names."""
    root, facts = ctx.worktree, ctx.facts
    project = root / facts.project
    files = [root / config.FILE_NAME, project / "project.pbxproj", *buildsettings.config_files(project, root)]
    if facts.entitlements:
        files.append(project.parent / facts.entitlements)
    if ctx.config.scheme:
        files.append(buildsettings.scheme_file(project, ctx.config.scheme))
    for package in facts.packages:
        files += [root / package, *sorted((root / package).glob("Package*.swift"))]  # the folder: a manifest added
    return files


def read_config(paths: Paths, worktree: Path) -> Context:
    """The first step of every start. `"data": "none"` is refused here when the app's code says otherwise (3b.2): a run
    with no data has no redirect, so the app would open its real data. Nothing is built, stopped or launched yet."""
    ctx = context(paths, worktree)
    check_config(ctx)
    return ctx


def check_config(ctx: Context) -> None:
    """What a start asks of a checked config beside the project: `onboard` asks the same of its proposal."""
    if ctx.config.data.none:  # asked here too, so other apps don't pay for the file scan
        config.check_none_contradicted(ctx.config, datamode.scope_files(ctx))
    config.check_app_groups(ctx.config, ctx.facts)  # Q8: an App Group's folder isn't moved by the private home


# MARK: Steps


def ensure_folders(ctx: Context, ledger: Ledger) -> dict:
    ensure_state_folders(ctx.paths, ledger)
    for kind, folder in (("dir", ctx.wt), ("dir", ctx.gen_state), ("dir", ctx.paths.commands_dir(ctx.worktree)),
                         ("derived-data", ctx.paths.dev_dir(ctx.worktree)), ("copy", ctx.copy)):
        ledger.make_dir(folder, 0o755, kind=kind)
    # Which real worktree this copy mirrors: the PreToolUse guard names the real file from it.
    (ctx.wt / "worktree.json").write_text(json.dumps({"path": str(ctx.worktree)}))
    return {}


COPY_TRIES = 3  # a copy takes about half a second; a tree saved to all the while is built as it was last read


def generate(ctx: Context, ledger: Ledger, before_copy: Callable | None = None) -> dict:
    """Step 1. `before_copy(ctx)` reads the tree right before each pass that copies it, for the build takes the rest of the setup
    and what is saved meanwhile isn't in it. It answers with a function that says whether the tree is still that one: when a file
    was saved while the copy was made, the copy is made again, so what was read is what is built."""
    gen = build.ensure_generator(ctx.paths, ledger)
    keys = envkeys.keys_for(ctx=ctx, gen=lambda: gen)
    opts_file = ctx.gen_state / "options.json"

    def write_options(keys):
        options = config.gen_options(ctx.config, ctx.facts, runtime_source(ctx, keys))
        opts_file.write_text(json.dumps(options, indent=1))

    write_options(keys)
    argv = [str(ctx.worktree), str(ctx.copy), str(ctx.gen_state), "--options", str(opts_file)]

    def copy_tree() -> dict:
        for _ in range(COPY_TRIES):
            note_copied(ctx)
            still = before_copy(ctx) if before_copy is not None else None
            report = run_pass(gen, "all", argv, "gen-failed")
            if still is None or still():
                break
        return report

    scan_report = run_pass(gen, "scan", argv, "scan-failed")
    report = copy_tree()
    after = envkeys.keys_for(ctx=ctx, gen=lambda: gen)
    if after != keys:
        # A first setup: the runtime module (and so which keys it can read) is known only now. Once more, with them.
        write_options(after)
        report = copy_tree()
        keys = after
    out = {"gen": report, "scanMatches": [f"{m['file']}:{m['line']}" for m in scan_report.get("matches", [])],
           "scanMs": scan_report.get("ms"), "envKeys": keys}
    runtime = report.get("runtime") or {}
    if ctx.facts.classic and runtime.get("module") == ctx.facts.app_module and ctx.facts.target_name:
        # Plan 4 step 10: no local package and no synchronized folders, so the copy's project gets the runtime's files.
        out["runtimeInProject"] = build.add_runtime_to_project(ctx.copy, ctx.facts.project, ctx.facts.target_name,
                                                               runtime["folder"])
    if ctx.facts.target_name:
        # Plan 4 step 14 (classic projects) and plan 10 step 6 (an Xcode 27 project with synchronized folders): without the
        # flag in the project file, InjectionNext offers to patch it and never watches, and the prime fails. Every copy's
        # project says it now; the build already passes the same value on its command line, which wins, so it builds alike.
        out["interposable"] = build.mark_interposable(ctx.copy, ctx.facts.project, ctx.facts.target_name)["interposable"]
    return out


def run_pass(gen: Path, verb: str, argv: list[str], failed: str) -> dict:
    """One of the generator's passes (`scan`, `all`): its report, or its refusal (`failed` when it names none)."""
    r = subprocess.run([str(gen), verb, *argv], capture_output=True, text=True)
    report = _json_line(r.stdout)
    if r.returncode != 0:
        raise Refusal(report.get("id", failed), report.get("error", r.stderr[-300:]))
    return report


def runtime_source(ctx: Context, keys: list[str]) -> Path:
    """The runtime's own folder, or with custom environment keys to read (plan 7 step 3), a staged copy of it whose
    `LiveEditEnvKeys.swift` holds their readers; staged too, without the taps, for an app that died with them (step 13)."""
    taps = envkeys.taps_off(ctx.wt) is None
    if not keys and taps:
        return build.RUNTIME_SRC
    return envkeys.stage_runtime(build.RUNTIME_SRC, ctx.gen_state / "runtime", keys, taps=taps)


def _json_line(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return {}


def do_build(ctx: Context, label: str, clean: bool) -> dict:
    scheme = build.find_scheme(ctx.worktree / ctx.facts.project, ctx.config.scheme, ctx.facts.target_name)
    log = ctx.paths.commands_dir(ctx.worktree) / f"build-{label}.log"
    try:
        return build.build(ctx.copy, ctx.facts.project, scheme, ctx.derived_data, log, clean=clean,
                           sandbox_off=ctx.facts.sandboxed)
    except build.BuildFailed as e:
        if f'does not contain a scheme named "{scheme}"' not in str(e) or not ctx.config.scheme:
            raise
        raise build.scheme_missing(scheme, ctx.facts.project) from e


def copy_data(ctx: Context, ledger: Ledger, say=print, confirmed_large: bool = False, refresh: bool = False,
              real: bool = False) -> dict:
    """Slice 3: the copy after step 1's checks and before step 2 (3b.3 "Order in setup"); only when none exists (F7), or
    always for `Refresh copy` (swapped in after step 2). A real-data launch makes no copy: its safety copy was made at the
    confirm, and the plan comes only from the record that confirm wrote. The cloud hold comes first, in every mode."""
    from .paths import clone_id  # noqa: PLC0415
    clone = clone_id(ctx.worktree)
    datamode.check_cloud(ctx.paths, ctx, clone)
    if real:
        # Step 9: a Rebuild during a real-data run compares the data code and the `data` section with what the run started
        # on; any difference ends the run first, and this Rebuild launches on the copy (`stepped-back-branch`).
        changed = datamode.fingerprint_changes(ctx, datamode.read_record(ctx.paths, clone) or {})
        if not changed:
            datamode.keep_record(ctx.paths, clone, ctx.facts.app_name)  # before step 2
            return datamode.real_plan(ctx.paths, ctx, clone)
        # The record stays until the app has stopped (`end_real_data`): a copy that fails here leaves the run going.
        plan = datamode.ensure_copy(ctx.paths, ctx.config.data, ctx.app_id, ctx.facts.app_name, ledger, say=say,
                                    own=lambda: own_models(ctx))
        if plan.get("mode") == "copy":
            plan["dataCode"] = datamode.data_code_set(ctx)
        plan["steppedBack"] = {"kind": "branch", "files": changed}
        return plan
    fn = datamode.refresh_copy if refresh else datamode.ensure_copy
    plan = fn(ctx.paths, ctx.config.data, ctx.app_id, ctx.facts.app_name, ledger, say=say,
              confirmed_large=confirmed_large, own=lambda: own_models(ctx))
    if plan.get("mode") == "copy":
        plan["dataCode"] = datamode.data_code_set(ctx)
    return plan


def end_real_data(ctx: Context, plan: dict) -> dict:
    """After step 2 of a copy-mode setup: a real-data run that was going has ended (F9; the app has stopped)."""
    from .paths import clone_id  # noqa: PLC0415
    if plan.get("mode") == "real":
        return {}
    back = plan.get("steppedBack")
    why = f"stepped back at Rebuild: {back['files'][:3]}" if back else "back on the copy"
    return {"ended": datamode.clear_record(ctx.paths, clone_id(ctx.worktree), why)}


def watch_plan(ctx: Context, pid: int, plan: dict, log: Path, on_kill=None):
    """The check after launch for a copy-mode plan (a copy, or the empty folder of a missing source). None for `"data":
    "none"` (no check, 3b.3) and for a real-data run (step 8)."""
    data = ctx.config.data
    if plan.get("mode") not in ("copy", "no-file", "not-own") or data.none:  # none: changed under an app on its copy
        return None
    container = data.base == "container"
    return datacheck.watch(pid, home=ctx.paths.app_home, folder_name=data.folder,
                           private_folder=Path(plan["folder"]), data_file=plan["file"], log=log,
                           app_name=ctx.facts.app_name, on_kill=on_kill,
                           real_base=data.real_base(ctx.paths.app_home) if container else None,
                           also_bases=(data.plain_base(ctx.paths.app_home),) if container else ())


def listed_files(ctx: Context) -> list[str]:
    """The worktree's files, tracked or untracked, less the ignored ones."""
    r = subprocess.run(["/usr/bin/git", "-C", str(ctx.worktree), "ls-files", "-co", "--exclude-standard", "-z"],
                       capture_output=True, text=True)
    return [f for f in r.stdout.split("\0") if f]


def component_files(ctx: Context) -> list[str]:
    """The Swift files the tagger reads: tracked or untracked in the worktree, inside the tag scope."""
    scope = json.loads((ctx.gen_state / "options.json").read_text()).get("tagInclude") or []
    prefixes = [g.split("*")[0] for g in scope]
    return [f for f in listed_files(ctx) if f.endswith(".swift") and any(f.startswith(p) for p in prefixes)
            and not any(part.endswith("Tests") or part == "Tests" for part in f.split("/"))]


def component_map(ctx: Context) -> Path:
    """Plan 5 step 8: spec 9.10's component rule, written where the runtime reads it (`LIVE_EDIT_COMPONENTS`)."""
    from . import components  # noqa: PLC0415
    from . import config as C  # noqa: PLC0415
    decision = components.decide(ctx.worktree, component_files(ctx), ctx.facts.app_module, C.read(ctx.worktree).components)
    path = ctx.gen_state / "components.json"
    components.write_map(path, decision)
    (ctx.gen_state / "components-decision.json").write_text(json.dumps(decision, sort_keys=True))
    return path


def modifier_map(ctx: Context) -> Path:
    """Slice 7 step 4: the custom modifiers' body lines, from the index, where the runtime reads them (`LIVE_EDIT_MODIFIERS`).
    The helper writes it again after each index refresh. An index that fails leaves an empty map: no layer is lifted."""
    from .index import MODIFIERS, Index, write_modifier_map  # noqa: PLC0415
    path = ctx.gen_state / MODIFIERS
    try:
        report = Index(lambda: build.ensure_generator(ctx.paths), ctx.worktree, ctx.paths.state).refresh()
    except Exception:  # noqa: BLE001
        report = {"ok": False}
    if not write_modifier_map(path, report, ctx.facts.app_module) and not path.exists():
        path.write_text("{}")
    return path


GUARD_DECLARATION = "private let __liveEditHome: Void = {"  # the generator's guard (AppShape.swift `guardText`)


def check_guard(ctx: Context, gen: Path | None = None) -> dict:
    """Rule 57, before each launch of an app on the private home folder: the copy's App file holds the guard, as the first
    member of the App struct, on its opening brace's line. `survey` reads the clone (it lists files with git, and the copy
    isn't a repository) for the App file and that line; the copy keeps the clone's lines, so the line is read in the copy,
    which is what was built. A line that moved with an edit not yet copied refuses, never launches. Anything else and nothing
    is launched. Apps with their own redirect have no guard."""
    if not ctx.config.private_home:
        return {}
    found = _guard_missing(ctx, gen)
    if isinstance(found, dict):
        return found
    raise Refusal("guard-missing", f"I didn't launch the app: the guard that keeps it off its real data isn't in the copy "
                  f"({found}). Run /swift-live-edit:run again to make the copy anew.")


SURVEY_ERRORS = (OSError, RuntimeError, subprocess.SubprocessError, build.BuildFailed)


def survey(ctx: Context, gen: Path | None = None) -> tuple[int, dict]:
    """`live-edit-gen survey` on the clone, with the options the copy was generated with: its exit status and its JSON line.
    It writes nothing. Raises one of `SURVEY_ERRORS` when the generator can't be built or run, or takes over 120 s."""
    gen = gen or build.ensure_generator(ctx.paths)
    r = subprocess.run([str(gen), "survey", str(ctx.worktree), "--options", str(ctx.gen_state / "options.json")],
                       capture_output=True, text=True, timeout=120)
    return r.returncode, _json_line(r.stdout)


def own_models(ctx: Context, gen: Path | None = None):
    """Plan 10 step 7: the app's own models, for the check of a copy of the shared `default.store` (`ownmodels.check`): its
    `@Model` classes and their structs from `survey`, and the Core Data model files in its folders and local packages. Fails
    closed: models that can't be read refuse the start rather than skip the check."""
    from . import ownmodels  # noqa: PLC0415
    from .reasons import models_unreadable  # noqa: PLC0415
    source = str(ctx.config.data.real_file(ctx.paths.app_home))
    try:
        code, out = survey(ctx, gen)
    except subprocess.TimeoutExpired:
        raise models_unreadable(ctx.facts.app_name, source, "reading the code took too long")
    except build.BuildFailed:
        raise models_unreadable(ctx.facts.app_name, source, "the code reader didn't build")
    except SURVEY_ERRORS:
        raise models_unreadable(ctx.facts.app_name, source, "the code reader couldn't run")
    if code != 0 or not isinstance(out.get("models"), list):
        raise models_unreadable(ctx.facts.app_name, source, "the code reader stopped with an error")
    try:
        return ownmodels.app_models(out, ownmodels.model_files(ctx.worktree, ctx.facts.app_folders + ctx.facts.packages))
    except ownmodels.ModelUnreadable as e:
        raise models_unreadable(ctx.facts.app_name, source, f"the Core Data model `{e}` couldn't be read")


def _guard_missing(ctx: Context, gen: Path | None) -> dict | str:
    """`{"guard": "<file>:<line>"}` when the copy's App file holds it, else what was found instead."""
    try:
        app_file = json.loads((ctx.gen_state / "gen-state.json").read_text()).get("appFile")
    except (OSError, ValueError):
        app_file = None
    if not app_file:
        return "no App file recorded"
    try:
        code, out = survey(ctx, gen)
        lines = (ctx.copy / app_file).read_text(encoding="utf-8", errors="replace").split("\n")
    except SURVEY_ERRORS as e:
        return f"the check couldn't read the app: {type(e).__name__}"
    app = out.get("app") or {}
    line = app.get("guardLine")
    if code != 0 or app.get("file") != app_file or not isinstance(line, int):
        return f"the copy's App struct isn't in `{app_file}`"
    if 0 < line <= len(lines) and GUARD_DECLARATION in lines[line - 1]:
        return {"guard": f"{app_file}:{line}"}
    return f"`{app_file}` line {line} has no guard"


# What the launched app runs on, kept in `data.json` for a helper restart (`resume_watch`). No data content.
PLAN_ALWAYS = ("mode", "key", "folder", "file", "missing", "source", "copy", "lockNotDeclared", "base", "dataCode")
PLAN_KEPT = (*PLAN_ALWAYS, "redirect", "home", "notOwn", "real")

# Plan 10 step 7: the variables that give an app on the private home folder its home. `CFFIXED_USER_HOME` moves what
# Foundation calls the home (and so SwiftData's default store), `HOME` what reads the variable (step 1), and `LIVE_EDIT_HOME`
# is what the guard compares them with (rule 57). Set only here, only for these apps: `appctl` passes neither of the first
# two's values from the helper's own environment but `HOME`'s, which this replaces.
HOME_VARIABLES = ("CFFIXED_USER_HOME", "HOME", "LIVE_EDIT_HOME")


def home_env(plan: dict) -> dict[str, str]:
    """The three home variables, all set to the plan's private home. A plan without one never launches (rule 57)."""
    home = plan.get("home")
    if not home:
        raise RuntimeError("an app on the private home folder with no private home in its plan")
    return {name: home for name in HOME_VARIABLES}


def launch(ctx: Context, ledger: Ledger, plan: dict, *, injection: dict[str, str] | None = None,
           log_name: str | None = None, on_kill=None, opened: list | None = None) -> dict:
    """Step 9 with the check after launch. Returns the app record and the running watch. No launch arguments, ever.
    `opened` takes that record as soon as the app is up, for a caller that must know it if saving its details then fails."""
    if appctl.running(ctx.paths):
        raise RuntimeError("the app is already running")
    if plan.get("mode") not in ("copy", "no-file", "not-own", "none", "real"):
        raise RuntimeError(f"no checked copy to launch on ({plan.get('mode')})")  # rule 16
    guarded = check_guard(ctx)  # rule 57: before anything is started
    product = build.product(ctx.derived_data, ctx.facts.product_name or ctx.facts.app_name)
    env = {
        "LIVE_EDIT_BRIDGE_DIR": str(ctx.paths.run_dir),
        "LIVE_EDIT_HOLD": "1",
        "LIVE_EDIT_MANIFEST": str(ctx.manifest),
        "LIVE_EDIT_SOURCE_ROOT": str(ctx.copy),
        "LIVE_EDIT_COMPONENTS": str(component_map(ctx)),
        "LIVE_EDIT_MODIFIERS": str(modifier_map(ctx)),
        **(injection or {}),
    }
    if ctx.config.private_home:
        env.update(home_env(plan))  # plan 10 step 7: no `LIVE_EDIT_DATA_DIR`, the app has no redirect line
    elif plan["mode"] in ("copy", "no-file"):
        env["LIVE_EDIT_DATA_DIR"] = plan["folder"]
    elif plan["mode"] == "real":
        # The marker, only from a plan built from the record the confirm wrote (C15): the redirect line steps aside.
        env["LIVE_EDIT_DATA_DIR"] = datamode.MARKER
        if not plan.get("realFolder"):
            raise RuntimeError("a real-data plan without its real folder")  # the redirect would fail closed anyway
        env[datamode.REAL_FOLDER_VARIABLE] = plan["realFolder"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log = ctx.wt / "logs" / (log_name or f"app-{stamp}.log")
    if plan["mode"] == "real":
        datamode.mark_launch(ctx.paths, ctx.worktree, ctx.facts.app_name)  # written, or nothing is launched
    rec = appctl.launch(ctx.paths, product.executable, env, log)
    rec["watch"] = watch_plan(ctx, rec["pid"], plan, ctx.wt / "logs" / f"lsof-{stamp}.jsonl", on_kill)
    rec["data"] = plan
    rec["appName"] = ctx.facts.app_name
    rec["dataDir"] = env.get("LIVE_EDIT_DATA_DIR")  # in the setup row: the launch log of C15
    if ctx.config.private_home:
        rec["home"] = plan["home"]
    rec.update(guarded)
    if opened is not None:
        opened.append(rec)
    if plan["mode"] == "real":
        datamode.record_pid(ctx.paths, ctx.worktree, rec["pid"])
    # What the launched app runs on, for a helper restart (resume_watch): mode, folder, file. No data content.
    tmp = ctx.paths.run_dir / "data.json.tmp"
    tmp.write_text(json.dumps({"pid": rec["pid"], **{k: plan.get(k) for k in PLAN_KEPT if k in plan or k in PLAN_ALWAYS}}))
    os.replace(tmp, ctx.paths.run_dir / "data.json")
    return rec


def opened_app(paths: Paths, worktree: Path, opened: list) -> dict | None:
    """The app a failed launch had already opened, so the helper still knows what it runs on. On real data the record takes
    its pid if it can now: a helper restart quits the app the record names (F9)."""
    if not opened:
        return None
    rec = opened[0]
    if rec["data"]["mode"] == "real":
        with contextlib.suppress(OSError):  # the launch's own error is already in the row
            datamode.record_pid(paths, worktree, rec["pid"])
    return rec


def check_after_launch(run: "Run", app: dict) -> None:
    """The 15 s rule (3b.3): wait for the pass up to 15 s; then the app is not killed and setup goes on, and the page shows
    `copy-not-confirmed` until the file is seen. A kill (`real-file-open`) fails setup."""
    w = app.get("watch")
    if w is None:
        run.steps.append({"step": "check after launch", "ok": True, "skipped": app["data"]["mode"], "s": 0})
        return
    t = time.time()
    confirmed = w.wait_confirmed(datamode.CONFIRM_WINDOW)
    run.steps.append({"step": "check after launch", "ok": bool(confirmed or not w.killed), "confirmed": confirmed,
                      "lsofLooks": w.looks, "killed": w.killed, "s": round(time.time() - t, 2),
                      "confirmedAfterS": None if w.confirmed_at is None else round(w.confirmed_at - w.started, 2),
                      **({} if confirmed or w.killed else {"line": "copy-not-confirmed"})})
    if w.killed:
        raise SetupFailed("check after launch", w.killed.get("sentence", "real-file-open"))


WINDOW_WAIT = 60.0
NO_ANSWER_WAIT = 15.0  # a runtime that hasn't answered by then isn't waited for: the step is skipped, not the window blamed  # seconds, the same limit as "connect"


def wait_window(ctx: Context, ask_state, pid: int, limit: float = WINDOW_WAIT, every: float = 0.5) -> dict:
    """For an app whose window the generator hooks (a config with no entry points), the start waits
    for the inspector's state to show a window that is visible, and ends with a sentence when none opens. An app with entry
    points may keep its panel hidden on purpose (a popup app's), so it isn't asked. `ask_state` asks the app for `insp state`;
    without one (a setup run outside the helper) the step is skipped. An app that never answers isn't blamed on its window:
    nothing before this step waits for the runtime's connection, so the step is skipped and says so."""
    from .reasons import window_not_open  # noqa: PLC0415
    if ctx.config.entry_points or ask_state is None:
        return {"skipped": "entry points" if ctx.config.entry_points else "no app connection"}
    t = time.time()
    answered = False
    while time.time() - t < limit:
        state = ask_state() or {}
        answered = answered or state.get("ok") is True  # the runtime sends `window` only once there is one
        if state.get("window") and state.get("windowVisible"):
            return {"windowAfterS": round(time.time() - t, 2)}
        if not datacheck.process_alive(pid):
            raise RuntimeError("the app quit before its window opened")
        if not answered and time.time() - t >= min(NO_ANSWER_WAIT, limit):
            break
        time.sleep(every)
    if not answered:
        return {"skipped": "the app's runtime never answered", "waitedS": round(time.time() - t, 1)}
    raise window_not_open(ctx.facts.app_name, ctx.config.window, int(limit))


def fingerprint(ctx: Context) -> dict:
    def git(*a):
        return subprocess.run(["/usr/bin/git", "-C", str(ctx.worktree), *a], capture_output=True, text=True).stdout.strip()
    return {
        "worktree": str(ctx.worktree), "branch": git("symbolic-ref", "-q", "--short", "HEAD") or "(detached)",
        "head": git("rev-parse", "HEAD"), "derivedData": str(ctx.derived_data),
        "xcode": subprocess.run(["/usr/bin/xcodebuild", "-version"], capture_output=True, text=True).stdout.split("\n")[0],
        "injectionNext": pins.status(ctx.paths).get("versions"), "generator": build.generator_key(),
        "runtime": build.runtime_key(),
        "envKeys": envkeys.fingerprint(envkeys.keys_for(ctx=ctx)),
        "envTaps": "off" if envkeys.taps_off(ctx.wt) else "on",
        "config": ctx.config.checksum,
    }


def current_branch(worktree: Path) -> str:
    """The worktree's branch, "" when HEAD is detached (as the branch watch reads it)."""
    return subprocess.run(["/usr/bin/git", "-C", str(worktree), "symbolic-ref", "-q", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def launched(row: dict) -> bool:
    """Whether a setup's own launch ran after its last build: the app then runs the new build, even when a later step
    (connect, prime, proof) failed. A second pass without the taps starts over at its build."""
    out = False
    for s in row.get("steps") or []:
        if s.get("step") == "build":
            out = False
        elif s.get("step") == "launch":
            out = bool(s.get("ok"))
    return out


def trust_file(ctx: Context) -> Path:
    return ctx.wt / "trust.json"


def injection_log(ctx: Context) -> Path:
    return ctx.wt / "logs" / "injectionnext.log"


def stale_reasons(ctx: Context) -> list[str]:
    """Stale when any of these changed since the last trusted setup, or InjectionNext is not running, or it runs for another
    worktree (spec 3.1)."""
    try:
        before = json.loads(trust_file(ctx).read_text())
    except (FileNotFoundError, ValueError):
        return ["never set up"]
    now = fingerprint(ctx)
    out = [k for k in ("branch", "head", "derivedData", "xcode", "injectionNext", "generator", "runtime", "envKeys", "envTaps", "config") if before.get(k) != now[k]]
    if injection.ours(ctx.paths) is None:
        out.append("InjectionNext not running")
    elif not injection.started_with(ctx.paths, injection_log(ctx)):
        out.append("InjectionNext runs for another worktree")
    return out


SWIFT_CHANGED = "Swift files changed"


def swift_files(ctx: Context) -> list[str]:
    """Every Swift file the copy takes (`CopyPass.all`): what git lists, and what `copy.extra` names."""
    return sorted({f for f in [*listed_files(ctx), *ctx.config.copy_extra] if f.endswith(".swift")})


def hashes(root: Path, rels: list[str]) -> dict[str, str]:
    """Each file's hash. One that can't be read is left out."""
    out = {}
    for rel in rels:
        with contextlib.suppress(OSError):
            out[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
    return out


def copied_file(ctx: Context) -> Path:
    return ctx.wt / "copied-swift.json"


def built_file(ctx: Context) -> Path:
    return ctx.wt / "built-swift.json"


def note_copied(ctx: Context) -> None:
    """Right before the copy is made again: the Swift files as they are now, kept until their build is opened (`note_built`).
    From here on the copy may not be the last build's, so what that one was made from is forgotten: should this setup fail,
    the next start builds again."""
    built_file(ctx).unlink(missing_ok=True)
    copied_file(ctx).write_text(json.dumps(hashes(ctx.worktree, swift_files(ctx))))


def note_built(ctx: Context) -> None:
    """The build of the copy has opened. Kept: the Swift files `note_copied` read, and the copy's own, which a reload changes.
    Not before the launch: a build that never opened isn't taken as known (`on_new_build`), so it must not be opened as the
    last build later."""
    with contextlib.suppress(OSError, ValueError):  # not recorded, then: the next start builds
        source = json.loads(copied_file(ctx).read_text())
        tmp = built_file(ctx).with_suffix(".tmp")
        tmp.write_text(json.dumps({"source": source, "copy": hashes(ctx.copy, list(source))}))
        os.replace(tmp, built_file(ctx))


def swift_changed(ctx: Context) -> bool:
    """Whether a start with nothing stale and no app open must build all the same (the user, 24 Dec 2026): the last build that opened isn't known to be made from the Swift files as they are now, or the copy has changed
    since. Not one of `stale_reasons`: those also stop InjectionNext and clear its state, which this doesn't need, and with
    the app open its edits are the page's to reload, hold or ask a Rebuild for."""
    try:
        built = json.loads(built_file(ctx).read_text())
    except (OSError, ValueError):
        return True
    files = swift_files(ctx)
    return not files or built != {"source": hashes(ctx.worktree, files), "copy": hashes(ctx.copy, files)}


def component_for_proof(ctx: Context) -> str:
    """The first view-bearing file of the runtime module (a package, never the app target), from the manifest."""
    manifest = json.loads(ctx.manifest.read_text())
    module = ctx.runtime_module()
    paths = sorted({e["path"] for e in manifest.values() if e["key"].startswith(f"{module}/")})
    if not paths:
        raise RuntimeError("no view-bearing file in the runtime module for the proof")
    return paths[0]


def runtime_folder(ctx: Context) -> str:
    return json.loads((ctx.gen_state / "gen-state.json").read_text())["runtime"]["folder"]


def stop_app(paths: Paths, quit_event, name: str, force: bool = False) -> dict:
    """Step 2: the running copy closes before the new one starts. The quit event (by the bridge, else the Apple event by
    pid), waited for as long as `stop` waits; an app still open stops the setup with `app-didnt-close`, and only the user's yes in chat (`force`) sends TERM, never SIGKILL,
    as with `stop` (G12). Slice 10 step 14: a Rebuild TERMed a large app's trial copy after 20 s without asking."""
    if force:
        return appctl.stop(paths, None, limit=stop_mod.FORCE_WAIT_S)  # TERM, the user said yes
    out = appctl.stop(paths, quit_event, limit=stop_mod.APP_WAIT_S, term=False)
    if out.get("open"):
        # The question travels with the refusal, as `stop`'s does, so the skills show it word for word.
        raise Refusal("app-didnt-close", APP_DIDNT_CLOSE.format(app=name), kind=STOPPED,
                      extra={"question": APP_DIDNT_CLOSE_QUESTION.format(app=name), "pid": out["was"],
                             "how": out["how"], "waitedS": out["waitedS"]})
    return out


def setup(paths: Paths, worktree: Path, *, clean: bool = False, with_injection: bool = True, rebuild: bool = False,
          say=print, quit_event=None, confirmed_large: bool = False, refresh: bool = False,
          real: bool = False, ask_state=None, force: bool = False, before_copy=None) -> tuple[dict, dict | None]:
    """Setup steps 1 to 12, and once more without the environment taps when the app crashed at launch with them (slice 7
    step 13: Maccy dies with any layer around its tags)."""
    kw = dict(clean=clean, with_injection=with_injection, rebuild=rebuild, say=say, quit_event=quit_event,
              confirmed_large=confirmed_large, refresh=refresh, real=real, ask_state=ask_state, force=force,
              before_copy=before_copy)
    row, app = _setup(paths, worktree, **kw)
    if row["ok"] or app is None or not with_injection:
        return row, app
    sig = envkeys.crashed(app.get("process"))
    wt = paths.worktree_dir(worktree)
    if sig is None or envkeys.taps_off(wt):
        return row, app
    failed = (row.get("error") or "").split(":")[0]
    rec = envkeys.set_taps_off(wt, sig, failed)
    say(f"[setup] the app crashed at launch ({rec['signal']}) with the environment taps built in: building it without them")
    row2, app2 = _setup(paths, worktree, **kw)
    row2["steps"] = [*row["steps"], {"step": "taps off", "ok": True, **rec, "s": 0}, *row2["steps"]]
    row2["tapsOff"] = rec
    return row2, app2


def _setup(paths: Paths, worktree: Path, *, clean: bool = False, with_injection: bool = True, rebuild: bool = False,
           say=print, quit_event=None, confirmed_large: bool = False, refresh: bool = False,
           real: bool = False, ask_state=None, force: bool = False, before_copy=None) -> tuple[dict, dict | None]:
    """Setup steps 1 to 12 (step 6 of the plan ran 1, 2, 5 to 9 with `with_injection=False`)."""
    run = Run("refresh" if refresh else "rebuild" if rebuild else "setup", say)
    ledger = Ledger(paths)
    app, opened = None, []
    try:
        ctx = run.step("read config", read_config, paths, worktree)
        if with_injection:
            pin = pins.status(paths)
            if pin["state"] != "ok":
                raise SetupFailed("pin", f"InjectionNext pin is {pin['state']}: {json.dumps(pin)}")
        stale = stale_reasons(ctx) if with_injection else ["no injection"]
        run.steps.append({"step": "stale", "ok": True, "reasons": stale, "s": 0})
        run.step("folders", ensure_folders, ctx, ledger)
        run.built = {"branch": current_branch(ctx.worktree)}  # what the copy is made from, a step before it is made
        run.step("generate copy", generate, ctx, ledger, before_copy)  # 1
        plan = run.step("copy data", copy_data, ctx, ledger, say, confirmed_large, refresh, real)  # 1, after its checks
        run.step("stop app", stop_app, paths, quit_event, ctx.facts.app_name, force)  # 2
        run.step("end real data", end_real_data, ctx, plan)
        if plan.get("pending"):
            run.step("swap in the new copy", datamode.swap_in, paths, plan, ledger)  # Refresh copy, after step 2
        in_log = injection_log(ctx)
        if with_injection and stale:
            run.step("stop InjectionNext", injection.stop, paths, False)  # 3
            run.step("clear stale state", injection.clear_stale, paths, ctx.facts.app_name,
                     ctx.commands.logs, ledger)  # 4
        if with_injection:
            run.step("start InjectionNext", injection.start, paths, in_log, False)
        label = f"{run.kind}-{int(time.time())}"
        b = run.step("build", do_build, ctx, label, clean)  # 5
        run.step("unhide", build.unhide, ctx.derived_data)  # 6
        r = run.step("relink", do_build, ctx, label + "-relink", False)  # 7
        cmds = ctx.commands
        run.step("keep commands", lambda: {"build": cmds.merge(Path(b["log"]), label),
                                           "relink": cmds.merge(Path(r["log"]), label + "-relink")})  # 8
        probe = paths.run_dir / "probe.txt"
        in_off = injection._size(in_log)
        env = injection.launch_env(paths, ctx.copy, probe) if with_injection else None
        app = run.step("launch", launch, ctx, ledger, plan, injection=env, opened=opened)  # 9
        note_built(ctx)
        if with_injection:
            run.step("connect", injection.wait_connected, Path(app["log"]), in_log, in_off, app["pid"])  # 10
            run.step("prime", injection.prime, cmds, in_log)
        check_after_launch(run, app)  # steps 11 and 12 wait for the pass, with the 15 s rule
        run.step("window", wait_window, ctx, ask_state, app["pid"])  # before the proof, whose edit needs the window
        if with_injection:
            run.step("proof", injection.proof, ctx.copy, runtime_folder(ctx), component_for_proof(ctx), Path(app["log"]),
                     probe)  # 11
            run.step("trust", lambda: trust_file(ctx).write_text(json.dumps({**fingerprint(ctx),
                                                                              "trustedAt": time.strftime("%F %T")})))  # 12
        return run.row(True), app
    except SetupFailed as e:
        return failed_row(run, e), app or opened_app(paths, worktree, opened)


def failed_row(run: "Run", e: SetupFailed) -> dict:
    row = run.row(False, f"{e.step}: {e.message}")
    if e.refusal is not None:
        first = e.step == "copy data" and e.refusal.id != "copy-kept-old"  # a Refresh keeps the app: no Try again
        row["refusal"] = copy_failed_first_run(e.refusal) if first else e.refusal.as_json()
    return row


def relaunch(paths: Paths, worktree: Path, say=print, quit_event=None, ask_state=None,
             force: bool = False) -> tuple[dict, dict | None]:
    """Steps 9 to 11 only: relaunch, prime, prove (plan step 7's prime proof)."""
    run = Run("relaunch", say)
    ledger = Ledger(paths)
    app, opened = None, []
    try:
        ctx = run.step("read config", read_config, paths, worktree)
        plan = run.step("copy data", copy_data, ctx, ledger, say)  # reuses the working copy (F7); rule 16 otherwise
        run.step("stop app", stop_app, paths, quit_event, ctx.facts.app_name, force)
        run.step("end real data", end_real_data, ctx, plan)
        in_log = injection_log(ctx)
        probe = paths.run_dir / "probe.txt"
        in_off = injection._size(in_log)
        app = run.step("launch", launch, ctx, ledger, plan, injection=injection.launch_env(paths, ctx.copy, probe),
                       opened=opened)
        run.step("connect", injection.wait_connected, Path(app["log"]), in_log, in_off, app["pid"])
        run.step("prime", injection.prime, ctx.commands, in_log)
        check_after_launch(run, app)
        run.step("window", wait_window, ctx, ask_state, app["pid"])
        run.step("proof", injection.proof, ctx.copy, runtime_folder(ctx), component_for_proof(ctx), Path(app["log"]), probe)
        return run.row(True), app
    except SetupFailed as e:
        return failed_row(run, e), app or opened_app(paths, worktree, opened)
