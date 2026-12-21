"""The app's custom environment keys the runtime's environment tap reads (plan 7 step 3, #6).

A custom key (`@Entry var contentMargin`) is read through the app's own key path, which the copy compiles: there is no
public way to read one by name at run time. So the helper writes `LiveEditEnvKeys.swift`, one reader per key path, into a
staged copy of the runtime's files, and the generator copies that folder into the tagged copy as it copies the runtime.
Nothing is written in the real tree.

The keys must be visible from the module the runtime is compiled into (`gen-state.json`'s `runtime.module`): declared in it,
or public in a module it imports. A key that isn't would fail the copy's build.

The keys come from the syntax index (step 2): every environment key declared in the runtime module's own folder, except
`private` and `fileprivate` ones, which no other file can read. A key declared in another module is left out, even a public
one, since the readers' file imports only SwiftUI. On a first setup the runtime module isn't known until the generator
has run once, so `setup.generate` asks again after it and generates once more if the list changed.
`LIVE_EDIT_ENV_KEYS` in the helper's environment at start (names or key paths, separated by commas or spaces) still
overrides the index, for a key it misses.

Slice 7 step 13: the taps themselves are a layer around every tag (`LiveEditSrc.swift`), and some apps die at launch with
any layer there (Maccy). When one did, setup remembers it for the worktree (`envtaps.json`) and stages
`notaps/LiveEditSrc.swift` instead: no layer, as in slice 6, and the page says the panel can't trace inherited values.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

FILE = "LiveEditEnvKeys.swift"
SRC_FILE = "LiveEditSrc.swift"  # the view tag, with the taps; `notaps/` holds it without them
NOTAPS = "notaps"
STATE = "envtaps.json"
CRASH_SIGNALS = {4: "SIGILL", 5: "SIGTRAP", 6: "SIGABRT", 10: "SIGBUS", 11: "SIGSEGV"}
# The origin line of a row the taps would read, in an app built without them (step 13).
O_UNTRACED = "The panel can't trace inherited values in this app"  # slice 7 step 13
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def normalize(key: str) -> str | None:
    """`contentMargin`, `\\.contentMargin` or `\\EnvironmentValues.contentMargin` → `contentMargin`; anything else → None."""
    k = key.strip()
    for prefix in ("\\EnvironmentValues.", "\\."):
        if k.startswith(prefix):
            k = k[len(prefix):]
            break
    if k.startswith("`") and k.endswith("`") and len(k) > 2:
        k = k[1:-1]
    return k if _NAME.match(k) else None


def clean(keys) -> list[str]:
    """Normalized, without repeats, in the order given. Keys that aren't a plain property name are dropped."""
    out: list[str] = []
    for key in keys or []:
        k = normalize(str(key))
        if k and k not in out:
            out.append(k)
    return out


def keys_from_env(environ=None) -> list[str]:
    raw = (environ if environ is not None else os.environ).get("LIVE_EDIT_ENV_KEYS", "")
    return clean(re.split(r"[,\s]+", raw))


def runtime_module_folder(gen_state: Path) -> str | None:
    """The folder of the module the runtime is compiled into (`…/Sources/DesignSystem`), from the last generator run."""
    try:
        folder = json.loads((Path(gen_state) / "gen-state.json").read_text())["runtime"]["folder"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return folder.rsplit("/", 1)[0] if isinstance(folder, str) and "/" in folder else None


def keys_from_index(report: dict, module_folder: str) -> list[str]:
    """The index's environment keys the runtime module can read: declared under its folder, not private or fileprivate.
    In declaration order (file, then line)."""
    found = []
    for rel, f in (report.get("files") or {}).items():
        if not rel.startswith(module_folder.rstrip("/") + "/"):
            continue
        for k in f.get("envKeys", []):
            if k.get("access") not in ("private", "fileprivate"):
                found.append((rel, k.get("line", 0), k["name"]))
    return clean(name for _, _, name in sorted(found))


def keys_for(environ=None, ctx=None, gen=None) -> list[str]:
    """The keys the copy's runtime reads: `LIVE_EDIT_ENV_KEYS` when set, else, given a setup context, the index's keys the
    runtime module can read (none before the generator has placed the runtime once)."""
    explicit = keys_from_env(environ)
    if explicit or ctx is None:
        return explicit
    folder = runtime_module_folder(ctx.gen_state)
    if folder is None:
        return []
    from . import build  # noqa: PLC0415
    from .index import Index  # noqa: PLC0415
    report = Index(gen or (lambda: build.ensure_generator(ctx.paths)), ctx.worktree, ctx.paths.state).refresh()
    return keys_from_index(report, folder) if report.get("ok") else []


def swift_source(keys) -> str:
    """`LiveEditEnvKeys.swift` for these keys. With none, the runtime's own default file, byte for byte."""
    keys = clean(keys)
    names = "[]" if not keys else "[" + ", ".join(f'"{k}"' for k in keys) + "]"
    if keys:
        body = "[\n" + "".join(f'                "{k}": env.{k} as Any,\n' for k in keys) + "            ]"
        read = (f"        @MainActor static func read(_ env: EnvironmentValues) -> [String: Any] {{\n"
                f"            {body}\n"
                f"        }}\n")
    else:
        read = "        @MainActor static func read(_ env: EnvironmentValues) -> [String: Any] { [:] }\n"
    head = ("// live-edit runtime: the app's own environment keys the environment tap reads (plan 7 step 3, #6). "
            "Copy only, Debug only.\n")
    if keys:
        head += "// Written by the helper at setup (`helper/envkeys.py`) from the keys it was given. Not in the real tree.\n"
    else:
        head += ("// This is the empty default. At setup the helper writes this file again, in the copy only, with one "
                 "reader per key path it\n"
                 "// was given (`helper/envkeys.py`), so the runtime reads a custom key through the app's own key path, "
                 "which the copy compiles.\n")
    return (head
            + "#if DEBUG\n"
            + "    import SwiftUI\n"
            + "\n"
            + "    enum LiveEditEnvKeys {\n"
            + "        /// The custom keys' names, as the helper gave them.\n"
            + f"        nonisolated static let names: [String] = {names}\n"
            + "\n"
            + "        /// Each custom key's value in `env`, by name.\n"
            + read
            + "    }\n"
            + "#endif\n")


def fingerprint(keys) -> str | None:
    """Part of setup's fingerprint, so a changed key list rebuilds the copy. None with no keys: nothing changes then."""
    keys = clean(keys)
    if not keys:
        return None
    return hashlib.sha256(swift_source(keys).encode()).hexdigest()[:12]


def stage_runtime(source: Path, dest: Path, keys, taps: bool = True) -> Path:
    """The runtime's files with `LiveEditEnvKeys.swift` written for `keys`, in `dest`, for the generator's `runtimeSource`.
    Without `taps`, `LiveEditSrc.swift` is the one in `notaps/`. Swift files in `dest` that the runtime no longer has are
    removed; files that didn't change are left alone."""
    dest.mkdir(parents=True, exist_ok=True)
    wanted = {p.name for p in source.glob("*.swift")} | {FILE}
    for stale in dest.glob("*.swift"):
        if stale.name not in wanted:
            stale.unlink()
    for p in sorted(source.glob("*.swift")):
        if p.name == FILE:
            continue
        if p.name == SRC_FILE and not taps:
            p = source / NOTAPS / SRC_FILE
        target = dest / p.name
        if not target.exists() or target.read_bytes() != p.read_bytes():
            shutil.copyfile(p, target)
    text = swift_source(keys)
    target = dest / FILE
    if not target.exists() or target.read_text() != text:
        target.write_text(text)
    return dest


# MARK: - Built without the taps (step 13)


def taps_off(wt: Path) -> dict | None:
    """Why this worktree's copy is built without the taps, or None when it has them."""
    try:
        return json.loads((wt / STATE).read_text())
    except (FileNotFoundError, ValueError):
        return None


def set_taps_off(wt: Path, signal: int, step: str) -> dict:
    """Remembered for the worktree: the next setups build without the taps until the file is removed."""
    import time  # noqa: PLC0415
    rec = {"off": True, "signal": CRASH_SIGNALS.get(signal, signal), "failedStep": step, "at": time.strftime("%F %T")}
    tmp = wt / (STATE + ".tmp")
    tmp.write_text(json.dumps(rec))
    os.replace(tmp, wt / STATE)
    return rec


def crashed(process) -> int | None:
    """The signal that ended the launched app, when a crash did (not a quit, not our TERM or KILL)."""
    if process is None:
        return None
    from .datacheck import REAPED  # noqa: PLC0415
    rc = REAPED.get(process.pid)
    if rc is None:
        rc = process.poll()
    if rc is None or rc >= 0 or -rc not in CRASH_SIGNALS:
        return None
    return -rc
