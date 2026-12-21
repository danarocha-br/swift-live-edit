"""`/swift-live-edit:uninstall` (spec 3.8; plan 4 step 3; decisions G4, G5).

Seven steps, each idempotent, so a resume starts again at step 1 and skips what is gone:
1. List the safety copies. Any → the answer (`delete`, `keep`) must come from the user through the skill; none → stop here,
   nothing deleted. The answer is never stored.
2. The stop sequence. The app won't close → stop here.
3. Restore InjectionNext's defaults from the backup (byte for byte; the backup is kept until step 6, G5 a). Delete the pinned
   InjectionNext (stopped by pid first).
4. Walk the ledger: everything it lists outside the plugin's two folders (tagged copies, DerivedData, `/tmp` files, build
   roots, `buildServer.json`), plus the ledger's own items under `tools/` and `worktrees/`. What no longer exists is skipped
   and reported.
5. Delete `state/` except the defaults backup; `apps/<id>/` outside `safety/`; the working copies (with their `Backups/`,
   G5 b) and `rmdir copies/`; last, on `delete`, each `safety/`. Then `rmdir` of the emptied parents.
6. Delete the defaults backup, then the ledger, then `rmdir` of `swift-live-edit/`. Anything unrecognised there is left and
   reported, and `swift-live-edit/` stays.
7. Show `claude plugin uninstall swift-live-edit`, and say what the defaults were restored to (G5 c).

Every deletion writes a `removed` ledger line first. Nothing outside the ledger's items and the plugin's own folders is ever
deleted (stop line 9). The InjectionNext defaults domain is a required argument (rule 21): tests pass a scratch domain.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from .ledger import Ledger
from .paths import Paths

ANSWERS = ("delete", "keep")
TOP_KNOWN = {"ledger.jsonl", "state", "apps", "tools", "worktrees", "InjectionNext"}


class Stop(Exception):
    """Uninstall stops here; `out` is the reply."""

    def __init__(self, out: dict):
        super().__init__(out.get("line") or out.get("error"))
        self.out = out


def size_of(p: Path) -> int:
    try:
        if p.is_symlink() or p.is_file():
            return p.lstat().st_size
    except OSError:
        return 0
    total = 0
    for dp, dns, fns in os.walk(p):
        for n in fns + [d for d in dns if os.path.islink(os.path.join(dp, d))]:
            try:
                total += os.lstat(os.path.join(dp, n)).st_size
            except OSError:
                pass
    return total


def human(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"


def within(p: Path, parent: Path) -> bool:
    try:
        return Path(os.path.abspath(p)).is_relative_to(os.path.abspath(parent))
    except ValueError:
        return False


class Uninstall:
    def __init__(self, paths: Paths, domain: str, stop_fn: Callable[[], dict], dry_run: bool = False,
                 pause_after: int | None = None):
        if not domain:
            raise ValueError("the InjectionNext defaults domain is required (rule 21)")
        self.paths = paths
        self.domain = domain
        self.stop_fn = stop_fn
        self.dry_run = dry_run
        self.pause_after = pause_after  # dev only: print the step and wait, so a test can SIGKILL here
        self.ledger = Ledger(paths)
        self.done: list[dict] = []  # {step, action, path, size}
        self.missing: list[str] = []
        self.left: list[str] = []

    # MARK: helpers

    def _entries(self) -> list[dict]:
        try:
            return list(self.ledger.entries())
        except (OSError, ValueError):
            return []

    def shared(self, p: Path) -> bool:
        """A folder Swift Live Edit may have recorded only because it was missing when a deeper folder was made (`make_dir` records
        every missing parent) but that others use too: the home folder and its ancestors, anything two levels or less under
        home (`~/Library/Developer`), `/tmp` itself, a git worktree or any folder holding one. Only ever `rmdir`'d."""
        a = Path(os.path.abspath(p))
        home = Path(os.path.abspath(self.paths.home))
        if a == home or home.is_relative_to(a) or a in (Path("/tmp"), Path("/private/tmp"), Path("/")):
            return True
        if a.is_relative_to(home) and len(a.relative_to(home).parts) <= 2:
            return True
        if a.is_dir() and not a.is_symlink():
            if (a / ".git").exists():
                return True
            try:
                return any((c / ".git").exists() for c in a.iterdir() if c.is_dir() and not c.is_symlink())
            except OSError:
                return True
        return False

    def remove(self, step: int, p: Path, why: str) -> None:
        """A `removed` ledger line first, then the item. A symlink is removed as a link, never followed. A shared folder is
        only `rmdir`'d, so nothing that is not Swift Live Edit's can go with it (stop line 9)."""
        if not (p.exists() or p.is_symlink()) or self.covered(p):
            return
        if not p.is_symlink() and p.is_dir() and self.shared(p):
            if self.empty_after(p):
                self.done.append({"step": step, "path": str(p), "size": 0, "why": why + " (empty, rmdir)"})
                if not self.dry_run:
                    if self.paths.ledger.exists():
                        self.ledger.record("removed", p, f"uninstall step {step}: rmdir of an empty shared folder")
                    self.rmdir(p)
            return
        size = size_of(p)
        self.done.append({"step": step, "path": str(p), "size": size, "why": why})
        if self.dry_run:
            return
        if self.paths.ledger.exists():
            self.ledger.record("removed", p, f"uninstall step {step}: {why}")
        if p.is_symlink() or not p.is_dir():
            p.unlink()
        else:
            shutil.rmtree(p)

    def covered(self, p: Path) -> bool:
        """Already listed, or inside a listed folder (a dry run leaves both in place, so it must not list them twice)."""
        return any(within(p, Path(d["path"])) for d in self.done)

    def empty_after(self, p: Path) -> bool:
        """`p` holds nothing once what is listed so far is gone."""
        try:
            return all(self.covered(c) for c in p.iterdir())
        except OSError:
            return False

    def rmdir(self, p: Path) -> bool:
        if self.dry_run:
            return True
        try:
            p.rmdir()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def pause(self, step: int) -> None:
        if self.pause_after == step and not self.dry_run:
            print(json.dumps({"paused": step}), flush=True)
            time.sleep(3600)

    # MARK: step 1

    def safety_copies(self) -> list[dict]:
        out = []
        apps = self.paths.root / "apps"
        if not apps.is_dir():
            return out
        for f in sorted(apps.glob("*/safety/*/*.sqlite")):
            if f.is_symlink():
                continue
            try:
                meta = json.loads(f.with_suffix(".json").read_text())
            except (OSError, ValueError):
                meta = {}
            out.append({"path": str(f), "clone": f.parts[-4], "source": meta.get("source") or f.parent.name,
                        "date": meta.get("madeAtLocal") or time.strftime("%F %T", time.localtime(f.stat().st_mtime)),
                        "size": f.stat().st_size, "sizeText": human(f.stat().st_size)})
        return out

    def step1(self, answer: str | None) -> list[dict]:
        found = self.safety_copies()
        if found and answer not in ANSWERS and not self.dry_run:
            raise Stop({"ok": False, "ask": True, "safety": found,
                        "line": "Nothing was deleted: the safety copies need your answer (Delete or Keep)."})
        return found

    # MARK: step 2

    def step2(self) -> dict:
        if self.dry_run:
            return {"dryRun": "would run the stop sequence"}
        out = self.stop_fn()
        if not out.get("ok"):
            out = {**out, "ok": False}
            if not out.get("ask"):
                out["line"] = (out.get("line") or "Swift Live Edit couldn't stop.") + " Uninstall stopped here; nothing was deleted."
            raise Stop(out)
        return out

    # MARK: step 3

    def restore_defaults(self) -> dict:
        backup = self.paths.injection_defaults_backup
        if not backup.exists():
            return {"defaults": "no backup: the domain was never touched"}
        raw = backup.read_bytes()
        if self.dry_run:
            return {"defaults": f"would restore `{self.domain}` from {backup.name}"}
        absent = raw.lstrip().startswith(b"{") and json.loads(raw).get("absent")
        if absent:
            r = subprocess.run(["/usr/bin/defaults", "delete", self.domain], capture_output=True, text=True)
            return {"defaults": "deleted (it didn't exist before Swift Live Edit)", "rc": r.returncode}
        # `import` merges into what is there, so the domain is emptied first: the result is the backup, byte for byte.
        subprocess.run(["/usr/bin/defaults", "delete", self.domain], capture_output=True, text=True)
        r = subprocess.run(["/usr/bin/defaults", "import", self.domain, str(backup)], capture_output=True, text=True)
        if r.returncode != 0:
            raise Stop({"ok": False, "line": f"I couldn't restore InjectionNext's settings: {r.stderr.strip()[:200]}. "
                                             "Uninstall stopped here; run it again."})
        return {"defaults": "restored from the backup"}

    def step3(self) -> dict:
        out = self.restore_defaults()
        from . import injection  # noqa: PLC0415
        if not self.dry_run:
            try:
                out["injectionStop"] = injection.stop(self.paths, app_running=False)
            except RuntimeError as e:
                raise Stop({"ok": False, "line": f"InjectionNext didn't stop ({e}). Uninstall stopped here."})
        for e in self._entries():
            if e["kind"] == "pin":  # the pinned tools (InjectionNext; a build server pin if one is ever listed)
                self.remove(3, Path(e["path"]), "pinned tool")
        self.remove(3, self.paths.injection_dir, "pinned InjectionNext")
        if self.paths.injection_dir.parent.is_dir() and self.empty_after(self.paths.injection_dir.parent):
            self.remove(3, self.paths.injection_dir.parent, "empty InjectionNext folder")
        return out

    # MARK: step 4

    def mine(self, p: Path) -> bool:
        """Under the plugin's own two folders: those are step 5's and 6's, except the ledger's items under `tools/` and
        `worktrees/` (the generator builds and per-worktree state)."""
        return within(p, self.paths.root) or within(p, self.paths.plugin_data)

    def step4(self) -> dict:
        entries = self._entries()
        # A path counts as removed only when its removal is its last line: a ref made again after Done is recorded again.
        last_kind: dict[str, str] = {}
        for e in entries:
            last_kind[e["path"]] = e["kind"]
        removed = {p for p, k in last_kind.items() if k == "removed"}
        seen: set[str] = set()
        for e in reversed(entries):
            if e["kind"] in ("removed", "defaults-backup", "pin") or e["path"] in seen:
                continue
            seen.add(e["path"])
            if e["kind"] == "git-ref":  # slice 6: the undo ref, removed by name with `git update-ref -d`, never a folder
                if e["path"] in removed:
                    continue
                from .undo import remove_ref  # noqa: PLC0415
                try:
                    r = remove_ref(e["path"], dry_run=True)
                except (OSError, subprocess.SubprocessError):
                    r = {"exists": False}
                if not r["exists"]:
                    self.missing.append(e["path"])
                    continue
                self.done.append({"step": 4, "path": e["path"], "size": 0, "why": e.get("note") or "git ref"})
                if not self.dry_run:
                    self.ledger.record("removed", e["path"], "uninstall step 4: undo ref")
                    remove_ref(e["path"])
                continue
            p = Path(e["path"])
            if self.mine(p) and not (within(p, self.paths.root / "tools") or within(p, self.paths.root / "worktrees")):
                continue
            if not (p.exists() or p.is_symlink()):
                if e["path"] not in removed and not any(within(p, Path(d["path"])) for d in self.done):
                    self.missing.append(e["path"])
                continue
            self.remove(4, p, e.get("note") or e["kind"])
        for parent in (self.paths.root / "tools" / "live-edit-gen", self.paths.root / "tools", self.paths.root / "worktrees"):
            if parent.is_dir() and self.empty_after(parent):
                self.remove(4, parent, "empty tool folder")
        return {"missing": list(self.missing)}

    # MARK: step 5

    def step5(self, answer: str | None) -> dict:
        state = self.paths.state
        if state.is_dir():
            for child in sorted(state.iterdir()):
                if child != self.paths.injection_defaults_backup:
                    self.remove(5, child, "helper state")
        apps = self.paths.root / "apps"
        if apps.is_dir():
            for app in sorted(apps.iterdir()):
                if not app.is_dir() or app.is_symlink():
                    continue
                for child in sorted(app.iterdir()):
                    if child.name != "safety":
                        self.remove(5, child, "per-clone record")
        copies = self.paths.copies
        if copies.is_dir() and not copies.is_symlink():
            for app in sorted(copies.iterdir()):
                self.remove(5, app, "working copies (remakeable), with their Backups/")
            if not self.rmdir(copies):
                self.left.append(str(copies))
            elif not self.dry_run:
                self.ledger.record("removed", copies, "uninstall step 5: rmdir copies/") if self.paths.ledger.exists() else None
        if answer == "delete" or self.dry_run:
            for safety in sorted(apps.glob("*/safety")) if apps.is_dir() else []:
                self.remove(5, safety, "safety copies (Delete)" if answer == "delete" else "safety copies (only on Delete)")
        for app in sorted(apps.iterdir()) if apps.is_dir() else []:
            if app.is_dir() and not any(app.iterdir()):
                self.rmdir(app)
        if apps.is_dir() and not any(apps.iterdir()):
            self.rmdir(apps)
        kept = sorted(str(s) for s in apps.glob("*/safety")) if answer == "keep" and apps.is_dir() else []
        return {"kept": kept}

    # MARK: step 6

    def step6(self) -> dict:
        state = self.paths.state
        self.remove(6, self.paths.injection_defaults_backup, "InjectionNext defaults backup (last, G5 a)")
        if state.is_dir() and not any(state.iterdir()):
            self.rmdir(state)
        root = self.paths.root
        unknown = []
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if child.name == "ledger.jsonl" or self.covered(child):
                    continue
                if child.name == "apps" and child.is_dir():
                    continue  # Keep: the safety copies and their parents stay
                if child.name in TOP_KNOWN and child.is_dir() and not child.is_symlink() and self.empty_after(child):
                    self.rmdir(child)  # emptied by the steps above (in a dry run, it would be)
                    continue
                unknown.append(str(child))
        if not self.dry_run and self.paths.ledger.exists():
            self.paths.ledger.unlink()
        self.done.append({"step": 6, "path": str(self.paths.ledger), "size": 0, "why": "the ledger (last)"})
        if root.is_dir() and not self.dry_run:
            self.rmdir(root)
        return {"unrecognised": unknown}

    # MARK: the whole run

    def run(self, answer: str | None) -> dict:
        answer = (answer or "").strip().lower() or None
        if answer is not None and answer not in ANSWERS:
            return {"ok": False, "error": f"the answer must be Delete or Keep, not {answer!r}"}
        out: dict = {"ok": True, "dryRun": self.dry_run, "steps": {}}
        try:
            out["steps"][1] = {"safety": self.step1(answer)}
            self.pause(1)
            out["steps"][2] = self.step2()
            self.pause(2)
            out["steps"][3] = self.step3()
            self.pause(3)
            out["steps"][4] = self.step4()
            self.pause(4)
            out["steps"][5] = self.step5(answer)
            self.pause(5)
            out["steps"][6] = self.step6()
            self.pause(6)
        except Stop as s:
            return {**s.out, "dryRun": self.dry_run, "done": self.done}
        out["done"] = self.done
        out["missing"] = self.missing
        out["left"] = self.left + out["steps"][6]["unrecognised"]
        out["kept"] = out["steps"][5]["kept"]
        out["line"] = self.closing(out)
        self.pause(7)
        return out

    def closing(self, out: dict) -> str:
        if self.dry_run:
            return f"Dry run: {len(self.done)} items would be deleted ({human(sum(d['size'] for d in self.done))}). Nothing was changed."
        parts = ["Swift Live Edit's files are removed."]
        if out["kept"]:
            parts.append("The safety copies were kept in " + ", ".join(f"`{k}`" for k in out["kept"]) + ".")
        if out["missing"]:
            parts.append(f"{len(out['missing'])} listed items were already gone: " + ", ".join(f"`{m}`" for m in out["missing"][:5])
                         + (" …" if len(out["missing"]) > 5 else "") + ".")
        if out["left"]:
            parts.append("Left in place, not made by Swift Live Edit: " + ", ".join(f"`{x}`" for x in out["left"]) + ".")
        parts.append(f"InjectionNext's settings are back to how they were before Swift Live Edit first set it up on this Mac, which "
                     f"may still hold values from earlier experiments; to clear them, run `defaults delete {self.domain}`.")
        parts.append("To finish, run `claude plugin uninstall swift-live-edit`.")
        return " ".join(parts)
