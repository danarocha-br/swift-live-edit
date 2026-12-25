"""Slice 11 step 1 (plan §2, §3): today's landing pinned at the new interface, `Landing.land(change)`.

Every kind of change goes in through `land`: a panel value, an insert, a reset (`remove`), a metric, a batch already on
disk, and an Undo (`restore`). The tests are grouped by the rows of the plan's §2 table, one test per kind. Where today's
kinds differ in a way the plan fixes (§2's items 1–8 and 10), the test says what the plan wants and is marked
`expectedFailure`, with the step that fixes it; that step removes the mark. The probe's 12 checks are among them, each
named `probe N` in its docstring. `test_rebuild_reload.py`'s reload tests are here too (`ReloadWaitsAndARebuild`).

A scratch home, a scratch git worktree and a scratch copy; the real generator's splice (those tests skip without the
Swift toolchain); stand-ins for the data scan, the route classifier, InjectionNext and the app (`landing_support.py`).
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.landing_support import (CAPTURER, DECL, DECL_LINE, HAVE_SWIFT, READER_A, READER_B, SOURCES, VIEW,
                                          VIEW_AT, Rig, ensure_gen)
from tests.helper.test_injection_log import DLOPEN_LINE, FAILED, HINTS, OUTSIDE, no_command, recompiling
from helper import landing as landing_mod
from helper.landing import Change
from helper.routes import NEEDS_REBUILD
from helper.undo import CHANGED_SINCE, TURN_OPEN, UNDONE



def setUpModule():
    """The generator is built once, here, and not inside a test: a failed build is an error, never an expected failure."""
    if HAVE_SWIFT:
        ensure_gen()


# A test that writes with the real generator's splice: skipped without the Swift toolchain, as `test_insert.py`.
splice = unittest.skipUnless(HAVE_SWIFT, "needs the Swift toolchain (the real generator's splice)")

STALE = ("another module in the running app is older than this change (a symbol it needs isn't there yet)")
WRITTEN_HELD_TURN = "Written. It reloads when Claude finishes."
# The generator's spec for `.opacity(0.5)` added to `Text("a")` (`inserts.spec` of its edit, with the chain the page read),
# and for "Reset to default" of its `.padding(8)` (`inserts.reset_of` of a whole modifier).
INSERT_SPEC = {"modifier": "opacity", "args": "0.5", "expectChain": ["padding"], "fontModifiers": []}
REMOVE_SPEC = {"modifier": "padding", "expect": ".padding(8)", "index": 0}


def now_ms() -> float:
    return round(time.time() * 1000, 1)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)  # cleanups, not tearDown: they run even when a setUp fails half way
        self.rig = Rig(Path(tmp.name))
        self.addCleanup(self.rig.close)
        self.e = self.rig.e

    def restart(self) -> None:
        """A fresh rig, set up as the test's class sets it up: for a test that lands the same kind twice (on the reload
        route, then the override)."""
        self.doCleanups()
        self.setUp()

    # MARK: one change of each kind

    def value(self, to: str = "12", **row) -> dict:
        return self.rig.land(Change.value(VIEW, VIEW_AT, "paddingTop", "8", to, {"receivedAt": now_ms(), **row}))

    def insert(self, **row) -> dict:
        return self.rig.land(Change.insert(VIEW, VIEW_AT, INSERT_SPEC, {
            "receivedAt": now_ms(), "field": "+opacity", "from": "—", "to": "0.5", "label": "Opacity", **row}))

    def remove(self, **row) -> dict:
        return self.rig.land(Change.remove(VIEW, VIEW_AT, REMOVE_SPEC, {
            "receivedAt": now_ms(), "field": "-padding", "from": ".padding(8)", "to": "—", "label": "Padding", **row}))

    def metric(self, to: str = "12", readers=(READER_A, READER_B), **row) -> dict:
        return self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", to, readers,
                                           {"file": VIEW, "lc": VIEW_AT, "receivedAt": now_ms(), **row}))

    def outside(self, *rels: str) -> dict:
        """Claude's batch or a hand save: each file's 8 became 12 on disk (a line added where it has no 8)."""
        files = []
        for rel in rels:
            text = (self.rig.wt / rel).read_text()
            old, new = self.rig.write(rel, text.replace("8", "12", 1) if "8" in text else text + "// changed\n")
            files.append({"rel": rel, "old": old, "new": new})
        return self.rig.land(Change.on_disk(files))

    def undo(self, rel: str = VIEW, **row) -> dict:
        """Undo of a panel step on `rel` (its 8 made 12): the row of the Undo's reload, or its refusal."""
        if not self.rig.undo.state():
            self.step(rel, **row)
        return self.rig.land(Change.restore(self.rig.undo.state()))

    def step(self, rel: str = VIEW, **row) -> dict:
        old = "padding(8)" if rel == VIEW else "= 8"
        return self.rig.panel_step(rel, old, old.replace("8", "12"), **row)

    def undo_metric(self) -> dict:
        self.step(DECL, readers=[READER_A, READER_B], declaration=f"{DECL}:{DECL_LINE}", metric="gap")
        return self.rig.land(Change.restore(self.rig.undo.state()))

    def reloads(self) -> list[str]:
        return self.rig.reloads()

    def asked(self) -> list[str]:
        return self.rig.app.cmds()

    def text(self, rel: str) -> str:
        return (self.rig.wt / rel).read_text()


# MARK: §2, "Runs under" and "Write"

class Write(Base):
    """The write itself: under the tree lock (the watcher's look never sees half of it), by the splice's verb or Undo's
    compare and swap; an outside change is already on disk."""

    def held_tree_lock(self, seconds: float = 0.3) -> dict:
        """The watcher's look: the tree lock taken on another thread for `seconds`. Returns once it is taken; `at` is
        filled in with the moment it lets go."""
        release = {}
        took = threading.Event()

        def hold():
            with self.e.tree_lock:
                took.set()
                time.sleep(seconds)
                release["at"] = time.time()
        threading.Thread(target=hold, daemon=True).start()
        self.assertTrue(took.wait(2), "the look never took the tree lock")
        return release

    def written_after_the_look(self, rel: str, land) -> None:
        release = self.held_tree_lock()
        land()
        self.assertGreaterEqual(os.stat(self.rig.wt / rel).st_mtime, release["at"] - 0.01)

    @splice
    def test_value_written_under_the_tree_lock(self):
        self.written_after_the_look(VIEW, self.value)

    @splice
    def test_insert_written_under_the_tree_lock(self):
        self.written_after_the_look(VIEW, self.insert)

    @splice
    def test_remove_written_under_the_tree_lock(self):
        self.written_after_the_look(VIEW, self.remove)

    @splice
    def test_metric_written_under_the_tree_lock(self):
        self.written_after_the_look(DECL, self.metric)

    def test_restore_written_under_the_tree_lock(self):
        self.step()
        self.written_after_the_look(VIEW, lambda: self.rig.land(Change.restore(self.rig.undo.state())))

    @splice
    def test_value_splices_apply(self):
        row = self.value()
        self.assertEqual(self.text(VIEW), SOURCES[VIEW].replace(".padding(8)", ".padding(12)"))
        self.assertEqual((row["ok"], row["new"], row["changedLines"]), (True, "12", 1))

    @splice
    def test_insert_splices_insert(self):
        row = self.insert()
        self.assertIn(".opacity(0.5)", self.text(VIEW))
        self.assertIn(".padding(8)", self.text(VIEW))
        self.assertTrue(row["ok"], row)

    @splice
    def test_remove_splices_remove(self):
        row = self.remove()
        self.assertNotIn(".padding", self.text(VIEW))
        self.assertTrue(row["ok"], row)

    @splice
    def test_metric_splices_decl_apply_on_the_declaration_only(self):
        row = self.metric()
        self.assertEqual(self.text(DECL), SOURCES[DECL].replace("= 8", "= 12"))
        for rel in (READER_A, READER_B, VIEW):
            self.assertEqual(self.text(rel), SOURCES[rel])
        self.assertEqual((row["file"], row["declaration"], row["metric"]), (DECL, f"{DECL}:{DECL_LINE}", "gap"))

    def test_on_disk_writes_nothing(self):
        self.rig.write(VIEW, "changed by Claude\n")
        mtime = os.stat(self.rig.wt / VIEW).st_mtime_ns
        self.rig.land(Change.on_disk([{"rel": VIEW, "old": SOURCES[VIEW], "new": "changed by Claude\n"}]))
        self.assertEqual((self.text(VIEW), os.stat(self.rig.wt / VIEW).st_mtime_ns), ("changed by Claude\n", mtime))

    def test_restore_writes_the_text_back(self):
        self.undo()
        self.assertEqual(self.text(VIEW), SOURCES[VIEW])
        self.assertEqual(self.rig.answer["line"], UNDONE.format(files=f"`{VIEW}`"))

    # The "Claude changed" refusal: the generator's compare and swap just before its rename found other text.

    def claude_changed(self, verb: str, land) -> None:
        self.rig.splice_answers[verb] = {"ok": False, "id": "claude-changed", "error": "the file changed"}
        row = land()
        self.assertEqual((row["ok"], row["refusal"], row["line"]), (
            False, "claude-changed",
            "Didn't write: Claude changed this file while the panel was writing it. Nothing was written."))
        self.assertEqual(self.reloads(), [])

    @splice
    def test_value_refused_when_claude_changed_the_file(self):
        self.claude_changed("apply", self.value)

    @splice
    def test_insert_refused_when_claude_changed_the_file(self):
        self.claude_changed("insert", self.insert)

    @splice
    def test_remove_refused_when_claude_changed_the_file(self):
        self.claude_changed("remove", self.remove)

    @splice
    def test_metric_refused_when_claude_changed_the_file(self):
        self.claude_changed("decl-apply", self.metric)

    def test_restore_refused_when_the_file_changed_since(self):
        self.step()
        self.rig.write(VIEW, "changed since\n")
        out = self.rig.land(Change.restore(self.rig.undo.state()))
        self.assertEqual(out, {"ok": False, "error": CHANGED_SINCE.format(file=VIEW)})
        self.assertEqual((self.text(VIEW), self.reloads()), ("changed since\n", []))

    def test_restore_lands_in_one_call(self):
        self.step()
        with self.e.lock:
            out = self.rig.landing.land(Change.restore(self.rig.undo.state()))
        self.assertEqual((out.get("by"), out.get("result")), ("file change", "injected"), out)


# MARK: §2, "Claude's turn"

class ClaudesTurn(Base):
    def joins_the_turn(self, rel: str, row: dict) -> None:
        self.assertEqual((row["ok"], row["result"], row["route"]), (True, "held-turn", "held-turn"))
        self.assertTrue(row["line"].startswith("Landed in your files: "), row["line"])
        self.assertTrue(row["line"].endswith(WRITTEN_HELD_TURN), row["line"])
        self.assertEqual(self.reloads(), [])
        held = self.e.queue.held[rel]
        self.assertEqual((held["new"], held.get("panel")), (self.text(rel), True))

    @splice
    def test_value_in_a_held_file_joins_the_turn(self):
        self.rig.held_by_turn(VIEW)
        self.joins_the_turn(VIEW, self.value())

    @splice
    def test_insert_in_a_held_file_joins_the_turn(self):
        self.rig.held_by_turn(VIEW)
        self.joins_the_turn(VIEW, self.insert())

    @splice
    def test_remove_in_a_held_file_joins_the_turn(self):
        self.rig.held_by_turn(VIEW)
        self.joins_the_turn(VIEW, self.remove())

    @splice
    def test_metric_whose_declaration_is_held_joins_the_turn(self):
        self.rig.held_by_turn(DECL)
        self.joins_the_turn(DECL, self.metric())

    @splice
    def test_metric_on_the_reset_route_still_resets_with_a_reader_left_to_claude(self):
        """The reset gives the root a new identity and pushes no live value (the override route does), so the held reader
        has nothing to be cleared later; it keeps its old compiled code until Claude's turn reloads it, reset or not."""
        self.rig.route.route = "reset"
        self.rig.held_by_turn(READER_A)
        row = self.metric()
        self.assertEqual((self.reloads(), row["readersHeld"], self.asked()), ([DECL, READER_B], [READER_A], ["reset"]))

    @splice
    def test_metric_leaves_a_reader_in_claudes_turn_to_claude(self):
        self.rig.held_by_turn(READER_A)
        row = self.metric()
        self.assertNotIn(READER_A, self.reloads())
        self.assertEqual(self.reloads(), [DECL, READER_B])
        self.assertTrue(row["line"].endswith("It reloads when Claude finishes."), row["line"])

    @splice
    def test_metric_waiting_whole_says_needs_a_rebuild_with_the_reason(self):
        self.rig.needs_rebuild(READER_A)
        row = self.metric()
        self.assertTrue(row["line"].startswith("Landed in your files: "), row["line"])
        # S11-1: the line names the file that waits and why; the rows and the Rebuild's list keep the plain reason.
        self.assertTrue(row["line"].endswith(NEEDS_REBUILD.format(
            reason=f"`{READER_A}` (a stored property was added) is waiting for one", screen="its first screen")), row["line"])
        self.assertEqual(row["routeReason"], "a stored property was added")
        self.assertEqual(self.e.routes.needs_rebuild[DECL], "a stored property was added")

    @splice
    def test_metric_waiting_whole_names_every_waiting_reader(self):
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.rig.needs_rebuild(READER_B, "a case was added")
        row = self.metric()
        self.assertIn(f"`{READER_A}` (a stored property was added) and `{READER_B}` (a case was added) are waiting for one.",
                      row["line"])

    @splice
    def test_metric_waiting_for_a_reader_that_failed_names_it_once(self):
        """That reader's stored reason already names it ("`R` reads `gap` and didn't reload"): no brackets repeat it."""
        self.rig.inject.answers[READER_A] = "error"
        self.metric()
        self.assertIn(f"`{READER_A}` reads", self.e.routes.needs_rebuild[READER_A])
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_A, READER_B], {}))
        self.assertTrue(row["line"].endswith(NEEDS_REBUILD.format(
            reason=f"`{READER_A}` is waiting for one", screen="its first screen")), row["line"])

    @splice
    def test_metric_edited_again_while_it_waits_for_a_reader_names_only_the_reader(self):
        """The first edit left the declaration waiting with the reader's reason, which isn't about it (step 9b's gate)."""
        self.rig.needs_rebuild(READER_A)
        first = self.metric()
        again = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_A, READER_B], {}))
        self.assertEqual(again["line"], first["line"])

    @splice
    def test_another_metric_of_a_waiting_file_names_each_reader_and_never_the_file(self):
        """The declaration waits only because reader A does; another metric in it, read by B, waits for both."""
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.metric()
        self.rig.needs_rebuild(READER_B, "a case was added")
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_B], {}))
        self.assertIn(f"`{READER_A}` (a stored property was added) and `{READER_B}` (a case was added) are waiting for one.",
                      row["line"])

    @splice
    def test_a_file_that_waits_with_a_reader_names_it_even_when_the_edit_has_no_waiting_reader(self):
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.metric()
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_B], {}))
        self.assertIn(f"Needs a rebuild: `{READER_A}` (a stored property was added) is waiting for one.", row["line"])

    @splice
    def test_after_a_rebuild_a_files_own_reason_is_its_own_again(self):
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.metric()
        self.e.routes.needs_rebuild.clear()  # what a Rebuild does
        self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_A, READER_B], {}))
        self.rig.needs_rebuild(DECL, "a case was added")
        row = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "14", "16", [READER_A, READER_B], {}))
        self.assertIn("Needs a rebuild: a case was added.", row["line"])

    @splice
    def test_metric_waiting_for_its_own_reason_and_a_readers_names_both(self):
        self.rig.needs_rebuild(DECL, "a case was added")
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.assertIn(f"`{DECL}` (a case was added) and `{READER_A}` (a stored property was added) are waiting for one.",
                      self.metric()["line"])

    @splice
    def test_metric_whose_own_file_waits_keeps_the_plain_reason(self):
        self.rig.needs_rebuild(DECL, "a stored property was added")
        row = self.metric()
        self.assertTrue(row["line"].endswith(NEEDS_REBUILD.format(reason="a stored property was added",
                                                                  screen="its first screen")), row["line"])

    @splice
    def test_metric_with_two_readers_in_claudes_turn_says_so_in_one_line(self):
        self.rig.held_by_turn(READER_A)
        self.rig.held_by_turn(READER_B)
        row = self.metric()
        self.assertTrue(row["line"].endswith(f"`{READER_A}` and `{READER_B}` are in Claude's turn. They reload when "
                                             f"Claude finishes."), row["line"])

    def test_a_reader_released_while_the_edit_landed_reloads_with_it(self):
        """`is_held` and `join_held` are two steps: a turn that releases the file between them leaves no entry to join."""
        class Released:
            def is_held(self, rel):
                return True

            def join_held(self, rel, new):
                raise KeyError(rel)

        ctx = mock.Mock(worktree=self.rig.wt)
        held, rest = landing_mod.Landing._hold_readers_for_claude(ctx, Released(), [READER_A, READER_B])
        self.assertEqual((held, rest), ([], [READER_A, READER_B]))

    @splice
    def test_metric_keeps_every_reader_in_its_row_when_one_waits_for_claude(self):
        """The row still lists the readers (Undo and the Changes record read them); `readersHeld` says which waited."""
        self.rig.held_by_turn(READER_A)
        row = self.metric()
        self.assertEqual((row["readers"], row["readersHeld"]), ([READER_A, READER_B], [READER_A]))
        self.assertEqual([r["file"] for r in row["readerReloads"]], [READER_B])
        self.assertIn(READER_A, self.e.queue.held)  # still Claude's, for the release

    @splice
    def test_metric_with_every_reader_in_claudes_turn_names_them_all(self):
        self.rig.held_by_turn(READER_A)
        self.rig.held_by_turn(READER_B)
        row = self.metric()
        self.assertEqual(self.reloads(), [DECL])
        self.assertTrue(row["line"].endswith("They reload when Claude finishes."), row["line"])

    @splice
    def test_metric_with_one_reader_in_the_turn_and_one_waiting_for_a_rebuild_waits_whole(self):
        """The Rebuild's wait is the stronger one: nothing reloads, and nothing is said about Claude."""
        self.rig.held_by_turn(READER_A)
        self.rig.needs_rebuild(READER_B)
        row = self.metric()
        self.assertEqual((self.reloads(), row["result"]), ([], "held"))
        self.assertNotIn("readersHeld", row)
        self.assertIn(DECL, self.e.routes.needs_rebuild)  # written, not reloaded: the Rebuild takes it

    def test_restore_of_a_metric_step_leaves_a_reader_in_claudes_turn_to_claude(self):
        self.step(DECL, readers=[READER_A, READER_B], declaration=f"{DECL}:{DECL_LINE}", metric="gap")
        self.rig.held_by_turn(READER_A)  # released but not yet landed: the turn itself is closed, or Undo refuses
        row = self.rig.land(Change.restore(self.rig.undo.state()))
        self.assertEqual(self.reloads(), [DECL, READER_B])  # today: READER_A reloads with whatever Claude has written
        self.assertEqual(row["readersHeld"], [READER_A])
        self.assertIn(f"`{READER_A}` is in Claude's turn. It reloads when Claude finishes.", [l["text"] for l in self.e.lines])

    def test_on_disk_lands_what_the_queue_released(self):
        """The turn is upstream: the queue holds a turn's files and releases them as a batch, which then lands."""
        self.rig.held_by_turn(VIEW)
        row = self.outside(VIEW)
        self.assertEqual((row["result"], self.reloads()), ("injected", [VIEW]))

    def test_restore_refused_while_claudes_turn_is_open(self):
        self.step()
        self.rig.h.turns.machine.state = "open"
        self.assertEqual(self.undo(), {"ok": False, "error": TURN_OPEN.format(file=VIEW)})
        self.assertEqual(self.text(VIEW), SOURCES[VIEW].replace("padding(8)", "padding(12)"))

    def test_restore_refused_while_the_turn_holds_its_file(self):
        self.step()
        self.rig.held_by_turn(VIEW)
        self.assertEqual(self.undo(), {"ok": False, "error": TURN_OPEN.format(file=VIEW)})


# MARK: §2, "Already waiting for a Rebuild"

class WaitingForRebuild(Base):
    def waits(self, rel: str, row: dict) -> None:
        self.assertEqual((row["ok"], row["result"], row["route"]), (True, "held", "rebuild"))
        self.assertEqual(row["routeReason"], "a stored property was added")
        self.assertTrue(row["line"].startswith("Landed in your files: "), row["line"])
        self.assertTrue(row["line"].endswith(NEEDS_REBUILD.format(reason="a stored property was added",
                                                                  screen="its first screen")), row["line"])
        self.assertEqual(self.reloads(), [])
        self.assertIn(rel, self.e.routes.needs_rebuild)

    @splice
    def test_value_in_a_file_waiting_for_a_rebuild_waits(self):
        """probe 1"""
        self.rig.needs_rebuild(VIEW)
        self.waits(VIEW, self.value())

    @splice
    def test_insert_in_a_file_waiting_for_a_rebuild_waits(self):
        self.rig.needs_rebuild(VIEW)
        self.waits(VIEW, self.insert())

    @splice
    def test_remove_in_a_file_waiting_for_a_rebuild_waits(self):
        self.rig.needs_rebuild(VIEW)
        self.waits(VIEW, self.remove())

    @splice
    def test_metric_whose_declaration_waits_for_a_rebuild_waits(self):
        """probe 2"""
        self.rig.needs_rebuild(DECL)
        row = self.metric()
        self.assertEqual(self.reloads(), [])
        self.assertEqual(row["result"], "held")

    @splice
    def test_metric_with_a_reader_waiting_for_a_rebuild_waits(self):
        """probe 3"""
        self.rig.needs_rebuild(READER_A)
        row = self.metric()
        self.assertNotIn(READER_A, self.reloads())
        self.assertEqual((self.reloads(), row["result"]), ([], "held"))

    def test_restore_of_a_metric_step_whose_declaration_waits_waits_whole(self):
        self.step(DECL, readers=[READER_A, READER_B], declaration=f"{DECL}:{DECL_LINE}", metric="gap")
        self.rig.needs_rebuild(DECL)
        row = self.rig.land(Change.restore(self.rig.undo.state()))
        self.assertEqual((self.reloads(), row["result"]), ([], "held"))  # today: the readers reload anyway
        self.assertEqual(self.text(DECL), SOURCES[DECL])  # the text is back; the Rebuild takes it

    def test_restore_of_a_metric_step_with_a_reader_waiting_waits_whole(self):
        self.step(DECL, readers=[READER_A, READER_B], declaration=f"{DECL}:{DECL_LINE}", metric="gap")
        self.rig.needs_rebuild(READER_A)
        row = self.rig.land(Change.restore(self.rig.undo.state()))
        self.assertEqual((self.reloads(), row["result"]), ([], "held"))  # today: the declaration reloads, and READER_B
        self.assertIn(DECL, self.e.routes.needs_rebuild)

    def test_on_disk_skips_a_file_waiting_for_a_rebuild(self):
        """probe 4"""
        self.rig.needs_rebuild(VIEW)
        row = self.outside(VIEW, READER_A)
        self.assertEqual(self.reloads(), [READER_A])
        self.assertEqual([r["file"] for r in row["reloads"]], [READER_A])
        self.assertEqual([l["text"] for l in self.e.lines],
                         [f"Reloaded {READER_A} after a change outside the panel (0.0 s)"])

    def test_restore_skips_a_file_waiting_for_a_rebuild(self):
        """As an outside change, today and after step 3."""
        self.step()
        self.rig.needs_rebuild(VIEW)
        row = self.undo()
        self.assertEqual((self.reloads(), row["reloads"]), ([], []))
        self.assertEqual(self.text(VIEW), SOURCES[VIEW])


# MARK: §2, "Live values"

class LiveValues(Base):
    def setUp(self):
        super().setUp()
        self.rig.route.live = {"V.swift:6:13": "12"}

    def shown_then_cleared(self, row: dict) -> None:
        self.assertEqual(self.asked()[:2], ["live", "liveClear"])
        self.assertEqual(self.rig.app.asked[0][1], {"values": {"V.swift:6:13": 12.0}})
        self.assertEqual(self.rig.app.asked[1][1], {"keys": ["V.swift:6:13"]})
        self.assertEqual((row["live"], row["liveOk"]), ({"V.swift:6:13": 12.0}, True))
        self.assertLessEqual(row["liveAt"], row.get("injectedAt") or row["liveAt"])

    @splice
    def test_value_shows_live_values_on_the_override_route(self):
        self.rig.route.route = "override"
        row = self.value()
        self.shown_then_cleared(row)
        self.assertIn("liveClearedAt", row)

    @splice
    def test_value_shows_no_live_values_on_a_reload_route(self):
        """probe 12 (spec 4.2)"""
        self.value()
        self.assertNotIn("live", self.asked())

    @splice
    def test_insert_shows_live_values_on_the_override_route_only(self):
        self.insert()
        self.assertNotIn("live", self.asked())
        self.restart()
        self.rig.route.route = "override"
        self.shown_then_cleared(self.insert())

    @splice
    def test_remove_shows_live_values_on_the_override_route_only(self):
        self.remove()
        self.assertNotIn("live", self.asked())
        self.restart()
        self.rig.route.route = "override"
        self.shown_then_cleared(self.remove())

    @splice
    def test_metric_shows_live_values_on_the_override_route_only(self):
        self.metric()
        self.assertNotIn("live", self.asked())
        self.restart()
        self.rig.route.route = "override"
        row = self.metric()
        self.shown_then_cleared(row)

    def test_on_disk_shows_live_values_whatever_the_route(self):
        """probe 11 (spec 4.10, deliberate)"""
        row = self.outside(VIEW)
        self.shown_then_cleared(row)
        self.assertIn("liveClearedAt", row)

    def test_restore_shows_no_live_values_on_a_reload_route(self):
        self.undo()
        self.assertNotIn("live", self.asked())  # an outside change shows them on any route; an Undo, as a panel edit


# MARK: §2, "Live values": the row's time

class LiveValueTime(Base):
    """A panel edit's row says when the screen showed its live value (`Rules.clock`)."""

    def setUp(self):
        super().setUp()
        self.rig.route.live = {"V.swift:6:13": "12"}

    @splice
    def test_value_on_the_override_route_says_when_the_live_value_showed(self):
        self.rig.route.route = "override"
        self.assertIn(", applied in ", self.value(returnAt=now_ms())["line"])


# MARK: §2, "Extra files from the classifier"

class ExtraFiles(Base):
    """The classifier names a stored `static let` elsewhere that copied the changed value (`Route.swift` `alsoReload`)."""

    def setUp(self):
        super().setUp()
        self.rig.route.extra = [CAPTURER]

    @splice
    def test_value_reloads_the_extra_files(self):
        self.value()
        self.assertEqual(self.reloads(), [VIEW, CAPTURER])  # today: the view only

    @splice
    def test_insert_reloads_the_extra_files(self):
        self.insert()
        self.assertEqual(self.reloads(), [VIEW, CAPTURER])

    @splice
    def test_remove_reloads_the_extra_files(self):
        self.remove()
        self.assertEqual(self.reloads(), [VIEW, CAPTURER])

    @splice
    def test_metric_reloads_the_extra_files_after_its_readers(self):
        row = self.metric()
        self.assertEqual(self.reloads(), [DECL, READER_A, READER_B, CAPTURER])
        self.assertEqual(row["readers"], [READER_A, READER_B, CAPTURER])

    def test_on_disk_reloads_the_extra_files_after_the_batch(self):
        row = self.outside(VIEW)
        self.assertEqual(self.reloads(), [VIEW, CAPTURER])
        self.assertEqual([r["file"] for r in row["reloads"]], [VIEW, CAPTURER])

    @splice
    def test_a_panel_edit_skips_an_extra_file_that_waits_for_a_rebuild(self):
        self.rig.needs_rebuild(CAPTURER, "a stored property was added")
        row = self.value()
        self.assertEqual((self.reloads(), row["ok"], row["result"]), ([VIEW], True, "injected"))
        self.assertEqual(self.e.routes.needs_rebuild, {CAPTURER: "a stored property was added"})  # its own reason, no STALE

    @splice
    def test_an_insert_skips_an_extra_file_that_waits_for_a_rebuild(self):
        self.rig.needs_rebuild(CAPTURER, "a stored property was added")
        self.insert()
        self.assertEqual((self.reloads(), self.e.routes.needs_rebuild), ([VIEW], {CAPTURER: "a stored property was added"}))

    def test_on_disk_with_its_own_file_waiting_does_not_reset_for_the_extra_file_alone(self):
        self.rig.needs_rebuild(VIEW)
        self.outside(VIEW)
        self.assertEqual((self.reloads(), self.asked()), ([CAPTURER], []))

    @splice
    def test_value_whose_extra_file_fails_to_reload_says_so_and_does_not_reset(self):
        self.rig.inject.answers[CAPTURER] = "error"
        row = self.value()
        self.assertEqual((row["ok"], row["result"], self.asked()), (False, "error", []))
        self.assertIn("didn't reload", row["line"])


    def test_restore_reloads_the_extra_files(self):
        self.undo()
        self.assertEqual(self.reloads(), [VIEW, CAPTURER])


# MARK: Step 7, "the code names": what is written out keeps its name

class WrittenNames(Base):
    """`routes.needs_rebuild` was `routes.held`. The status answer's `held` key, and a panel row's `result: "held"`, are
    written out (rule 64: `tools/queue-check` reads both), so they keep the old word."""

    @splice
    def test_a_file_waiting_for_a_rebuild_is_in_the_status_answers_held_key(self):
        self.rig.needs_rebuild(VIEW, "a stored property was added")
        row = self.value()
        self.assertEqual(row["result"], "held")
        self.assertEqual(self.e.routes.status()["held"], {VIEW: "a stored property was added"})
        self.assertNotIn("needs_rebuild", self.e.routes.status())


# MARK: §2, "Stale module"

class StaleModule(Base):
    """A reload InjectionNext answers with `dlopen failed` ("symbol not found"): a module in the app is older than the
    change. Spec 4.10: it waits for a Rebuild, never for Claude."""

    def assert_waits(self, rel: str, row: dict) -> None:
        self.assertIn(rel, self.e.routes.needs_rebuild)
        self.assertEqual((row["ok"], row["result"]), (True, "held"))
        self.assertTrue(row["line"].startswith("Landed in your files: "), row["line"])
        self.assertIn("Needs a rebuild", row["line"])

    @splice
    def test_value_with_a_stale_module_waits_for_a_rebuild(self):
        """probe 9"""
        self.rig.inject.answers[VIEW] = "dlopen"
        self.assert_waits(VIEW, self.value())

    @splice
    def test_insert_with_a_stale_module_waits_for_a_rebuild(self):
        self.rig.inject.answers[VIEW] = "dlopen"
        self.assert_waits(VIEW, self.insert())

    @splice
    def test_remove_with_a_stale_module_waits_for_a_rebuild(self):
        self.rig.inject.answers[VIEW] = "dlopen"
        self.assert_waits(VIEW, self.remove())

    @splice
    def test_metric_whose_own_file_is_stale_waits_for_a_rebuild(self):
        """probe 10"""
        self.rig.inject.answers[DECL] = "dlopen"
        self.assert_waits(DECL, self.metric())

    @splice
    def test_metric_with_a_stale_reader_waits_for_a_rebuild(self):
        self.rig.inject.answers[READER_A] = "dlopen"
        row = self.metric()
        self.assert_waits(READER_A, row)
        self.assertEqual(self.reloads(), [DECL, READER_A])  # the next reader isn't tried
        self.assertIn("Needs a rebuild", row["line"])

    @splice
    def test_a_stale_module_gives_outsides_reason_and_no_reset(self):
        """The reason is the one the outside path gives (STALE), and the screen isn't started again over a reload that failed."""
        self.rig.route.route = "reset"
        self.rig.route.reason = "a @State's starting value changed"
        self.rig.inject.answers[VIEW] = "dlopen"
        row = self.value()
        self.assertEqual(self.e.routes.needs_rebuild, {VIEW: STALE})
        self.assertIn(STALE, row["line"])
        self.assertEqual(self.asked(), [])
        self.assertEqual(self.e.routes.notices.visible()[-1]["files"], [VIEW])

    @splice
    def test_metric_whose_own_file_is_stale_tries_no_reader(self):
        self.rig.inject.answers[DECL] = "dlopen"
        row = self.metric()
        self.assertEqual((self.reloads(), row["readerReloads"], self.e.routes.needs_rebuild), ([DECL], [], {DECL: STALE}))

    @splice
    def test_metric_with_a_stale_reader_waits_whole(self):
        """Rule 65: the declaration has reloaded and can't be taken back; with the reader that failed and the one after
        it, which wasn't tried, it waits for the Rebuild. The reason is outside's, as for the metric's own file."""
        self.rig.inject.answers[READER_A] = "dlopen"
        row = self.metric()
        self.assertEqual(self.e.routes.needs_rebuild, {DECL: STALE, READER_A: STALE, READER_B: STALE})
        self.assertIn(STALE, row["line"])
        self.assertIn(f"Needs a rebuild: `{READER_A}` reads `gap`, and {STALE}.", row["line"])  # S11-5
        again = self.rig.land(Change.metric(f"{DECL}:{DECL_LINE}", "gap", "12", "14", [READER_A, READER_B], {}))
        # Only the reader that failed is named: the other files wait because of it.
        self.assertIn(f"Needs a rebuild: `{READER_A}` ({STALE}) is waiting for one.", again["line"])

    @splice
    def test_metric_with_a_reader_that_fails_to_compile_holds_only_that_reader(self):
        """Only a stale module waits whole: an ordinary failure holds the reader that failed, as before."""
        self.rig.inject.answers[READER_A] = "error"
        row = self.metric()
        self.assertEqual(set(self.e.routes.needs_rebuild), {READER_A})
        self.assertIn("didn't reload", row["line"])

    def test_restore_of_a_metric_step_with_a_stale_reader_waits_whole(self):
        self.rig.inject.answers[READER_A] = "dlopen"
        self.undo_metric()
        self.assertEqual(self.e.routes.needs_rebuild, {DECL: STALE, READER_A: STALE, READER_B: STALE})

    @splice
    def test_metric_with_a_stale_second_reader_leaves_the_first_alone(self):
        self.rig.inject.answers[READER_B] = "dlopen"
        self.metric()
        self.assertEqual((self.reloads(), set(self.e.routes.needs_rebuild)), ([DECL, READER_A, READER_B], {DECL, READER_B}))

    @splice
    def test_a_rebuild_that_took_over_a_reader_adds_no_second_wait(self):
        self.rig.inject.answers[READER_A] = "silent"
        self.e.rebuild_waiting = lambda: True  # a Rebuild is already on its way
        row = self.metric()
        self.assertEqual(self.e.routes.needs_rebuild, {})
        self.assertEqual(row["readerReloads"][0]["result"], landing_mod.REBUILD_TOOK_OVER)

    def test_on_disk_with_a_stale_module_waits_for_a_rebuild(self):
        """probe 8"""
        self.rig.inject.answers[VIEW] = "dlopen"
        row = self.outside(VIEW)
        self.assertEqual(self.e.routes.needs_rebuild, {VIEW: STALE})
        self.assertEqual((row["result"], row["reloads"][0]["result"]), ("error", "needs rebuild"))
        self.assertEqual(self.e.routes.notices.visible()[-1]["files"], [VIEW])

    def test_restore_with_a_stale_module_waits_for_a_rebuild(self):
        self.rig.inject.answers[VIEW] = "dlopen"
        self.undo()
        self.assertEqual(self.e.routes.needs_rebuild, {VIEW: STALE})


# MARK: §2, "Reset"

class Reset(Base):
    def setUp(self):
        super().setUp()
        self.rig.route.route = "reset"
        self.rig.route.reason = "a @State's starting value changed"

    def resets(self, row: dict) -> None:
        self.assertEqual(self.asked(), ["reset"])
        self.assertEqual(row["reset"], True)

    @splice
    def test_value_resets_after_its_reload(self):
        """probe 5"""
        row = self.value()
        self.resets(row)
        self.assertTrue(row["line"].endswith(", then started this screen again"), row["line"])

    @splice
    def test_value_says_so_when_the_screen_does_not_start_again(self):
        self.rig.app.reset_ok = False
        row = self.value()
        self.assertEqual((row["ok"], row["reset"]), (True, False))
        self.assertTrue(row["line"].endswith("reloaded, but the screen didn't start again: "
                                             "the stand-in has no screen to start again"), row["line"])

    @splice
    def test_value_does_not_reset_when_its_reload_failed(self):
        self.rig.inject.answers[VIEW] = "error"
        self.value()
        self.assertEqual(self.asked(), [])

    @splice
    def test_insert_resets_after_its_reload(self):
        self.resets(self.insert())

    @splice
    def test_remove_resets_after_its_reload(self):
        self.resets(self.remove())

    @splice
    def test_metric_resets_after_its_reloads(self):
        """probe 6"""
        self.metric()
        self.assertEqual(self.asked(), ["reset"])

    @splice
    def test_metric_does_not_reset_when_a_reader_did_not_reload(self):
        self.rig.inject.answers[READER_A] = "error"
        self.metric()
        self.assertEqual(self.asked(), [])

    def test_on_disk_resets_after_all_its_reloads(self):
        """probe 7"""
        row = self.outside(VIEW, READER_A)
        self.resets(row)
        self.assertEqual(self.reloads(), [VIEW, READER_A])
        self.assertGreaterEqual(row["resetAt"], max(r["injectedAt"] for r in row["reloads"]))

    def test_on_disk_does_not_reset_when_a_reload_failed(self):
        self.rig.inject.answers[READER_A] = "error"
        row = self.outside(VIEW, READER_A)
        self.assertEqual((self.asked(), row["result"]), ([], "error"))

    def test_restore_resets_after_its_reload(self):
        self.resets(self.undo())


# MARK: §2, "Readers of a metric"

class Readers(Base):
    @splice
    def test_metric_reloads_the_declaration_then_each_reader_in_turn(self):
        row = self.metric()
        self.assertEqual(self.reloads(), [DECL, READER_A, READER_B])
        self.assertEqual([r["file"] for r in row["readerReloads"]], [READER_A, READER_B])
        self.assertEqual([r["result"] for r in row["readerReloads"]], ["injected", "injected"])
        self.assertTrue(row["line"].startswith(f"Landed in your files: {DECL}:{DECL_LINE}, 1 line changed, reloaded, "
                                               f"with 2 files that read it in "), row["line"])

    @splice
    def test_metric_with_no_readers(self):
        row = self.metric(readers=())
        self.assertEqual((self.reloads(), row["readerReloads"]), ([DECL], []))
        self.assertRegex(row["line"], rf"^Landed in your files: {DECL}:{DECL_LINE}, 1 line changed, reloaded in "
                                      r"\d+\.\d s$")

    @splice
    def test_metric_stops_at_a_reader_that_does_not_reload(self):
        """As the page sends it: the row names the metric (`originName`) and how often it's used."""
        self.rig.inject.answers[READER_A] = "error"
        row = self.metric(originName="M.gap")
        self.assertEqual(self.reloads(), [DECL, READER_A])
        self.assertEqual(row["line"], f"Landed in your files: {DECL}:{DECL_LINE} (`M.gap`, used 2 times), 1 line changed. "
                                      f"Needs a rebuild: `{READER_A}` reads `M.gap` and didn't reload.")

    @splice
    def test_metric_reader_line_with_no_origin_name(self):
        """The index can't name the metric when the row has no `originName`: the line then names the declaration's own name
        (S11-6), where it said `None` before (a step 1 finding)."""
        self.rig.inject.answers[READER_A] = "error"
        row = self.metric()
        self.assertEqual(row["line"], f"Landed in your files: {DECL}:{DECL_LINE}, 1 line changed. Needs a rebuild: "
                                      f"`{READER_A}` reads `gap` and didn't reload.")

    def test_on_disk_change_to_a_declaration_reloads_no_reader(self):
        """Item 7, outside's half: a kept limit (§1.2, Q7). Finding the readers would need SourceKit-LSP on every save."""
        self.outside(DECL)
        self.assertEqual(self.reloads(), [DECL])

    def test_restore_of_a_metric_step_reloads_its_readers(self):
        self.undo_metric()
        self.assertEqual(self.reloads(), [DECL, READER_A, READER_B])  # as the edit reloaded them (Q7)


# MARK: §2, "Row in edits.jsonl" (rule 64), and the lines

# Each kind's row as today's code writes it: every key, and the value where it doesn't depend on the clock or the load.
# A later step may add a key; it may not drop one or change one of these values.
ANY = object()  # a key that must be there, with any value (a time, a length of time, the load, or text checked elsewhere)
PANEL_ROW = {"file": VIEW, "lc": VIEW_AT, "field": "paddingTop", "from": "8", "to": "12", "returnAt": None,
             "receivedAt": ANY, "load": ANY, "new": "12", "changedLines": 1, "writtenAt": ANY, "spliceMs": ANY,
             "lineAt": 6, "guard": None, "guardMs": None, "route": "reload", "routeReason": "the stand-in's reason",
             "routeMs": 1, "genMs": 1, "genAt": ANY, "nudges": 0, "result": "injected", "ms": ANY,
             "injectedAt": ANY, "ok": True, "line": ANY, "queueWaitMs": ANY}
OUTSIDE_ROW = {"files": [VIEW], "by": "file change", "route": "reload", "routeReason": "the stand-in's reason",
               "routeMs": 1, "guard": None, "guardMs": None, "queued": None, "load": ANY, "result": "injected",
               "reloads": [{"file": VIEW, "genMs": 1, "genAt": ANY, "nudges": 0, "result": "injected", "ms": ANY,
                            "injectedAt": ANY}]}


class Rows(Base):
    def same_row(self, row: dict, want: dict) -> None:
        self.assertEqual(sorted(set(want) - set(row)), [], "a key of today's row is missing")
        for k, v in want.items():
            if v is ANY:
                continue
            if k == "reloads":
                self.assertEqual(len(row[k]), len(v))
                for got, exp in zip(row[k], v):
                    self.same_row(got, exp)
                continue
            self.assertEqual(row[k], v, k)

    @splice
    def test_value_row(self):
        row = self.value()
        self.same_row(row, PANEL_ROW)
        self.assertRegex(row["line"], rf"^Landed in your files: {VIEW}:6, 1 line changed, reloaded in \d+\.\d s$")

    @splice
    def test_insert_row(self):
        row = self.insert()
        self.same_row(row, {**PANEL_ROW, "field": "+opacity", "from": "—", "to": "0.5", "new": "0.5", "op": "insert",
                            "prop": "opacity", "spec": ANY, "reviewText": ANY, "lineAt": ANY})
        self.assertRegex(row["line"], rf"^Landed in your files: {VIEW}:\d+, 1 line changed, reloaded in \d+\.\d s$")

    @splice
    def test_remove_row(self):
        row = self.remove()
        self.same_row(row, {**PANEL_ROW, "field": "-padding", "from": ".padding(8)", "to": "—", "new": "—", "op": "remove",
                            "prop": "padding", "spec": REMOVE_SPEC, "reviewText": ANY, "lineAt": ANY})
        self.assertRegex(row["line"], rf"^Landed in your files: {VIEW}:\d+, 1 line changed, reloaded in \d+\.\d s$")

    @splice
    def test_metric_row(self):
        row = self.metric()
        # A metric's row has no `guardMs` or `routeMs` today (`_edit_decl` writes `guard` and `route` only).
        want = {k: v for k, v in PANEL_ROW.items() if k not in ("lineAt", "guardMs", "routeMs")}
        self.same_row(row, {**want, "file": DECL, "field": f"={DECL}:{DECL_LINE}:gap", "declaration": f"{DECL}:{DECL_LINE}",
                            "metric": "gap", "readers": [READER_A, READER_B], "readerReloads": ANY, "batchMs": ANY})

    @splice
    def test_panel_kinds_leave_the_row_and_the_line_to_edits_edit(self):
        """`Edits.edit` writes a panel row, and its line, after the Changes record and the pictures (plan §3)."""
        for land in (self.value, self.metric):
            off = self.rig.rows_size()
            land()
            self.assertEqual(self.rig.rows_since(off), [])
            self.assertEqual(self.e.lines, [])

    def test_on_disk_row_and_lines(self):
        off = self.rig.rows_size()
        row = self.outside(VIEW)
        self.same_row(row, OUTSIDE_ROW)
        self.assertEqual(self.rig.rows_since(off), [row])
        self.assertEqual([l["text"] for l in self.e.lines], [f"Reloaded {VIEW} after a change outside the panel (0.0 s)"])

    def test_on_disk_lines_in_module_order_with_a_failure(self):
        self.rig.inject.answers[READER_A] = "error"
        self.outside(VIEW, READER_A, READER_B)
        self.assertEqual([(l["text"], l["ok"]) for l in self.e.lines], [
            (f"Reloaded {VIEW} after a change outside the panel (0.0 s)", True),
            (f"{READER_A} changed outside the panel and didn't reload: no compile command for this file: it needs a "
             f"rebuild", False),
            (f"Reloaded {READER_B} after a change outside the panel (0.0 s)", True)])

    def test_on_disk_that_waits_for_a_rebuild(self):
        self.rig.scan.rebuild_reason = "`Sources/V.swift` builds a path to your app's data that no `dataRedirect` entry covers"
        row = self.outside(VIEW)
        self.same_row(row, {**{k: v for k, v in OUTSIDE_ROW.items() if k != "reloads"}, "result": "held",
                            "route": "rebuild", "routeReason": self.rig.scan.rebuild_reason, "routeMs": 1, "guard": "stand-in-scan"})
        self.assertEqual(self.reloads(), [])
        self.assertEqual([l["text"] for l in self.e.lines], [
            f"{VIEW} changed outside the panel. " + NEEDS_REBUILD.format(reason=self.rig.scan.rebuild_reason,
                                                                         screen="its first screen")])

    def test_restore_row_and_lines(self):
        off = self.rig.rows_size()
        row = self.undo()
        self.same_row(row, {**OUTSIDE_ROW, "queued": ANY})
        self.assertEqual(list(row["queued"]), [VIEW])
        self.assertEqual(self.rig.rows_since(off), [row])
        self.assertEqual([l["text"] for l in self.e.lines], [
            UNDONE.format(files=f"`{VIEW}`"), f"Reloaded {VIEW} after the undo (0.0 s)"])  # S11-7

    def test_restore_that_fails_to_reload_says_so_in_its_own_words(self):
        self.rig.inject.answers[VIEW] = "error"
        self.undo()  # S11-8
        self.assertEqual([(l["text"], l["ok"]) for l in self.e.lines], [
            (UNDONE.format(files=f"`{VIEW}`"), True),
            (f"{VIEW} didn't reload after the undo: no compile command for this file: it needs a rebuild", False)])

    def test_restore_that_waits_for_a_rebuild_says_the_rebuild_line_alone(self):
        """S11-9, and S11-1's file name: a reader of the metric step already waits, so the Undo waits whole."""
        self.step(DECL, readers=[READER_A, READER_B], declaration=f"{DECL}:{DECL_LINE}", metric="gap")
        self.rig.needs_rebuild(READER_A, "a stored property was added")
        self.rig.land(Change.restore(self.rig.undo.state()))
        self.assertEqual([l["text"] for l in self.e.lines][1:], [NEEDS_REBUILD.format(
            reason=f"`{READER_A}` (a stored property was added) is waiting for one", screen="its first screen")])

    def test_restore_of_a_metric_step_row(self):
        """The declaration's reload, then its readers', each one at a time (item 7's Undo half, `Readers`). The lines name
        the declaration only, as for any change outside the panel."""
        row = self.undo_metric()
        self.same_row(row, {**OUTSIDE_ROW, "files": [DECL], "queued": ANY,
                            "reloads": [{**OUTSIDE_ROW["reloads"][0], "file": DECL}]})
        self.assertEqual((row["readers"], [(r["file"], r["result"]) for r in row["readerReloads"]]),
                         ([READER_A, READER_B], [(READER_A, "injected"), (READER_B, "injected")]))
        self.assertEqual([l["text"] for l in self.e.lines], [
            UNDONE.format(files=f"`{DECL}`"), f"Reloaded {DECL} after the undo (0.0 s)"])  # S11-7


# MARK: the module's own surface

class Interface(unittest.TestCase):
    def test_a_metric_takes_its_readers_and_its_declaration_s_place(self):
        c = Change.metric(f"{DECL}:{DECL_LINE}", "gap", "8", "12", [READER_A], {"receivedAt": 1})
        self.assertEqual((c.kind, c.rel, c.line, c.name, c.readers), ("metric", DECL, DECL_LINE, "gap", (READER_A,)))

    def test_only_a_metric_has_readers(self):
        for c in (Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", {}), Change.insert(VIEW, VIEW_AT, {}, {}),
                  Change.remove(VIEW, VIEW_AT, {}, {}), Change.on_disk([]), Change.restore(None)):
            self.assertEqual(c.readers, ())

    def test_the_caller_s_row_is_its_own(self):
        row = {"receivedAt": 1}
        Change.value(VIEW, VIEW_AT, "paddingTop", "8", "12", row).row["x"] = 1
        self.assertEqual(row, {"receivedAt": 1})

    def test_an_unknown_kind_is_refused(self):
        rig_landing = landing_mod.Landing(None, None, data_guard=None, classify=None, inject=None, app=None)
        with self.assertRaises(ValueError):
            rig_landing.land(Change("paste"))

    def test_production_has_the_four_seams(self):
        h, e = object(), object()
        landing = landing_mod.production(h, e)
        self.assertIsInstance(landing.data_guard, landing_mod.DataScan)
        self.assertIsInstance(landing.classify, landing_mod.RouteClassifier)
        self.assertIsInstance(landing.inject, landing_mod.InjectionNext)
        self.assertIsInstance(landing.app, landing_mod.App)


# MARK: moved from test_rebuild_reload.py (a review, finding 1)

QUICK_S = 2.0  # the Rebuild's lock comes in well under the nudge's own 3 s and far under FAILSAFE_S


class ReloadWaitsAndARebuild(Base):
    """The one place these tests reach under `land`: they call its reload (`Landing._reload`) and `Edits`'s Rebuild flag
    straight, as they did in `test_rebuild_reload.py` (step 1 moves them as they were).

    `swift-live-edit rebuild` takes `Edits.lock`, which a reload holds while it waits for InjectionNext. A reload InjectionNext
    never answers held it for FAILSAFE_S (ten minutes), so the Rebuild waited as long. A Rebuild (from the command line or
    the page) now ends a pending reload's wait, then runs with the lock held. The app's log is a file nothing writes to
    unless a test does."""

    def setUp(self):
        super().setUp()
        self.rig.write(VIEW, 'Text("new")\n')
        self.rig.inject.answers[VIEW] = "silent"
        self.saved = self.rig.set_failsafe(8.0)  # so a run that is still red doesn't leave a thread waiting ten minutes
        self.order: list[tuple[str, float]] = []

    def tearDown(self):
        self.rig.set_failsafe(self.saved)
        super().tearDown()

    def reload_now(self) -> dict:
        return self.rig.landing._reload(self.rig.ctx, VIEW, 3, {}, {}, time.time())

    def start_reload(self) -> dict:
        """A reload as the apply queue's worker runs one: under the lock, from the moment the copy file is written."""
        box: dict = {}

        def run():
            with self.e.lock:
                box["result"] = self.reload_now()
                self.order.append(("reload returned", time.time()))
        t = threading.Thread(target=run, daemon=True)
        t.start()
        box["thread"] = t
        end = time.time() + 2
        while VIEW not in self.reloads() and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.3)  # into the wait for InjectionNext
        return box

    def inject_soon(self, after: float = 0.2) -> None:
        """InjectionNext answering: the lines the app's log gets when a reload lands."""
        def inject():
            time.sleep(after)
            self.rig.inject.append("Recompiling V.swift\n[live-edit] injected generation 9\n")
        threading.Thread(target=inject, daemon=True).start()

    def cli_rebuild(self, rebuild: bool = True) -> dict:
        box: dict = {}

        def run_setup(wt, rebuild=False, force=False):
            self.order.append(("setup began", time.time()))
            box["locked"] = self.e.lock.locked()
            box["copy"] = (self.rig.copy / VIEW).read_text()
            return {"ok": True, "rebuild": rebuild}

        def run():
            t0 = time.time()
            with mock.patch.object(self.rig.h, "run_setup", run_setup):
                box["out"] = self.rig.h.run_setup_holding_copy(self.rig.wt, rebuild=rebuild)
            box["s"] = time.time() - t0
        t = threading.Thread(target=run, daemon=True)
        t.start()
        t.join(QUICK_S + 1)
        box["finished"] = not t.is_alive()
        return box

    def test_a_cli_rebuild_does_not_wait_behind_a_reload_injectionnext_never_answers(self):
        reload = self.start_reload()
        rebuild = self.cli_rebuild()
        self.assertTrue(rebuild["finished"], "the Rebuild still waits for the reload's lock")
        self.assertLess(rebuild["s"], QUICK_S)
        self.assertEqual(rebuild["out"], {"ok": True, "rebuild": True})
        self.assertTrue(rebuild["locked"])  # the setup ran with the copy held
        reload["thread"].join(2)
        result = reload["result"]["result"]
        self.assertNotEqual(result, "injected")  # never a false success
        self.assertEqual(result, landing_mod.REBUILD_TOOK_OVER)
        self.assertEqual([what for what, _ in self.order], ["reload returned", "setup began"])  # one writer at a time
        self.assertEqual(rebuild["copy"], 'Text("new")\n')  # the copy holds the reload's whole file

    def test_a_reload_that_lands_with_no_rebuild_waiting_is_unchanged(self):
        self.inject_soon()
        with self.e.lock:
            out = self.reload_now()
        self.assertEqual(out["result"], "injected")
        self.assertFalse(self.e.lock.locked())

    def test_after_the_rebuild_a_reload_waits_again(self):
        self.start_reload()
        self.assertTrue(self.cli_rebuild()["finished"])
        self.rig.write(VIEW, 'Text("newer")\n')
        self.inject_soon()
        with self.e.lock:
            out = self.reload_now()
        self.assertEqual(out["result"], "injected")  # the Rebuild's call to end the wait doesn't outlive it

    def test_a_reload_that_landed_says_so_though_a_rebuild_waits(self):
        """Code review: the Rebuild's call was looked at before the log, so a reload that had landed read as not reloaded."""
        self.rig.inject.answers[VIEW] = "injected"  # InjectionNext answers before the reload's first look
        self.e._rebuilds_waiting = 1  # and a Rebuild starts waiting at the same moment
        try:
            with self.e.lock:
                out = self.reload_now()
        finally:
            self.e._rebuilds_waiting = 0
        self.assertEqual(out["result"], "injected")

    def test_a_start_does_not_end_a_reload(self):
        """Code review: `swift-live-edit start` reaches the same path and may build nothing (the app already runs its build), so
        it waits for the lock as before and the reload goes on to land."""
        reload = self.start_reload()
        start = self.cli_rebuild(rebuild=False)
        self.assertFalse(start["finished"])  # still waiting behind the reload
        self.inject_soon(0)
        reload["thread"].join(3)
        self.assertEqual(reload["result"]["result"], "injected")
        end = time.time() + 2
        while "out" not in start and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(start["out"], {"ok": True, "rebuild": False})
        self.assertEqual([what for what, _ in self.order], ["reload returned", "setup began"])

    def test_the_page_s_rebuild_ends_it_the_same_way(self):
        """routes.Routes.rebuild takes the copy through `holding_copy()`, as the command line does."""
        reload = self.start_reload()
        t0 = time.time()
        with self.e.holding_copy():
            took = time.time() - t0
        self.assertLess(took, QUICK_S)
        reload["thread"].join(2)
        self.assertEqual(reload["result"]["result"], landing_mod.REBUILD_TOOK_OVER)

    def test_a_stale_module_reads_as_needs_rebuild(self):
        self.rig.inject.answers[VIEW] = "dlopen"
        with self.e.lock:
            out = self.reload_now()
        self.assertEqual(out["result"], "needs rebuild")
        self.assertTrue(any("dlopen failed" in l for l in out["errors"]), out)

    def test_an_app_that_is_not_running_is_not_waited_for(self):
        self.rig.inject.up = False
        self.assertEqual(self.reload_now(), {"result": "app not running", "ms": 0})
        self.assertEqual(self.reloads(), [])


class SavesOutsideTheCopy(Base):
    """InjectionNext watches all of `~/Library/Developer` and fails on the Swift files other programs save there. Seen at
    slice 11's gate (22 Dec 2026): such a failure was taken for the reader being reloaded, so the metric stopped there and
    asked for a Rebuild. The lines themselves are tested in `test_injection_log.py`."""

    def setUp(self):
        super().setUp()
        self.addCleanup(self.rig.set_failsafe, self.rig.set_failsafe(8.0))

    def answer_with(self, rel: str, *parts: str) -> None:
        """InjectionNext's answer for `rel`: each part of the log, a moment after the last."""
        self.rig.inject.answers[rel] = "silent"
        real = self.rig.inject.nudge

        def nudge(copy_file, log, off, give_way=None):
            out = real(copy_file, log, off, give_way=give_way)
            if str(copy_file) == str(self.rig.copy / rel):
                def write():
                    for part in parts:
                        self.rig.inject.append(part)
                        time.sleep(0.25)
                threading.Thread(target=write, daemon=True).start()
            return out
        self.rig.inject.nudge = nudge

    def reload(self) -> dict:
        self.rig.write(VIEW, 'Text("new")\n')
        with self.e.lock:
            return self.rig.landing._reload(self.rig.ctx, VIEW, 3, {}, {}, time.time())

    LANDED = "[live-edit] injected generation 9\n"

    @splice
    def test_metric_readers_go_on_past_a_save_outside_the_copy(self):
        self.answer_with(READER_A, no_command(OUTSIDE), recompiling("ReaderA.swift") + self.LANDED)
        row = self.metric()
        self.assertEqual(self.reloads(), [DECL, READER_A, READER_B])
        self.assertTrue(row["ok"], row["line"])
        self.assertEqual(self.e.routes.needs_rebuild, {})

    def test_the_reload_lands_after_a_save_outside_the_copy(self):
        self.answer_with(VIEW, no_command(OUTSIDE), no_command("/elsewhere/B.swift"), self.LANDED)
        self.assertEqual(self.reload()["result"], "injected")

    def test_the_worktree_s_own_file_is_outside_the_copy(self):
        """A worktree under `~/Library/Developer`: InjectionNext tries the real file too, beside the copy's."""
        self.answer_with(VIEW, no_command(self.rig.wt / VIEW), self.LANDED)
        self.assertEqual(self.reload()["result"], "injected")

    def test_a_real_failure_after_one_outside_is_still_an_error(self):
        self.answer_with(VIEW, no_command(OUTSIDE),
                     recompiling("V.swift") + f"{self.rig.copy / VIEW}:1:1: error: cannot find 'x' in scope\n" + FAILED)
        out = self.reload()
        self.assertEqual((out["result"], out["errors"]),
                         ("error", [f"{self.rig.copy / VIEW}:1:1: error: cannot find 'x' in scope"]))

    def assert_no_command_is_an_error(self, path: Path) -> None:
        self.answer_with(VIEW, no_command(path))
        out = self.reload()
        self.assertEqual(out["result"], "error")
        self.assertIn(str(path), out["errors"][0])

    def test_the_copy_s_own_file_with_no_command_is_an_error(self):
        self.assert_no_command_is_an_error(self.rig.copy / VIEW)

    def test_the_copy_s_own_file_by_its_real_path_is_an_error(self):
        """The scratch folder is under /var, a symlink to /private/var; InjectionNext names real paths."""
        self.assert_no_command_is_an_error(Path(os.path.realpath(self.rig.copy / VIEW)))

    def test_a_failure_that_names_no_file_is_an_error(self):
        self.answer_with(VIEW, HINTS + FAILED)
        self.assertEqual(self.reload()["result"], "error")

    def test_a_stale_module_beside_a_save_outside_still_needs_a_rebuild(self):
        self.answer_with(VIEW, no_command(OUTSIDE) + recompiling("V.swift") + DLOPEN_LINE)
        out = self.reload()
        self.assertEqual((out["result"], out["errors"]), ("needs rebuild", [DLOPEN_LINE.strip()]))


if __name__ == "__main__":
    unittest.main()
