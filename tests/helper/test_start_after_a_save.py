"""`swift-live-edit start` when Swift files changed since the last build (the user chose to build again, 24 Dec
2026). With nothing else out of date it opened the last build as it was. On a worktree the watcher doesn't know yet, the edits
made since that build were then never noticed.

The setup is the real one, with the stand-ins of `test_save_during_rebuild`; a relaunch is a stand-in too, and no app is started."""

import unittest
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.landing_support import READER_B, SOURCES, VIEW
from tests.helper.test_save_during_rebuild import BODY, STATE, Base
from helper import daemon, setup as setup_mod

OUTSIDE = "Packages/Kit/Kit.swift"  # built into the app, and outside the tag scope the watcher looks at


class StartAfterASave(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(setup_mod, "relaunch", lambda *a, **k: (
            {"ok": True, "kind": "relaunch", "steps": [{"step": "launch", "ok": True}]}, None))
        p.start()
        self.addCleanup(p.stop)

    def start(self) -> dict:
        return self.h.run_setup_holding_copy(self.rig.wt)

    def write(self, rel: str, text: str) -> None:
        p = self.rig.wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def assert_builds(self) -> None:
        row = self.start()
        self.assertEqual((row["ok"], row["kind"], row["stale"]), (True, "setup", ["Swift files changed"]))

    def assert_opens_the_last_build(self) -> None:
        row = self.start()
        self.assertEqual((row["ok"], row["kind"], row["stale"]), (True, "relaunch", []))

    def forget_the_tree(self) -> None:
        """A helper that has just started, or a worktree it switches to."""
        self.e.known, self.e.mtimes, self.e.known_root = {}, {}, None

    def test_with_nothing_changed_it_opens_the_last_build(self):
        self.cli_rebuild()
        self.assert_opens_the_last_build()

    def test_a_save_since_the_build_is_built(self):
        for known in (True, False):
            with self.subTest(known=known):
                self.route_layout_changes()
                self.cli_rebuild()
                self.write(VIEW, STATE)
                if not known:
                    self.forget_the_tree()
                self.assert_builds()
                self.assertEqual((self.rig.copy / VIEW).read_text(), STATE)
                self.look()
                self.assertEqual(self.routes.needs_rebuild, {})
                self.assert_opens_the_last_build()
            self.doCleanups()
            self.setUp()

    def test_a_build_that_failed_in_between_is_built_again(self):
        """Also when the save is put back: the copy is the failed build's by then, not the last good one's."""
        for text in (STATE, SOURCES[VIEW]):
            with self.subTest(put_back=text != STATE):
                self.cli_rebuild()
                self.write(VIEW, STATE)
                self.build_fails = True
                self.cli_rebuild()
                self.build_fails = False
                self.write(VIEW, text)
                self.assert_builds()
            self.doCleanups()
            self.setUp()

    def test_a_start_whose_build_fails_opens_nothing_and_builds_again_next_time(self):
        self.cli_rebuild()
        self.write(VIEW, STATE)
        self.build_fails = True
        row = self.start()
        self.assertEqual((row["ok"], row["kind"]), (False, "setup"))
        self.build_fails = False
        self.assert_builds()

    def test_a_file_added_or_removed_counts(self):
        self.cli_rebuild()
        self.write("Sources/New.swift", "import SwiftUI\n")
        self.assert_builds()
        (self.rig.wt / READER_B).unlink()
        self.assert_builds()

    def test_every_swift_file_the_copy_takes_counts(self):
        """Not only those the watcher looks at, nor only those the index reads (it leaves out what looks like a test)."""
        ignored, linked = "Secrets.swift", "Sources/Linked.swift"
        (self.rig.wt / ".gitignore").write_text(ignored + "\n")
        self.rig.ctx.config.copy_extra = [ignored, "Local.xcconfig"]
        target = self.rig.root / "Shared.swift"
        target.write_text("let shared = 0\n")
        (self.rig.wt / linked).symlink_to(target)
        self.cli_rebuild()
        self.assert_opens_the_last_build()
        for rel in (OUTSIDE, "Sources/Contests/Contest.swift", ignored, linked):
            with self.subTest(file=rel):
                self.write(rel, "public let one = 1\n")
                self.assert_builds()
                self.assert_opens_the_last_build()

    def test_a_copy_that_no_longer_holds_the_built_text_is_built(self):
        """An edit reloaded into the app, and put back while nothing watched: the copy still has the edit."""
        self.cli_rebuild()
        (self.rig.copy / VIEW).write_text(BODY)
        self.assert_builds()
        self.assertEqual((self.rig.copy / VIEW).read_text(), SOURCES[VIEW])

    def test_a_build_that_never_opened_is_built_again(self):
        """Opened as the last build, it wouldn't be taken as known: a save it has would ask for a Rebuild."""
        self.route_layout_changes()
        self.cli_rebuild()
        self.write(VIEW, STATE)
        with mock.patch.object(setup_mod, "launch", side_effect=RuntimeError("the app didn't open")):
            self.assertFalse(self.start()["ok"])
        self.assert_builds()
        self.look()
        self.assertEqual(self.routes.needs_rebuild, {})

    def test_a_save_that_was_undone_does_not_count(self):
        self.cli_rebuild()
        self.write(VIEW, STATE)
        self.write(VIEW, SOURCES[VIEW])
        self.assert_opens_the_last_build()

    def test_a_save_during_the_build_is_built_by_the_next_start(self):
        for when in ("after the copy", "build", "relink", "at the window"):
            with self.subTest(when=when):
                self.saves = {when: [(VIEW, BODY)]}
                self.cli_rebuild()
                self.saves = {}
                self.assert_builds()
            self.doCleanups()
            self.setUp()

    def test_a_file_saved_during_every_copy_is_built_by_the_next_start(self):
        """The copy may hold the text from before its last save."""
        self.while_copying = [BODY + f"// {n}\n" for n in range(setup_mod.COPY_TRIES)]
        self.cli_rebuild()
        self.assert_builds()

    def test_a_build_from_before_the_files_were_recorded_is_built_once(self):
        self.assert_builds()
        self.assert_opens_the_last_build()

    def test_files_that_cannot_be_listed_are_built(self):
        """Nothing says the last build has them."""
        self.cli_rebuild()
        with mock.patch.object(setup_mod, "swift_files", lambda ctx: []):
            self.assertTrue(setup_mod.swift_changed(self.rig.ctx))

    def test_with_the_app_open_nothing_is_built(self):
        """Its edits since the build were reloaded into it, or are held, or wait on the page for a Rebuild."""
        self.cli_rebuild()
        self.write(VIEW, BODY)
        with mock.patch.object(daemon.appctl, "running", lambda paths: {"pid": 4242}):
            row = self.start()
        self.assertEqual((row["kind"], row["stale"]), ("already running", []))


if __name__ == "__main__":
    unittest.main()
