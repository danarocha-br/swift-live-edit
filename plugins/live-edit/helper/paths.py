"""Every path the plugin uses, in one place (spec 2.10, 3.7; plan section 5.2).

No other module builds a path by hand. `Paths` is built from two roots so tests
can point it at a scratch folder:

- `home`: the user's home folder (default `Path.home()`).
- `plugin_data`: `${CLAUDE_PLUGIN_DATA}`, which reaches the helper only through
  the skill text that starts it (it is not exported to `bin` executables).
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

# The InjectionNext pin (spec 3.6). Kept here because it names a folder.
INJECTION_PIN = "2.0.2RC6"

# Unix domain socket paths are limited to 104 bytes on macOS (sun_path, NUL included).
SOCKET_PATH_LIMIT = 104


def worktree_id(worktree: Path) -> str:
    """First 12 hex digits of the sha256 of the worktree's real path."""
    real = os.path.realpath(worktree)
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:12]


def clone_id(worktree: Path) -> str:
    """First 12 hex digits of the sha256 of the real path of the clone's shared git folder (as the gate command, 3b.1), so
    every worktree of one clone shares it and two clones don't."""
    import subprocess
    r = subprocess.run(["/usr/bin/git", "-C", os.fspath(worktree), "rev-parse", "--path-format=absolute",
                        "--git-common-dir"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise ValueError(f"{worktree} is not in a git clone")
    real = os.path.realpath(r.stdout.strip())
    return hashlib.sha256(real.encode("utf-8")).hexdigest()[:12]


def source_key(base: str, folder: str, file: str) -> str:
    """First 12 hex digits of the sha256 of `base/folder/file` as declared (plan 3 section 2)."""
    return hashlib.sha256(f"{base}/{folder}/{file}".encode("utf-8")).hexdigest()[:12]


def app_id(name: str) -> str:
    """A folder-safe id for an app, taken from its config name."""
    safe = "".join(c if (c.isalnum() or c in "-_.") else "-" for c in name).strip(".-")
    if not safe:
        raise ValueError(f"app name {name!r} gives an empty id")
    return safe


@dataclass(frozen=True)
class Paths:
    home: Path
    plugin_data: Path
    # The home the *app* keeps its data under (spec 3b.2: `~/Library/Application Support/<folder>`). Always `home` in the
    # product. A test may keep the plugin's own state in a scratch home while a stand-in app, which can't be pointed at
    # another home (its `URL.applicationSupportDirectory` ignores `$HOME`, measured in slice 3 step 3), keeps its scratch-
    # named data under the real one.
    data_home: Path | None = None

    @property
    def app_home(self) -> Path:
        return self.data_home or self.home

    @classmethod
    def default(cls, plugin_data: str | os.PathLike[str]) -> "Paths":
        # Dev only (slice 3 step 13): with LIVE_EDIT_DEV=1, LIVE_EDIT_DEV_HOME gives the plugin a scratch home for its own
        # state (the pin, the ledger, the safety folder) while the CLI keeps its own home and login. It can't reach the
        # reload route: InjectionNext watches the real ~/Library/Developer, so use the real Swift Live Edit home for any check
        # that reloads (slice 6 finding 1, accepted in slice 9).
        if os.environ.get("LIVE_EDIT_DEV") == "1" and os.environ.get("LIVE_EDIT_DEV_HOME"):
            return cls(home=Path(os.environ["LIVE_EDIT_DEV_HOME"]), plugin_data=Path(plugin_data))
        return cls(home=Path.home(), plugin_data=Path(plugin_data))

    # Per-user root: survives plugin update and uninstall (spec 2.10).
    @property
    def root(self) -> Path:
        return self.home / "Library" / "Application Support" / "swift-live-edit"

    @property
    def ledger(self) -> Path:
        return self.root / "ledger.jsonl"

    @property
    def state(self) -> Path:
        return self.root / "state"

    @property
    def run_dir(self) -> Path:
        return self.state / "run"

    @property
    def ctl_sock(self) -> Path:
        return self.run_dir / "ctl.sock"

    @property
    def app_sock(self) -> Path:
        return self.run_dir / "app.sock"

    @property
    def helper_lock(self) -> Path:
        return self.run_dir / "helper.lock"

    @property
    def helper_state(self) -> Path:
        return self.state / "helper.json"

    @property
    def turns_log(self) -> Path:
        """Slice 2: one line per hook and turn event. Never a token, never more than 80 characters of a request."""
        return self.state / "turns.jsonl"

    @property
    def images(self) -> Path:
        """Slice 2: before- and after-images, one folder per run id (0700)."""
        return self.state / "images"

    @property
    def trust_record(self) -> Path:
        return self.state / "trust.json"

    @property
    def injection_defaults_backup(self) -> Path:
        return self.state / "InjectionNext-defaults-backup.plist"

    @property
    def injection_dir(self) -> Path:
        return self.root / "InjectionNext" / INJECTION_PIN

    def generator_dir(self, plugin_version: str) -> Path:
        return self.root / "tools" / "live-edit-gen" / plugin_version

    # Per worktree, outside the repo.
    def worktree_dir(self, worktree: Path) -> Path:
        return self.root / "worktrees" / worktree_id(worktree)

    def dev_dir(self, worktree: Path) -> Path:
        """`~/Library/Developer/swift-live-edit/<wt-id>/`: the tagged copy, DerivedData and the command log. No space may appear in
        these paths: InjectionNext's log scan and the compile commands break on one (measured, plan step 7)."""
        return self.home / "Library" / "Developer" / "swift-live-edit" / worktree_id(worktree)

    def copy_dir(self, worktree: Path) -> Path:
        return self.dev_dir(worktree) / "copy"

    def facts_cache(self, worktree: Path) -> Path:
        """Xcode's answer about the clone's project (`buildsettings.Cache`)."""
        return self.worktree_dir(worktree) / "project-facts.json"

    def gen_state_dir(self, worktree: Path) -> Path:
        return self.worktree_dir(worktree) / "gen"

    def commands_dir(self, worktree: Path) -> Path:
        return self.worktree_dir(worktree) / "cmds"

    def command_logs(self, worktree: Path) -> Path:
        """The one build log the helper writes for InjectionNext. It must sit under ~/Library/Developer: InjectionNext's
        file watcher only looks there and in the project, so a log anywhere else is never seen (measured, plan step 7)."""
        return self.dev_dir(worktree) / "Commands" / "Logs" / "Build"

    def derived_data(self, worktree: Path) -> Path:
        return self.dev_dir(worktree) / "DerivedData"

    # In ${CLAUDE_PLUGIN_DATA}: copies that can be remade (spec 2.10).
    @property
    def copies(self) -> Path:
        return self.plugin_data / "copies"

    # Slice 3: the working copies, one per app and source (3b.3, plan 3 section 2).
    def copies_app(self, app: str) -> Path:
        return self.copies / app_id(app)

    def copies_for(self, app: str, key: str) -> Path:
        """The working copy folder: `<file>`, the app's own lock, `-wal`, `-shm`, `Backups/` and `copy.json`."""
        return self.copies_app(app) / key

    def partial_for(self, app: str, key: str, stamp: str) -> Path:
        """A copy being made: a folder, so side files keep their names for recovery (plan 3 section 9 item 8)."""
        return self.copies_app(app) / f".partial-{key}-{stamp}"

    def none_for(self, app: str, key: str) -> Path:
        """The empty folder a missing source launches on (14.4 rows 55, 75)."""
        return self.copies_app(app) / f"{key}-none"

    # Slice 3: per clone, in the per-user root (survives plugin update and uninstall). `apps_root` holds every clone's
    # folder; the `.partial` sweep walks it for safety partials (3b.3).
    @property
    def apps_root(self) -> Path:
        return self.root / "apps"

    def apps_dir(self, clone: str) -> Path:
        return self.apps_root / clone

    def safety_root(self, clone: str) -> Path:
        return self.apps_dir(clone) / "safety"

    def safety_for(self, clone: str, key: str) -> Path:
        return self.safety_root(clone) / key

    def real_data_record(self, clone: str) -> Path:
        """Exists only during a real-data run (14.4 row 3)."""
        return self.apps_dir(clone) / "real-data.json"

    def cloud_record(self, clone: str) -> Path:
        return self.apps_dir(clone) / "cloud.json"
