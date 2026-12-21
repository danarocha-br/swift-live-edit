"""The slice-1 subset of the closed list of reasons (spec section 8, 3b.2).

Each reason has an id, a kind and its panel sentence. Sentences marked `draft` are slice-1 wording the spec does not fix;
step 17 lists them.
"""
from __future__ import annotations

from dataclasses import dataclass

READ_ONLY = "Read-only because…"
STOPPED = "Stopped"
INFORMATION = "Information"
WAITING = "Waiting / held"


@dataclass(frozen=True)
class Reason:
    id: str
    kind: str
    sentence: str
    draft: bool = False


class Refusal(Exception):
    """A named refusal: setup stops, nothing is started, and the page shows the sentence."""

    def __init__(self, reason_id: str, sentence: str, kind: str = READ_ONLY, draft: bool = False,
                 extra: dict | None = None):
        super().__init__(sentence)
        self.reason = Reason(reason_id, kind, sentence, draft)
        self.extra = extra or {}

    @property
    def id(self) -> str:
        return self.reason.id

    @property
    def sentence(self) -> str:
        return self.reason.sentence

    def as_json(self) -> dict:
        r = self.reason
        out = {"id": r.id, "kind": r.kind, "sentence": r.sentence, "draft": r.draft}
        if self.extra:
            out["extra"] = self.extra
        return out


CONFIG_MISSING = "No config file for this app. Ask Claude to write one."
DATA_MISSING = (
    "No `data` section in `live-edit.json`. Say where this app keeps its data, or that it keeps none. Ask Claude to add it."
)
REDIRECT_MISSING = (
    "No `dataRedirect` entry in `entryPoints`, so I can't keep this run off your real data. Ask Claude to add it."
)
NONE_DECLARED = "This app says it keeps no data files."
# Slice 1's empty-data and `-seed` lines are gone with their modes (slice 3 decision F3: there is no never-copy mode).
REDIRECT_NOT_SET_LINE = "Data redirect not set: this build won't open a data file without the plugin."


def redirect_not_set(app: str) -> Refusal:
    return Refusal(
        "redirect-not-set",
        f"{app} stopped because its data redirect wasn't set, so it opened no data file. Run it again from here.",
        STOPPED,
    )


def real_file_open(app: str, path: str) -> Refusal:
    return Refusal(
        "real-file-open",
        f"Stopped: {app} opened a file in your real data folder (`{path}`). The redirect didn't take effect, so I stopped it "
        "at once. Your real data may have changed. Ask Claude to look at the `dataRedirect` entry.",
        STOPPED,
    )


# Slice 3: the copy reasons (spec 8.4, "Reasons added by the copy ticket"). Every one is a draft (decision F10).


def data_not_a_file(path: str) -> Refusal:
    return Refusal("data-not-a-file", f"`{path}` isn't a regular file I can copy.", READ_ONLY)


def data_not_sqlite(path: str) -> Refusal:
    return Refusal("data-not-sqlite", f"`{path}` isn't a database I can copy.", READ_ONLY)


def copy_unreadable(path: str, blocked_by_macos: bool = False) -> Refusal:
    """`blocked_by_macos`: the error was "operation not permitted" (EPERM), macOS's privacy protection refusing the read,
    not "permission denied" (EACCES), the file's own permissions (slice 10 strings, S10-39)."""
    if blocked_by_macos:
        return Refusal("copy-unreadable", f"macOS didn't let Swift Live Edit read `{path}`, so I couldn't make a copy. In System "
                       f"Settings › Privacy & Security, let the app you run Claude Code in read other apps' data (App "
                       f"Management or Full Disk Access), then run /swift-live-edit:run again.", READ_ONLY,
                       extra={"blockedByMacOS": True})
    return Refusal("copy-unreadable", f"I can't read `{path}`, so I couldn't make a copy.", READ_ONLY)


def copy_busy(app: str, tries: int) -> Refusal:
    return Refusal("copy-busy", f"{app}'s data was busy, so I couldn't make a copy. Your real data wasn't changed.",
                   READ_ONLY, extra={"tries": tries})


def copy_too_slow(app: str, after_s: float) -> Refusal:
    return Refusal("copy-too-slow", "The copy took longer than 30 seconds, so I stopped it. Your real data wasn't changed. "
                   f"Quit {app} and try again.", READ_ONLY, extra={"afterS": after_s})


def copy_check_failed(app: str, detail: str, tries: int) -> Refusal:
    return Refusal("copy-check-failed", "The copy didn't pass its check, so I didn't use it. Your real data wasn't changed.",
                   READ_ONLY, extra={"detail": detail[:300], "tries": tries})


def copy_no_space(need: str, have: str, need_b: int, have_b: int) -> Refusal:
    return Refusal("copy-no-space", f"There isn't enough free space for a copy: it needs about {need}, and {have} is free.",
                   READ_ONLY, extra={"needBytes": need_b, "freeBytes": have_b})


def copy_large(size: str, time_s: str, size_b: int) -> Refusal:
    return Refusal("copy-large", f"Your data file is {size}, and a copy takes about {time_s}. Copy it?", WAITING,
                   extra={"sizeBytes": size_b, "buttons": ["Copy", "Cancel"]})


COPY_IN_PROGRESS = "Making a copy of your data…"
LOCK_NOT_DECLARED = ("This app declares no lock file, so I can't tell whether it's open. The copy is checked, but this is a "
                     "best effort.")


# Slice 3: copy mode's lines (spec 3b.3, 8.4, 8.5). Drafts (F10).
STARTING_ON_COPY = "Starting on a copy…"


def copy_not_confirmed(app: str) -> str:
    return f"{app} hasn't opened its data yet, so I can't say it's on the copy."


def copy_mode_line(made_hm: str) -> str:
    """`made_hm` is local time, `H:MM` (plan 3 section 9 item 12)."""
    return f"Running on a copy of your data. Your real data isn't changed. Copy made {made_hm}."


def shared_line(names: list[str]) -> str:
    return "Shared with your real app: " + ", ".join(names) + "."


def no_data_file(path: str) -> str:
    return f"No data file found at `{path}`. Running with no data."


def copy_failed_first_run(refusal: Refusal) -> dict:
    """A first Run whose copy fails launches nothing (rule 16): the reason by name, and `Try again`."""
    return {**refusal.as_json(), "buttons": ["Try again"]}


def copy_kept_old(reason_sentence: str, made_hm: str, reason_id: str, detail: str | None = None) -> Refusal:
    """Information, not a stop: the app stays on its copy (spec 8.4). `detail` is for Claude, not the sentence."""
    return Refusal("copy-kept-old", f"Refresh failed: {reason_sentence} You're still on the copy made at {made_hm}.", INFORMATION,
                   extra={"reason": reason_id, **({"detail": detail} if detail else {})})


# F8: Rebuild and `Refresh copy` while a turn is open or closing. Draft.
TURN_BUSY = "Claude is working. Rebuild after it finishes."
# Slice 10 step 14: setup's step 2 no longer forces an app that won't close; it stops and the user decides (G12, as `stop`).
APP_DIDNT_CLOSE = "{app} didn't close, so Swift Live Edit couldn't start it again. Close it yourself, then try again."
APP_DIDNT_CLOSE_QUESTION = "{app} didn't close. Force it closed? Anything it hasn't saved is lost."  # Claude asks it in chat
# Slice 10 step 14: `bin/swift-live-edit` never sends start, rebuild or ticket to an older helper. S10-84, kept (20 Dec).
HELPER_OUTDATED = "An older Swift Live Edit, from before the update, is still running. Run /swift-live-edit:stop, then try again."


def location_changed(a: str, b: str) -> str:
    """Waiting / held (spec 8.4): `<A>` and `<B>` are `folder/file` as declared."""
    return (f"The data location changed on this branch: `{a}` → `{b}`. Rebuild will make a copy of `{b}`. "
            f"The copy of `{a}` is kept.")


# Slice 3 step 8: real-data mode (spec 8.4, 8.5). Drafts (F10).
DATA_CODE_UNKNOWN = "I couldn't tell which files are this app's data code."


def installed_app_open(app: str) -> Refusal:
    return Refusal("installed-app-open", f"{app} is already open. Quit it to use real data.", WAITING)


def data_held_by_other(process: str, file: str) -> Refusal:
    return Refusal("data-held-by-other", f"`{process}` has `{file}` open. Quit it to use real data.", WAITING,
                   extra={"process": process})


def safety_copy_failed(detail: str) -> Refusal:
    return Refusal("safety-copy-failed", "The safety copy didn't pass its check, so real data wasn't turned on. "
                   "You're still on the copy.", READ_ONLY, extra={"detail": str(detail)[:300]})


def cloud_store(app: str, stores: list[str]) -> Refusal:
    return Refusal("cloud-store", f"{app} syncs its data with iCloud, so a copy can't protect it.", WAITING,
                   extra={"stores": stores, "buttons": ["Cancel", "Start anyway"]})


def real_data_banner(app: str, made_hm: str) -> str:
    return f"Running on your real data. Changes are saved to {app}'s real database. Safety copy made and checked {made_hm}."


def real_data_not_recorded(app: str, detail: str) -> Refusal:
    """S10-90: the record that an app is on real data couldn't be written, so it isn't started there."""
    return Refusal("real-data-not-recorded",
                   f"Swift Live Edit couldn't save its record of the real-data run, so it didn't start {app} on your real data. "
                   f"Check that your disk isn't full, then try again.", STOPPED, extra={"detail": detail})


def data_code_not_closed(file: str, app: str) -> str:
    """S10-91: a data-code change should end the run, and the app is still up."""
    return (f"`{file}` is data code and it changed, but {app} didn't close, so it's still on your real data. Close it "
            f"yourself, and Swift Live Edit starts it again on a copy.")


def real_data_left_open(app: str) -> str:
    """S10-92: a restarted helper's quit didn't close the real-data app."""
    return (f"{app} didn't close when Swift Live Edit restarted, so it's still on your real data. Close it yourself; the next "
            f"run is on a copy.")


def real_data_not_applied(app: str) -> str:
    """S10-93: why a change stays in the files while an app that should have closed is still up."""
    return f"{app} is still on your real data, so nothing is applied to it until it closes"


def data_code_step_back(file: str) -> str:
    """Waiting / held (spec 8.5), with `Use real data again…`."""
    return f"Back on the copy. Claude is changing data code (`{file}`), so real data was switched off first."


def stepped_back_branch(files: list[str]) -> str:
    """Waiting / held (spec 8.4), with `Use real data again…`."""
    more = f" and {len(files) - 1} more" if len(files) > 1 else ""
    return ("Back on the copy. This branch changes the data location or data code "
            f"(`{files[0]}`{more}), so real data was switched off before the rebuild.")


# The closed list's five kinds (spec 8.1) and the kind of every data, redirect and copy reason the plugin can show (E10).
DIDNT_APPLY = "Didn't apply because…"
KINDS = (READ_ONLY, DIDNT_APPLY, WAITING, STOPPED, INFORMATION)
DATA_REASONS = {
    "config-missing": READ_ONLY, "data-missing": READ_ONLY, "data-bad-name": READ_ONLY, "data-bad-base": READ_ONLY,
    "data-not-a-file": READ_ONLY, "data-none-contradicted": READ_ONLY, "redirect-missing": READ_ONLY,
    "data-code-unknown": INFORMATION, "no-data-file": INFORMATION, "none-declared": INFORMATION,
    "location-changed": WAITING, "stepped-back-branch": WAITING,
    "redirect-anchor-changed": READ_ONLY, "redirect-uncovered": READ_ONLY, "redirect-uncovered-name": READ_ONLY,
    "redirect-not-set": STOPPED, "real-file-open": STOPPED, "starting-on-copy": INFORMATION,
    "copy-in-progress": INFORMATION, "copy-busy": READ_ONLY, "copy-too-slow": READ_ONLY, "copy-check-failed": READ_ONLY,
    "copy-no-space": READ_ONLY, "copy-unreadable": READ_ONLY, "copy-large": WAITING, "safety-copy-failed": READ_ONLY,
    "copy-kept-old": INFORMATION, "lock-not-declared": INFORMATION, "data-not-sqlite": READ_ONLY,
    "copy-not-confirmed": INFORMATION, "data-held-by-other": WAITING,
    "copy-mode": INFORMATION, "real-data-banner": INFORMATION, "installed-app-open": WAITING,
    "data-code-edit-step-back": WAITING, "cloud-store": WAITING,
    "real-data-not-recorded": STOPPED,  # No start on real data that the record doesn't hold (S10-90)
    "data-code-not-closed": WAITING, "real-data-left-open": WAITING,  # (S10-91 and S10-92)
    "real-data-not-applied": WAITING,  # (S10-93)
    "turn-busy": INFORMATION,  # F8's line beside the disabled buttons (draft; 14.4 row 76)
    "copy-not-own": INFORMATION,  # plan 10 step 7: the copy held another app's data (S10, final)
    "private-home-outside": READ_ONLY,  # plan 10 step 7b: the private home would be outside the user's home (S10, final)
    "models-unreadable": READ_ONLY,  # plan 10 step 7b: the app's models couldn't be read for the store check (S10, final)
    "window-not-open": STOPPED,  # plan 10 step 7b: the app's window never opened (S10, final)
}


# Plan 10 step 11: a start refused with one of these has a config that no longer matches the code, so `/swift-live-edit:run` offers
# to repair it (never by itself: the same yes as the first write, rule 59).
REPAIRABLE = frozenset({
    "anchor-changed", "redirect-anchor-changed",  # a line an entry quotes isn't there
    "window-not-found", "several-windows", "no-window",  # the window moved
    "data-none-contradicted", "scheme-ambiguous", "scheme-missing", "project-ambiguous", "project-missing",
    "project-several-apps", "copy-extra-missing",
})


def mark_repair(reply: dict) -> dict:
    """`swift-live-edit start`'s answer, marked for the skill: `repair` when the config no longer matches, and `noDataFile` when
    the file the config names isn't there, so the app started with no data or with the copy made before (which no refusal
    says)."""
    if not reply.get("ok"):
        if ((reply.get("refusal") or {}).get("id") or reply.get("id")) in REPAIRABLE:
            reply["repair"] = True
        return reply
    for step in reply.get("steps") or []:
        if step.get("step") == "copy data":
            gone = step.get("missing") if step.get("mode") == "no-file" else step.get("sourceGone")
            if gone:
                reply["noDataFile"] = gone
    return reply


# Plan 5 step 9 (H2, H7, G9): drafts.
def real_data_container(app: str) -> str:
    return (f"Real data isn't offered for {app}: it keeps its settings in its container, and the copy can't read them, so "
            f"it could change your data with default settings.")


# Plan 10 step 7 (7b): final, as the user answered step 8's strings round (S10-34 to S10-36, S10-38).
def private_home_outside(folder: str, home: str) -> Refusal:
    """The private home would be outside the user's home folder, where InjectionNext refuses the app's connection."""
    return Refusal("private-home-outside", f"I can't run this app on a private home folder at `{folder}`: InjectionNext "
                   f"only connects to an app whose home folder is inside yours (`{home}`), and Claude Code keeps "
                   f"Swift Live Edit's data outside it. Ask Claude why Claude Code's plugin data folder is outside your home "
                   f"folder.")


def models_unreadable(app: str, source: str, what: str, refresh: bool = False) -> Refusal:
    """The app's models couldn't be read, so a copy of the shared `default.store` can't be checked (fails closed). For
    `Refresh copy` the new copy isn't used (the caller wraps it in `copy_kept_old`)."""
    if refresh:
        return Refusal("models-unreadable", f"I couldn't read {app}'s models from its code ({what}) to check `{source}`, "
                       f"so I didn't use the new copy.", extra={"what": what})
    return Refusal("models-unreadable", f"I couldn't read {app}'s models from its code ({what}), so I can't tell whether "
                   f"`{source}` is {app}'s data, and I didn't start it. Run /swift-live-edit:run again; if it happens again, ask "
                   f"Claude to look at the helper's log.", extra={"what": what})


def window_not_open(app: str, window: str | None, seconds: int) -> Refusal:
    """The app started, but its window never opened."""
    which = f"its window (`{window}`)" if window else "its window"
    return Refusal("window-not-open", f"{app} started, but {which} didn't open within {seconds} seconds. Open it from the "
                   f"Dock or its menu bar item and run /swift-live-edit:run again.", STOPPED)


# Plan 10 step 7 (built as 7a): final, as the user answered step 8's strings round (S10-29 to S10-33, S10-37).
def real_data_home(app: str) -> str:
    """Plan 10 step 7 (§8 row 3): an app on the private home folder isn't offered real data in this version."""
    return (f"Real data isn't offered for {app}: it runs in a private home folder of its own, so its data can't be "
            f"reached from this run. Your real data isn't touched.")


def not_own_store(app: str, source: str, verdict: dict, refresh: bool = False) -> str:
    """Plan 10 step 7: the copy held data that isn't the app's (`ownmodels.check`), so it was thrown away and the app starts
    with no data; or, for `Refresh copy`, the new copy isn't used and the app stays on its old one (`copy_kept_old`)."""
    why = verdict.get("why")
    tail = ("so I didn't use the new copy. Your files aren't changed." if refresh
            else f"so {app} starts with no data. Your files aren't changed.")
    if why == "foreign-models":
        names = ", ".join(verdict.get("foreign") or [])
        return (f"`{source}` holds another app's data too ({names}), {tail} Unsandboxed apps that give SwiftData no store "
                f"name all share that file.")
    if why == "columns-differ":  # the tables and columns aren't names the user wrote: `not_own_detail`, for Claude (S10-31)
        return f"`{source}` doesn't match {app}'s models, {tail} It may be another app's data, or an older version of {app}'s."
    if why == "no-app-models":
        return f"I found no SwiftData or Core Data model in {app}'s code to check `{source}` against, {tail}"
    return f"`{source}` isn't a SwiftData or Core Data store, {tail}"


def not_own_detail(app: str, verdict: dict) -> str | None:
    """For Claude, not the sentence: which of the store's tables and columns don't match the app's models, as the store
    names them (`ZNOTE: ZPINNED missing; ZCOLOUR not in Ordinary's code`). None for the other reasons."""
    if verdict.get("why") != "columns-differ":
        return None
    out = []
    for table, diff in (verdict.get("tables") or {}).items():
        parts = [f"{', '.join(diff.get('missing') or [])} missing" if diff.get("missing") else "",
                 f"{', '.join(diff.get('extra') or [])} not in {app}'s code" if diff.get("extra") else ""]
        out.append(f"{table}: {'; '.join(x for x in parts if x) or diff.get('table', '')}")
    return " | ".join(out) or None


def default_settings(app: str) -> str:
    return f"Runs with {app}'s default settings."


def other_window(window: str) -> str:
    return f"Only `{window}` can be inspected in this version."


CANT_COUNT_PLACES = "Can't count places in code: the build server isn't working"
