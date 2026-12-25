"""A file saved while a Rebuild runs (slice 11's gate, 22 Dec 2026). The Rebuild builds the tree as it was when its copy was
made, about half a second in; the rest (18-21 s on the sample app) is the build and the launch. A save before the copy is in
the build. A save after it is in neither the build nor, before this fix, the apply queue: no row, no notice, and the file's new
stored property reached the app with the next change that reloaded it (EXC_BAD_ACCESS).

The setup here is the real one (`Helper.run_setup`, `setup.setup`, `setup.generate`) around a scratch app; the build, the launch
and InjectionNext are stand-ins, and no app is started.

Also a file saved before the copy that Claude's open turn holds (`HeldInClaudesTurn`): built, and still to be a Changes step."""

import functools
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.landing_support import (CAPTURER, DECL, DECL_LINE, GEN, HAVE_SWIFT, READER_A, READER_B, SOURCES, VIEW,
                                          VIEW_AT, Rig, ensure_gen)
from helper import daemon, edits as edits_mod, landing as landing_mod, review as review_mod, setup as setup_mod
from helper.landing import Change

STATE = SOURCES[VIEW].replace("struct V: View {\n", "struct V: View {\n    @State private var open = false\n")
BODY = SOURCES[VIEW].replace(".padding(8)", ".padding(20)")
BOTH = STATE.replace(".padding(8)", ".padding(20)")
READER_STATE = SOURCES[READER_A].replace("struct A: View {\n", "struct A: View {\n    @State private var open = false\n")
APP = "import SwiftUI\n\n@main\nstruct TheApp: App {\n    var body: some Scene { WindowGroup { V() } }\n}\n"
LAYOUT = "a new stored property"
OPTIONS = {"tagInclude": ["Sources/**"], "appModule": "App", "runtimeAppFolder": "Sources"}
swift = unittest.skipUnless(HAVE_SWIFT, "needs the Swift toolchain (the real generator's copy and route classifier)")


def request() -> dict:
    return {"receivedAt": round(time.time() * 1000, 1)}


def setUpModule():
    if HAVE_SWIFT:
        ensure_gen()


class Base(unittest.TestCase):
    real_generator = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.rig = Rig(Path(tmp.name))
        self.e, self.h, self.routes = self.rig.e, self.rig.h, self.rig.e.routes
        self.saves: dict[str, list] = {}  # when -> [(rel, text or None to delete)]
        self.stale: list[str] = []
        self.while_copying: list[str] = []  # VIEW's texts, saved one per copy, after the tree was read and before it is copied
        self.build_fails = False
        ctx = self.rig.ctx
        ctx.gen_state.mkdir()
        ctx.wt.mkdir()
        (ctx.gen_state / "options.json").write_text(json.dumps(OPTIONS))
        ctx.paths, ctx.derived_data = self.rig.paths, self.rig.root / "dd"
        ctx.config.scheme, ctx.config.copy_extra = None, []
        ctx.facts = SimpleNamespace(app_name="App", app_module="App", classic=False, target_name=None)
        ctx.commands.merge = lambda log, label: {}
        app = {"pid": 4242, "log": str(self.rig.inject.log), "watch": None, "data": {"mode": "none"}, "appName": "App"}

        def build(ctx, label, clean):
            self.save("relink" if label.endswith("-relink") else "build")
            if self.build_fails:
                raise RuntimeError("the build failed")
            return {"log": "/nowhere"}

        for obj, name, value in (
            (daemon.appctl, "running", lambda paths: None),
            (daemon.setup_mod, "setup", functools.partial(setup_mod.setup, with_injection=False)),
            (setup_mod, "read_config", lambda paths, wt: ctx),
            (setup_mod, "stale_reasons", lambda ctx: self.stale),
            (setup_mod, "ensure_folders", lambda ctx, ledger: self.save("before the copy")),
            (setup_mod, "current_branch", lambda wt: "main"),
            (setup_mod, "copy_data", lambda *a: {"mode": "none"}),
            (setup_mod, "stop_app", lambda *a: self.save("after the copy")),
            (setup_mod, "end_real_data", lambda *a: {}),
            (setup_mod, "do_build", build),
            (setup_mod.build, "unhide", lambda dd: {}),
            (setup_mod.build, "ensure_generator", lambda paths, ledger=None: GEN),
            (setup_mod.envkeys, "keys_for", lambda **k: []),
            (setup_mod.config, "gen_options", lambda *a: OPTIONS),
            (setup_mod, "launch", lambda *a, **k: app),
            (setup_mod, "wait_window", lambda *a: self.save("at the window")),
        ):
            p = mock.patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        if self.real_generator:
            (self.rig.wt / "Sources/App.swift").write_text(APP)
            self.rig.landing.classify = landing_mod.RouteClassifier(self.e)
            self.addCleanup(self.routes.router.stop)
        else:
            p = mock.patch.object(setup_mod, "run_pass", self.copy_pass)
            p.start()
            self.addCleanup(p.stop)
            self.routes.router.warm = lambda ctx: None
        self.h.on_new_build = self.routes.after_new_build  # as `routes.install` and `edits.install` do
        self.h.on_copy = getattr(self.e, "tree_before_copy", None)
        self.e.ensure_index(ctx).start = lambda: None  # no index thread writing in the scratch folder
        self.e.look(ctx)  # the helper's first look: the tree as the running app has it

    def copy_pass(self, gen, verb, argv, failed):
        """`all` as a plain copy, for the tests that need no Swift toolchain."""
        if verb == "all":
            if self.while_copying:
                (self.rig.wt / VIEW).write_text(self.while_copying.pop(0))
            for p in (self.rig.wt / "Sources").glob("*.swift"):
                (self.rig.copy / "Sources" / p.name).write_text(p.read_text())
        return {}

    def save(self, when: str) -> dict:
        for rel, text in self.saves.get(when, []):
            p = self.rig.wt / rel
            if text is None:
                p.unlink()
            else:
                p.write_text(text)
        return {}

    def page_rebuild(self) -> None:
        self.assertTrue(self.routes.rebuild({})["ok"])
        end = time.time() + 30
        while self.routes.rebuilding and time.time() < end:
            time.sleep(0.01)
        self.assertIsNone(self.routes.rebuilding)

    def cli_rebuild(self) -> None:
        self.h.run_setup_holding_copy(self.rig.wt, rebuild=True)

    def stale_start(self) -> None:
        self.stale = ["branch"]
        self.h.run_setup_holding_copy(self.rig.wt)

    def for_each_caller(self, check) -> None:
        """Each caller of `after_new_build`: the page's Rebuild, `swift-live-edit rebuild`, a stale `start`."""
        for name in ("page_rebuild", "cli_rebuild", "stale_start"):
            with self.subTest(caller=name):
                check(getattr(self, name))
            self.doCleanups()
            self.setUp()

    def wait_for_the_worker(self) -> None:
        """Until the queue's worker has taken a batch."""
        end = time.time() + 5
        while not self.e.queue.busy and time.time() < end:
            time.sleep(0.01)
        self.assertIsNotNone(self.e.queue.busy)

    def look(self) -> int:
        """The watcher's next look, and the queue's worker done with what it found."""
        n = self.e.look(self.rig.ctx)
        end = time.time() + 20
        q = self.e.queue
        while (q.files or q.busy) and time.time() < end:
            time.sleep(0.01)
        self.assertFalse(q.files or q.busy, "the queue never settled")
        return n

    def asked_about(self) -> list[dict]:
        """The files the route is asked about from here on."""
        seen, classify = [], self.rig.landing.classify
        self.rig.landing.classify = lambda ctx, files: seen.extend(files) or classify(ctx, files)
        return seen

    def route_layout_changes(self) -> list[dict]:
        """The stand-in route answers as the real one: a new stored property needs a Rebuild. Returns the files it is asked
        about."""
        asked: list[dict] = []

        def classify(ctx, files):
            asked.extend(files)
            layout = [f["rel"] for f in files if "@State" in (f["new"] or "") and "@State" not in (f["old"] or "")]
            answer = self.rig.route(ctx, files)
            return {**answer, "route": "rebuild", "reason": LAYOUT, "files": [
                {"rel": r, "route": "rebuild", "findings": [{"route": "rebuild", "reason": LAYOUT}]} for r in layout]
            } if layout else answer
        self.rig.landing.classify = classify
        return asked

    def batches(self) -> list[dict]:
        return [r for r in self.rig.rows_since(0) if r.get("by") == "file change"]


class SavedDuringARebuild(Base):
    def test_a_save_after_the_copy_is_seen_once_the_app_is_back(self):
        def check(rebuild):
            self.saves = {when: [(VIEW, BODY)]}
            rebuild()
            self.assertEqual(self.look(), 1, when)
            self.assertEqual(self.rig.reloads(), [VIEW])
            self.assertEqual([r["result"] for r in self.batches()], ["injected"])
            self.assertEqual(self.look(), 0)
        for when in ("after the copy", "build", "relink", "at the window"):
            self.for_each_caller(check)

    def test_a_save_before_the_copy_is_built(self):
        def check(rebuild):
            self.saves = {"before the copy": [(VIEW, STATE)]}
            rebuild()
            self.assertEqual((self.rig.copy / VIEW).read_text(), STATE)
            self.assertEqual(self.look(), 0)
            self.assertEqual(self.batches(), [])
            self.assertEqual(self.routes.needs_rebuild, {})
        self.for_each_caller(check)

    def test_a_save_while_the_copy_is_made_is_built(self):
        """The tree was read already, so the copy is made again: what was read is what is built."""
        def check(rebuild):
            self.while_copying = [STATE]
            rebuild()
            self.assertEqual((self.rig.copy / VIEW).read_text(), STATE)
            self.assertEqual(self.look(), 0)
            self.assertEqual(self.routes.needs_rebuild, {})
        self.for_each_caller(check)

    def test_a_file_saved_during_every_copy_is_seen(self):
        self.while_copying = [BODY + f"// {n}\n" for n in range(20)]
        self.page_rebuild()
        self.assertEqual(20 - len(self.while_copying), setup_mod.COPY_TRIES)  # it doesn't go on for ever
        self.assertEqual(self.look(), 1)

    def test_a_turns_batch_that_waited_out_the_rebuild_still_gets_its_changes_step(self):
        q, steps = self.e.queue, []
        q.after_files = lambda entries, row: steps.append([f["rel"] for f in entries])

        def released(ctx, ledger):
            old, new = self.rig.write(VIEW, BODY)
            self.e.mtimes[VIEW] = os.stat(self.rig.wt / VIEW).st_mtime_ns  # the watcher saw it in the turn
            q.held[VIEW] = {"rel": VIEW, "old": old, "new": new, "at": time.time(), "lastAt": time.time()}
            q.release("Interrupted")
            self.wait_for_the_worker()
        with mock.patch.object(setup_mod, "ensure_folders", released):
            self.page_rebuild()
        self.look()
        self.assertEqual(steps, [[VIEW]])

    def test_a_batch_that_waited_out_the_rebuild_does_not_land_after_it(self):
        """Saved and seen just before the Rebuild: the worker has taken the batch and waits for the copy's lock. The build has
        it. Landed afterwards, its reload would take the file as it is by then, with the route of the older save."""
        def check(rebuild):
            def saved_and_taken(ctx, ledger):
                self.rig.write(VIEW, BODY)
                self.e.look(self.rig.ctx)
                self.wait_for_the_worker()
            with mock.patch.object(setup_mod, "ensure_folders", saved_and_taken):
                self.saves = {"build": [(VIEW, STATE)]}
                rebuild()
            seen = self.asked_about()
            self.assertEqual(self.look(), 1)
            self.assertEqual([(f["old"], f["new"]) for f in seen], [(BODY, STATE)])
            self.assertEqual(len(self.batches()), 1)
        self.for_each_caller(check)

    def test_two_saves_of_a_file_the_old_side_is_the_built_one(self):
        self.saves = {"before the copy": [(VIEW, STATE)], "build": [(VIEW, BODY)]}
        seen = self.asked_about()
        self.page_rebuild()
        self.look()
        self.assertEqual([(f["rel"], f["old"], f["new"]) for f in seen], [(VIEW, STATE, BODY)])

    def test_a_file_saved_with_the_text_that_was_built_is_no_change(self):
        self.saves = {"after the copy": [(VIEW, STATE)], "build": [(VIEW, SOURCES[VIEW])]}
        self.page_rebuild()
        self.assertEqual(self.look(), 0)

    def test_a_file_added_or_removed_after_the_copy_is_seen(self):
        new = "Sources/New.swift"
        self.saves = {"build": [(new, "import SwiftUI\n"), (READER_B, None)]}
        self.page_rebuild()
        self.assertEqual(self.look(), 2)  # at once, not at the next listing up to 30 s later
        self.assertEqual(sorted(self.batches()[0]["files"]), [new, READER_B])

    def test_the_review_reads_the_tree_again_after_a_rebuild(self):
        """It clears the steps of a file put back while nothing watched, also when the known tree is the copied one."""
        read = []
        self.e.h.review = SimpleNamespace(reread=lambda: read.append(1))
        self.page_rebuild()
        self.assertEqual(read, [1])

    def test_a_build_that_fails_leaves_every_save_unseen_yet(self):
        """The app never got the new build, so what it has is still the tree before the Rebuild."""
        self.build_fails = True
        self.saves = {"before the copy": [(VIEW, STATE)], "after the copy": [(READER_A, READER_STATE)]}
        self.page_rebuild()
        self.assertEqual(self.e.known[VIEW], SOURCES[VIEW])
        self.assertEqual(self.look(), 2)

    def test_a_failed_builds_copy_is_not_what_a_later_build_has(self):
        self.build_fails = True
        self.page_rebuild()
        self.build_fails = False
        self.saves = {"before the copy": [(VIEW, STATE)]}
        self.page_rebuild()
        self.assertEqual(self.look(), 0)

    def test_a_tree_that_cannot_be_read_does_not_fail_the_setup(self):
        self.h.on_copy = mock.Mock(side_effect=OSError("too many open files"))
        self.page_rebuild()
        self.assertTrue(self.routes.last_rebuild["ok"])
        self.assertEqual(self.look(), 0)  # as before the fix: the tree as it is now

    def test_a_save_between_the_time_and_the_text_is_seen(self):
        """The file's time is read before its text: a save in between leaves an old time, so the next look finds it."""
        read = Path.read_text
        saved = []

        def read_text(p, *a, **k):
            text = read(p, *a, **k)
            if p == self.rig.wt / VIEW and not saved:
                saved.append(p.write_text(BODY))
            return text
        with mock.patch.object(Path, "read_text", read_text):
            self.e.reread_tree(self.rig.ctx)
        self.assertEqual(self.look(), 1)


class SavedDuringTheFirstBuildOfAWorktree(Base):
    """`swift-live-edit start` or `swift-live-edit rebuild` from chat on a worktree the watcher has not looked at: the helper's first, or
    one it switches to. The watcher waits until the built tree is taken as known (`TheMomentTheBuildIsTakenAsKnown`); a first
    look that gets in before it all the same reads the files as they are by then, saves included, and must not count."""

    def setUp(self):
        super().setUp()
        self.known_before(None)

    def known_before(self, root) -> None:
        self.e.known, self.e.mtimes, self.e.known_root = {}, {}, root
        self.e.listed_at = 0.0

    def for_each_first_build(self, check) -> None:
        for before in ("a first start", "a switch"):
            for name in ("cli_rebuild", "stale_start"):
                with self.subTest(before=before, caller=name):
                    self.known_before(None if before == "a first start" else self.rig.root / "Other")
                    check(getattr(self, name))
                self.doCleanups()
                self.setUp()

    def while_the_first_look_reads(self, rebuild) -> None:
        """`rebuild`, with the watcher's first look begun just before `on_new_build`, and done only after it."""
        read_tree, new_build = self.e.read_tree, self.h.on_new_build
        has_read, may_go_on = threading.Event(), threading.Event()
        watcher = threading.Thread(target=lambda: self.e.look(self.rig.ctx), daemon=True)

        def slowly(ctx):
            tree = read_tree(ctx)
            if threading.current_thread() is watcher:
                has_read.set()
                may_go_on.wait(20)
            return tree

        def on_new_build(row):
            watcher.start()
            self.assertTrue(has_read.wait(20))
            new_build(row)
            may_go_on.set()
            watcher.join(20)
        self.e.read_tree, self.h.on_new_build = slowly, on_new_build
        rebuild()
        self.assertFalse(watcher.is_alive())
        self.e.read_tree = read_tree

    def test_a_save_after_the_copy_is_seen(self):
        def check(rebuild):
            self.saves = {"build": [(VIEW, BODY)]}
            seen = self.asked_about()
            self.while_the_first_look_reads(rebuild)
            self.assertEqual(self.look(), 1)
            self.assertEqual([(f["rel"], f["old"], f["new"]) for f in seen], [(VIEW, SOURCES[VIEW], BODY)])
            self.assertEqual(self.rig.reloads(), [VIEW])
            self.assertEqual(self.look(), 0)
        self.for_each_first_build(check)

    def test_a_file_added_after_the_copy_is_seen_at_once(self):
        """Not at the next listing, up to 30 s later."""
        def check(rebuild):
            self.saves = {"build": [("Sources/New.swift", "import SwiftUI\n")]}
            self.while_the_first_look_reads(rebuild)
            self.assertEqual(self.look(), 1)
        self.for_each_first_build(check)

    def test_a_save_before_the_copy_is_built(self):
        def check(rebuild):
            self.saves = {"before the copy": [(VIEW, STATE)]}
            self.while_the_first_look_reads(rebuild)
            self.assertEqual(self.look(), 0)
            self.assertEqual(self.routes.needs_rebuild, {})
        self.for_each_first_build(check)

    def test_a_first_look_done_before_the_new_build_loses_nothing_either(self):
        def check(rebuild):
            self.saves = {"build": [(VIEW, BODY)]}
            reset = lambda *_: self.assertEqual(self.e.look(self.rig.ctx), 0)  # noqa: E731
            with mock.patch.object(self.routes.branch, "reset_baseline", reset):
                rebuild()
            self.assertEqual(self.look(), 1)
        self.for_each_first_build(check)


class TheMomentTheBuildIsTakenAsKnown(Base):
    """Between the end of a setup's steps and `tree_as_built`: the watcher starts no look, and a project,
    a branch or a file that can't be read just then loses no save."""

    def setUp(self):
        super().setUp()
        self.logged: list[str] = []
        log = self.h.log
        self.h.log = lambda event, **k: (self.logged.append(event), log(event, **k))[1]

    def test_the_watcher_does_not_look_yet(self):
        """A layout save just before the copy, on a worktree the watcher knows: it is in the build. A look between
        `drop_files` and the tree as built took it for a new change, and asked for a needless Rebuild."""
        def check(rebuild):
            self.route_layout_changes()
            self.saves = {"before the copy": [(VIEW, STATE)]}
            new_build, looks = self.rig.landing.new_build, []

            def the_watchers_pass():  # `tree_as_built` begins with it
                looks.append(self.e.look_now())
                new_build()
            self.rig.landing.new_build = the_watchers_pass
            rebuild()
            self.assertEqual(looks, [0])
            self.assertEqual(self.look(), 0)
            self.assertEqual(self.routes.needs_rebuild, {})
            self.assertEqual(self.batches(), [])
        self.for_each_caller(check)

    def test_the_setup_has_ended_once_the_build_is_known(self):
        seen = []
        self.h.on_launched = lambda rec: seen.append(self.h.setup["running"])
        self.cli_rebuild()
        self.assertEqual((seen, self.h.setup["running"]), ([False], False))

    def test_the_classifier_starts_once_the_setup_has_ended(self):
        """Its cold pass takes seconds on a big app. A turn's Stop that looks meanwhile must find what Claude saved."""
        def check(rebuild):
            looks = []
            self.saves = {"build": [(VIEW, BODY)]}
            self.routes.router.warm = lambda ctx: looks.append(self.e.look_now())
            rebuild()
            self.assertEqual(looks, [1])
        for name in ("cli_rebuild", "stale_start"):
            with self.subTest(caller=name):
                check(getattr(self, name))
            self.doCleanups()
            self.setUp()

    def test_the_setup_ends_when_taking_the_build_as_known_fails(self):
        self.h.on_new_build = mock.Mock(side_effect=RuntimeError("broke"))
        self.cli_rebuild()
        self.assertFalse(self.h.setup["running"])
        self.assertIn("new_build_error", self.logged)

    def first_build_with_a_save(self, broken) -> None:
        """A worktree the watcher doesn't know, and a save during its build; `broken` is a patch around what follows it."""
        self.e.known, self.e.mtimes, self.e.known_root = {}, {}, None
        self.saves = {"build": [(VIEW, BODY)]}
        new_build = self.h.on_new_build

        def on_new_build(row):
            with broken:
                new_build(row)
        self.h.on_new_build = on_new_build
        self.cli_rebuild()

    def test_a_project_that_cannot_be_read_just_then_loses_no_save(self):
        """`live-edit.json` half saved: what the build was made from is known without it."""
        half = mock.patch.object(self.e, "ctx", side_effect=ValueError("live-edit.json: Expecting value"))
        self.routes.needs_rebuild[READER_A] = LAYOUT
        self.first_build_with_a_save(half)
        self.assertNotIn("new_build_error", self.logged)
        self.assertEqual(self.routes.needs_rebuild, {})
        self.assertEqual(self.look(), 1)
        self.assertEqual(self.rig.reloads(), [VIEW])

    def test_a_branch_that_cannot_be_read_just_then_loses_no_save(self):
        unread = mock.patch.object(self.routes.branch, "reset_baseline", side_effect=OSError("too many open files"))
        self.first_build_with_a_save(unread)
        self.assertIn("new_build_error", self.logged)
        self.assertEqual(self.look(), 1)

    def test_a_saved_file_that_cannot_be_read_just_then_is_seen_later(self):
        self.first_build_with_a_save(mock.patch.object(edits_mod, "_read", side_effect=OSError("too many open files")))
        self.assertEqual(self.look(), 1)


@swift
class RoutedAsUsual(Base):
    """With the real copy and the real route classifier."""
    real_generator = True

    def test_a_layout_change_waits_for_the_next_rebuild(self):
        self.saves = {"build": [(VIEW, STATE)]}
        self.page_rebuild()
        self.assertTrue(self.routes.last_rebuild["ok"], self.routes.last_rebuild)
        self.look()
        self.assertEqual(self.rig.reloads(), [])
        self.assertEqual(list(self.routes.needs_rebuild), [VIEW])
        self.assertEqual([(r["route"], r["result"]) for r in self.batches()], [("rebuild", "held")])
        self.assertIn("rebuild", [n["kind"] for n in self.routes.notices.visible()])
        self.saves = {}
        self.page_rebuild()  # and that Rebuild takes it
        self.assertEqual(self.routes.needs_rebuild, {})
        self.assertEqual(self.look(), 0)

    def test_a_body_change_reloads(self):
        self.saves = {"build": [(VIEW, BODY)]}
        self.page_rebuild()
        self.assertTrue(self.routes.last_rebuild["ok"], self.routes.last_rebuild)
        self.look()
        self.assertEqual(self.rig.reloads(), [VIEW])
        self.assertEqual(self.routes.needs_rebuild, {})

    def test_the_gates_crash(self):
        """`ContentView` got a new `@State` during the Rebuild, then `NoteMetrics.gap` changed: the view, reloaded as a file
        that reads it, took the new layout into the running app."""
        self.saves = {"build": [(READER_A, READER_STATE)]}
        self.page_rebuild()
        self.assertTrue(self.routes.last_rebuild["ok"], self.routes.last_rebuild)
        self.look()
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", "12", (READER_A, READER_B),
                                          request()))
        self.assertEqual(self.rig.reloads(), [])  # the whole change waits with the reader (rule 65)
        self.assertEqual(row["result"], "held")

    def test_the_gates_crash_with_the_save_not_seen_yet(self):
        """The same, with the metric changed before the watcher's first look after the Rebuild."""
        self.saves = {"build": [(READER_A, READER_STATE)]}
        self.page_rebuild()
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", "12", (READER_A, READER_B), request()))
        self.assertEqual(self.rig.reloads(), [])
        self.assertEqual(row["result"], "held")

    def test_a_reader_saved_while_the_declaration_reloads(self):
        self.page_rebuild()
        nudge = self.rig.inject.nudge

        def saving(copy_file, *a, **k):
            if str(copy_file).endswith("Metrics.swift"):
                self.rig.write(READER_A, READER_STATE)
            return nudge(copy_file, *a, **k)
        self.rig.inject.nudge = saving
        self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", "12", (READER_A, READER_B), request()))
        self.assertEqual(self.rig.reloads(), [DECL])
        self.assertIn(READER_A, self.routes.needs_rebuild)


class UnlandedSave(Base):
    """A file about to reload, saved a moment ago and not landed yet: the reload takes that save into the app. The route is
    asked about it first. A change that needs a Rebuild never goes along; any other does, and lands as its own change too."""

    def setUp(self):
        super().setUp()
        self.asked = self.route_layout_changes()

    def metric(self) -> dict:
        return self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", "12", (READER_A, READER_B), request()))

    def value(self) -> dict:
        return self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", request()))

    def while_reloading(self, rel: str, save: str, text: str) -> None:
        """`save` gets `text` while `rel` reloads."""
        nudge = self.rig.inject.nudge

        def saving(copy_file, *a, **k):
            if str(copy_file).endswith(rel):
                self.rig.write(save, text)
            return nudge(copy_file, *a, **k)
        self.rig.inject.nudge = saving

    @swift
    def test_an_extra_file_with_a_layout_change_is_left_to_its_own_change(self):
        self.rig.route.extra = [CAPTURER]
        self.rig.write(CAPTURER, "@State " + SOURCES[CAPTURER])
        row = self.value()
        self.assertTrue(row["ok"], row)
        self.assertEqual(self.rig.reloads(), [VIEW])
        self.rig.route.extra = []
        self.assertEqual(self.look(), 1)
        self.assertEqual(self.rig.reloads(), [VIEW])
        self.assertEqual(self.routes.needs_rebuild, {CAPTURER: LAYOUT})

    def test_an_extra_file_of_an_outside_batch_too(self):
        self.rig.route.extra = [CAPTURER]
        self.rig.write(CAPTURER, "@State " + SOURCES[CAPTURER])
        old, new = self.rig.write(DECL, SOURCES[DECL].replace("8", "12"))
        self.rig.land(Change.on_disk([{"rel": DECL, "old": old, "new": new}]))
        self.assertEqual(self.rig.reloads(), [DECL])

    @swift
    def test_an_extra_file_with_another_change_goes_along_and_lands_too(self):
        self.rig.route.extra = [CAPTURER]
        self.rig.write(CAPTURER, SOURCES[CAPTURER] + "// saved\n")
        self.value()
        self.assertEqual(self.rig.reloads(), [VIEW, CAPTURER])
        self.rig.route.extra = []
        self.assertEqual(self.look(), 1)
        self.assertEqual(self.batches()[-1]["result"], "injected")  # not "no change in the copy"

    @swift
    def test_a_metric_edit_waits_whole_with_such_a_reader(self):
        self.rig.write(READER_A, READER_STATE)
        row = self.metric()
        self.assertEqual((row["ok"], row["result"], row["route"]), (True, "held", "rebuild"), row)
        self.assertEqual(self.rig.reloads(), [])  # rule 65
        self.assertEqual(sorted(self.routes.needs_rebuild), sorted([DECL, READER_A]))
        self.assertIn(READER_A, row["line"])

    @swift
    def test_a_metric_edited_again_while_such_a_reader_waits_names_only_the_reader(self):
        self.rig.write(READER_A, READER_STATE)
        first = self.metric()
        again = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", (READER_A, READER_B), request()))
        self.assertEqual((again["result"], again["line"]), ("held", first["line"]))

    @swift
    def test_a_reader_with_another_change_reloads_with_the_edit(self):
        self.rig.write(READER_A, SOURCES[READER_A] + "// saved\n")
        self.metric()
        self.assertEqual(self.rig.reloads(), [DECL, READER_A, READER_B])
        self.assertEqual(self.look(), 1)
        self.assertEqual(self.batches()[-1]["result"], "injected")

    @swift
    def test_a_reader_saved_while_the_declaration_reloads(self):
        self.while_reloading("Metrics.swift", READER_B, SOURCES[READER_B].replace(
            "struct B: View {\n", "struct B: View {\n    @State private var open = false\n"))
        row = self.metric()
        self.assertEqual(self.rig.reloads(), [DECL, READER_A])
        self.assertEqual(row["result"], "held")
        self.assertEqual(sorted(self.routes.needs_rebuild), sorted([DECL, READER_B]))
        self.assertIn(LAYOUT, row["line"])

    def test_a_file_of_the_batch_saved_while_the_first_one_reloads(self):
        files = []
        for rel in (READER_A, READER_B):
            old, new = self.rig.write(rel, SOURCES[rel] + "// one\n")
            files.append({"rel": rel, "old": old, "new": new})
        self.while_reloading("ReaderA.swift", READER_B, "@State " + SOURCES[READER_B])
        self.rig.land(Change.on_disk(files))
        self.assertEqual(self.rig.reloads(), [READER_A])
        self.assertEqual(self.routes.needs_rebuild, {READER_B: LAYOUT})

    @swift
    def test_a_save_that_did_not_go_along_always_lands_later(self):
        """Even when the watcher's books already have its time: left out must never mean forgotten."""
        self.rig.write(READER_A, READER_STATE)
        self.e.mtimes[READER_A] = os.stat(self.rig.wt / READER_A).st_mtime_ns
        self.metric()
        self.assertEqual(self.look(), 1)

    @swift
    def test_the_same_value_again_leaves_the_save_to_be_seen(self):
        self.rig.write(VIEW, SOURCES[VIEW] + "// saved\n")
        row = self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", "8", request()))
        self.assertEqual(row["result"], "unchanged", row)
        self.assertEqual(self.look(), 1)

    @swift
    def test_a_reader_outside_the_watched_files_still_reloads(self):
        del self.e.known[READER_A], self.e.mtimes[READER_A]
        self.metric()
        self.assertEqual(self.rig.reloads(), [DECL, READER_A, READER_B])

    @swift
    def test_a_panel_edit_that_went_ahead_of_a_queued_save_keeps_the_books_right(self):
        """The save lands behind the panel's edit of the same file: what is known stays the file as it is, so the file still
        reloads as a reader afterwards."""
        old, saved = self.rig.write(READER_A, SOURCES[READER_A] + "// saved\n")
        after = saved.replace('Text("a")', 'Text("b")')
        self.rig.write(READER_A, after)
        self.e.known[READER_A] = after  # the panel's write, which took the save along
        self.rig.land(Change.on_disk([{"rel": READER_A, "old": old, "new": saved}]))
        self.assertEqual(self.e.known[READER_A], after)
        self.metric()
        self.assertEqual(self.rig.reloads(), [READER_A, DECL, READER_A, READER_B])

    @swift
    def test_a_panel_edit_on_a_file_with_an_unseen_save_is_routed_with_it(self):
        """The write takes the save along, so the route is asked about both: the old side is what the app has."""
        self.rig.write(VIEW, STATE)
        row = self.rig.land(Change.value(VIEW, "6:9", "paddingTop", "8", "12", request()))
        self.assertEqual((row["ok"], row["result"], row["route"]), (True, "held", "rebuild"), row)
        self.assertEqual(self.rig.reloads(), [])
        self.assertEqual([f["old"] for f in self.asked], [SOURCES[VIEW]])
        self.assertEqual(row["changedLines"], 1)  # the row still counts the panel's own change


class HeldInClaudesTurn(Base):
    """A file Claude's open turn holds, built by a Rebuild before the turn ends. The app has it, so its route starts from the
    text that was built; the Changes step is still the whole change, from before the turn."""

    def setUp(self):
        super().setUp()
        self.h.turns.asks = SimpleNamespace(request=None)  # no panel request: the step is Claude's own
        self.asked = self.route_layout_changes()
        self.q = self.e.queue
        self.mode = "held"
        self.q.hold_mode = lambda: self.mode
        self.said = len(self.e.lines)

    def claude_writes(self, rel: str, text: str | None) -> None:
        """Written in the turn, and seen by the watcher."""
        p = self.rig.wt / rel
        p.write_text(text) if text is not None else p.unlink()
        self.assertEqual(self.e.look(self.rig.ctx), 1)

    def stop(self) -> dict:
        """Claude's Stop: the frozen batch, applied."""
        self.mode = "after"
        record = self.q.freeze()
        self.assertTrue(record["event"].wait(20), "the Stop was never answered")
        self.assertIsNone(record["error"])
        self.mode = None
        return record

    def lines_said(self) -> list[str]:
        return [l["text"] for l in list(self.e.lines)[self.said:]]

    def assert_step(self, *files: tuple) -> None:
        """The one Changes step holds the whole change of each (rel, text before the turn, text after it)."""
        steps = self.rig.review.steps()
        self.assertEqual(len(steps), 1, steps)
        self.assertEqual(sorted(l["text"] for l in steps[0]["lines"]),
                         sorted(l["text"] for f in files for l in review_mod.diff_lines(*f)))

    def assert_nothing_landed(self) -> None:
        self.assertEqual(self.asked, [])
        self.assertEqual(self.routes.needs_rebuild, {})
        self.assertEqual(self.rig.reloads(), [])
        self.assertEqual(self.batches(), [])
        self.assertEqual(self.lines_said(), [])

    def rebuild_while_the_queue_is_busy(self, meanwhile) -> None:
        """A Rebuild that starts while the worker has a hand save it took and waits for the copy's lock; `meanwhile` runs
        then."""
        def before(ctx, ledger):
            mode, self.mode = self.mode, None
            self.rig.write(READER_B, SOURCES[READER_B] + "// by hand\n")
            self.e.look(self.rig.ctx)
            self.wait_for_the_worker()
            self.mode = mode
            meanwhile()
        with mock.patch.object(setup_mod, "ensure_folders", before):
            self.page_rebuild()

    def test_a_built_file_asks_for_nothing_at_the_stop(self):
        def check(rebuild):
            self.claude_writes(VIEW, STATE)
            rebuild()
            self.assertEqual(sorted(self.q.held), [VIEW])
            self.stop()
            self.assert_nothing_landed()
            self.assert_step((VIEW, SOURCES[VIEW], STATE))
            self.assertEqual(self.look(), 0)
        self.for_each_caller(check)

    def test_undo_still_takes_the_whole_step_back(self):
        self.claude_writes(VIEW, STATE)
        self.page_rebuild()
        self.stop()
        st = self.rig.undo.state()
        self.assertEqual(self.rig.undo.blob_text(st["commit"], VIEW), SOURCES[VIEW])

    def test_a_file_saved_again_after_the_copy_is_routed_from_the_built_text(self):
        self.claude_writes(VIEW, STATE)
        self.saves = {"build": [(VIEW, BOTH)]}
        self.page_rebuild()
        self.assertEqual(self.e.look(self.rig.ctx), 1)
        self.stop()
        self.assertEqual([(f["old"], f["new"]) for f in self.asked], [(STATE, BOTH)])
        self.assertEqual(self.routes.needs_rebuild, {})
        self.assertEqual(self.rig.reloads(), [VIEW])
        self.assert_step((VIEW, SOURCES[VIEW], BOTH))

    def test_a_layout_change_after_the_copy_still_needs_a_rebuild(self):
        self.claude_writes(VIEW, BODY)
        self.page_rebuild()
        self.claude_writes(VIEW, STATE)
        self.stop()
        self.assertEqual(self.routes.needs_rebuild, {VIEW: LAYOUT})

    def test_only_the_files_changed_since_the_build_land(self):
        self.claude_writes(VIEW, STATE)
        self.claude_writes(READER_A, READER_STATE)
        self.page_rebuild()
        self.claude_writes(READER_A, READER_STATE + "// more\n")
        self.stop()
        self.assertEqual([f["rel"] for f in self.asked], [READER_A])
        self.assertEqual(self.rig.reloads(), [READER_A])
        self.assert_step((VIEW, SOURCES[VIEW], STATE), (READER_A, SOURCES[READER_A], READER_STATE + "// more\n"))

    def test_a_save_the_watcher_had_not_seen_is_in_the_step(self):
        """Saved once more just before the Rebuild: the build has it, and no later look finds it."""
        self.claude_writes(VIEW, STATE)
        self.saves = {"before the copy": [(VIEW, BOTH)]}
        self.page_rebuild()
        self.assertEqual(self.e.look(self.rig.ctx), 0)
        self.stop()
        self.assert_nothing_landed()
        self.assert_step((VIEW, SOURCES[VIEW], BOTH))

    def test_a_deleted_file_that_the_build_left_out(self):
        self.claude_writes(READER_B, None)
        self.page_rebuild()
        self.stop()
        self.assert_nothing_landed()

    def test_the_separate_list(self):
        """Seen while the turn was closing: a change outside Claude's step."""
        self.mode = "after"
        self.claude_writes(VIEW, STATE)
        self.page_rebuild()
        self.assertEqual(sorted(self.q.after), [VIEW])
        self.mode = None
        self.q.release_after("BatchDone")
        self.look()
        self.assert_nothing_landed()
        self.assertEqual(self.rig.review.steps(), [])

    def test_a_batch_the_worker_had_taken(self):
        """Released, and waiting for the copy's lock while the Rebuild runs."""
        self.claude_writes(VIEW, STATE)
        records = []

        def stop(ctx, ledger):
            self.mode = "after"
            records.append(self.q.freeze())
            self.wait_for_the_worker()
        with mock.patch.object(setup_mod, "ensure_folders", stop):
            self.page_rebuild()
        self.assertTrue(records[0]["event"].wait(20))
        self.look()
        self.assert_nothing_landed()
        self.assert_step((VIEW, SOURCES[VIEW], STATE))

    def test_a_batch_still_waiting_behind_another(self):
        """A new build empties the queue of what it took, but a Stop waits on this batch, and it is a Changes step."""
        self.claude_writes(VIEW, STATE)
        records = []

        def stop():
            self.mode = "after"
            records.append(self.q.freeze())
        self.rebuild_while_the_queue_is_busy(stop)
        self.assertTrue(records[0]["event"].wait(5), "the Stop was never answered")
        self.look()
        self.assert_nothing_landed()
        self.assert_step((VIEW, SOURCES[VIEW], STATE))

    def test_a_file_released_twice_around_a_rebuild(self):
        """Released, built while that batch waited, then released again before it landed: one entry, from the first old text
        and the built one."""
        now = time.time()
        with self.q.cv:  # the worker takes nothing meanwhile
            self.q._release({VIEW: {"rel": VIEW, "old": SOURCES[VIEW], "new": STATE, "at": now}}, "ReloadNow", track=False)
            self.q.drop_files()
            self.q.new_build({VIEW: STATE}, lambda rel: STATE)
            self.q._release({VIEW: {"rel": VIEW, "old": STATE, "new": BOTH, "at": now}}, "Stop", track=False)
            entry = self.q.files.pop(VIEW)
        self.assertEqual((entry["old"], entry["built"], entry["new"]), (SOURCES[VIEW], STATE, BOTH))

    def test_a_build_that_fails_changes_nothing(self):
        self.claude_writes(VIEW, STATE)
        self.build_fails = True
        self.page_rebuild()
        self.stop()
        self.assertEqual(self.routes.needs_rebuild, {VIEW: LAYOUT})

    def test_put_back_to_the_built_text_after_a_reload_took_it(self):
        """A panel edit reloaded the held file as one that copied its value: the app has the later text, so the built one
        has to be reloaded."""
        self.claude_writes(CAPTURER, SOURCES[CAPTURER] + "// one\n")
        self.page_rebuild()
        self.claude_writes(CAPTURER, SOURCES[CAPTURER] + "// two\n")
        self.rig.route.extra = [CAPTURER]
        self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", request()))
        self.rig.route.extra = []
        self.assertEqual(self.rig.reloads(), [VIEW, CAPTURER])
        self.claude_writes(CAPTURER, SOURCES[CAPTURER] + "// one\n")
        self.stop()
        self.assertEqual(self.rig.reloads(), [VIEW, CAPTURER, CAPTURER])
        self.assertEqual(self.batches()[-1]["result"], "injected")

    def test_a_panel_value_put_back_after_a_reload_took_it(self):
        """The same with a panel edit's write, which joins the held file: the watcher's books have it already."""
        built = SOURCES[VIEW] + "// one\n"
        self.mode = None
        self.claude_writes(READER_B, SOURCES[VIEW].replace("struct V", "struct B"))
        self.look()
        self.mode = "held"
        self.claude_writes(VIEW, built)
        self.page_rebuild()
        self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", request()))
        self.rig.route.extra = [VIEW]
        self.rig.land(Change.value(READER_B, VIEW_AT, "paddingTop", "8", "16", request()))
        self.rig.route.extra = []
        self.assertEqual(self.rig.reloads(), [READER_B, READER_B, VIEW])
        self.claude_writes(VIEW, built)
        self.stop()
        self.assertEqual(self.rig.reloads(), [READER_B, READER_B, VIEW, VIEW])
        self.assertEqual((self.rig.copy / VIEW).read_text(), built)

    def test_a_built_file_reloaded_as_it_is_has_nothing_to_land(self):
        """Its copy is saved again for another file's change, with the text that was built."""
        self.claude_writes(CAPTURER, SOURCES[CAPTURER] + "// one\n")
        self.page_rebuild()
        self.rig.route.extra = [CAPTURER]
        self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", request()))
        self.rig.route.extra = []
        self.assertEqual(self.rig.reloads(), [VIEW, CAPTURER])
        self.stop()
        self.assertEqual(self.batches(), [])
        self.assertEqual(self.lines_said(), [])

    def test_a_save_seen_between_the_setups_end_and_the_new_build(self):
        """A look that gets in a moment before `new_build` all the same: what it saw then, and a Stop froze, is Claude's
        too."""
        self.claude_writes(VIEW, STATE)
        self.saves = {"build": [(VIEW, BOTH)]}
        records = []

        def seen_and_stopped(*_):
            self.assertEqual(self.e.look(self.rig.ctx), 1)
            self.mode = "after"
            records.append(self.q.freeze())
            self.wait_for_the_worker()
        with mock.patch.object(self.routes.branch, "reset_baseline", seen_and_stopped):
            self.cli_rebuild()
        self.assertTrue(records[0]["event"].wait(20))
        self.mode = None
        self.assert_step((VIEW, SOURCES[VIEW], BOTH))
        self.assertEqual([(f["old"], f["new"]) for f in self.asked], [(STATE, BOTH)])
        self.assertEqual(self.look(), 0)  # landed once, as Claude's
        self.assertEqual(self.rig.reloads(), [VIEW])


@swift
class HeldRoutedAsUsual(Base):
    """The same with the real copy and the real route classifier."""
    real_generator = True

    def test_a_body_change_after_a_built_layout_change_reloads(self):
        q = self.e.queue
        q.hold_mode = lambda: "held"
        (self.rig.wt / VIEW).write_text(STATE)
        self.e.look(self.rig.ctx)
        self.page_rebuild()
        self.assertTrue(self.routes.last_rebuild["ok"], self.routes.last_rebuild)
        (self.rig.wt / VIEW).write_text(BOTH)
        self.e.look(self.rig.ctx)
        q.hold_mode = lambda: None
        self.assertTrue(q.freeze()["event"].wait(30))
        self.assertEqual(self.routes.needs_rebuild, {})
        self.assertEqual(self.rig.reloads(), [VIEW])


if __name__ == "__main__":
    unittest.main()
