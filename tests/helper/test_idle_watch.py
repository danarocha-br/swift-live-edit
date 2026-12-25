"""The real-tree watcher while nothing happens: it read `live-edit.json` and worked out the project's facts at every look,
four times a second. A pass now does that only after a change to a file it depends on, and at the listing of the tree. What it
notices stays as it was, and when too, but for what `setup.files_read` leaves out: that waits for the listing, or the next
change to a Swift file.

A scratch copy of the sample app and a scratch home. Xcode and SwiftPM are stand-ins; nothing is built or launched."""
from __future__ import annotations

import json
import os
import resource
import select
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import sample_app, support  # noqa: F401
from helper import edits, setup
from helper.edits import COMPARE_S, LIST_S, Edits
from helper.paths import Paths
from helper.reasons import Refusal
from helper.routes import BranchWatch
from helper.touched import Touched

ROW = "Ordinary/NoteRow.swift"
CONFIG = {"schema": 1, "entryPoints": [], "data": {"redirect": "home", "file": "default.store"}}
SETTINGS = {"PRODUCT_TYPE": "com.apple.product-type.application", "TARGET_NAME": "Ordinary", "PRODUCT_NAME": "Ordinary",
            "PRODUCT_BUNDLE_IDENTIFIER": sample_app.BUNDLE_ID, "SUPPORTED_PLATFORMS": "macosx",
            "CODE_SIGN_ENTITLEMENTS": "Ordinary/Ordinary.entitlements"}
XCCONFIG = '\t\tAAAAAAAAAAAAAAAAAAAAAAAA /* Extra.xcconfig */ = {' \
           'isa = PBXFileReference; path = Extra.xcconfig; sourceTree = SOURCE_ROOT; };\n'


class Base(unittest.TestCase):
    """The sample app under a watcher that has gone idle."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.paths = Paths(home=self.tmp / "home", plugin_data=self.tmp / "data")
        self.root = self.app("one")
        self.asked: list[str] = []  # what Xcode and SwiftPM were asked
        self.reads = 0  # how often the project was read
        self.batches: list[list[dict]] = []
        self.e = Edits(SimpleNamespace(paths=self.paths, worktree=self.root, setup={"running": False}, log=lambda *a, **k: None))
        self.addCleanup(self.e.touched.close)
        self.e.ctx = self.ctx
        self.e.ensure_index = lambda ctx: SimpleNamespace(start=lambda: None)
        self.held: list[str] = []  # what a turn holds: a new build leaves it to the queue (`ApplyQueue.new_build`)
        self.e.queue = SimpleNamespace(add_files=self.batches.append, new_build=self.new_build)
        self.settle()

    def app(self, name: str) -> Path:
        root = sample_app.make(None, self.tmp / name)
        pbx = root / sample_app.PROJECT
        pbx.write_text(pbx.read_text().replace("/* Begin PBXFileReference section */\n",
                                               "/* Begin PBXFileReference section */\n" + XCCONFIG, 1))
        (root / "Extra.xcconfig").write_text("A = 1\n")
        (root / "Ordinary/Ordinary.entitlements").write_text('<plist version="1.0"><dict/></plist>')
        (root / "live-edit.json").write_text(json.dumps(CONFIG))
        subprocess.run(["/usr/bin/git", "-C", str(root), "init", "-q"], check=True)
        gen = self.paths.gen_state_dir(root)
        gen.mkdir(parents=True)
        (gen / "options.json").write_text(json.dumps({"tagInclude": ["Ordinary/**", "Packages/**"]}))
        return root

    def new_build(self, known, on_disk) -> list[str]:
        return [rel for rel in self.held if on_disk(rel) != known.get(rel)]

    def run_tool(self, argv, **kw):
        self.asked.append("xcode" if "-showBuildSettings" in argv else "swiftpm")
        if self.asked[-1] == "xcode":
            return SimpleNamespace(returncode=0, stdout=json.dumps([{"target": "Ordinary", "buildSettings": SETTINGS}]), stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    def ctx(self):
        self.reads += 1
        return setup.context(self.paths, self.e.h.worktree, run=self.run_tool)

    def settle(self):
        for _ in range(4):
            self.e.watch_once()
        self.reads = 0
        self.asked.clear()

    def queued(self) -> list[str | None]:
        return [item["new"] for batch in self.batches for item in batch]

    def touch(self, rel: str, text: str = "\n") -> None:
        with open(self.root / rel, "a") as f:
            f.write(text)
        self.later(self.root / rel)

    def later(self, path: Path) -> None:
        st = path.stat()
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # never the same time as the last write

    def compared(self, passes: int = 1) -> int:
        """How many file times that many passes compare."""
        with mock.patch.object(edits, "_mtime", wraps=edits._mtime) as mtime:
            for _ in range(passes):
                self.e.watch_once()
        return mtime.call_count


class IdleWatch(Base):
    # MARK: idle

    def test_passes_with_nothing_changed_do_not_read_the_project(self):
        for _ in range(20):
            self.assertEqual(self.e.watch_once(), 0)
        self.assertEqual((self.reads, self.asked, self.batches), (0, [], []))

    # MARK: what is still noticed

    def test_an_edited_file_is_queued_with_both_sides_on_a_project_read_now(self):
        old = (self.root / ROW).read_text()
        self.touch(ROW, "// more\n")
        self.assertEqual(self.e.watch_once(), 1)
        [[item]] = self.batches
        self.assertEqual((item["rel"], item["old"], item["new"]), (ROW, old, old + "// more\n"))
        self.assertEqual(self.reads, 1)
        self.assertEqual(self.e.watch_once(), 0)

    def test_a_deleted_file_is_queued(self):
        (self.root / ROW).unlink()
        self.assertEqual(self.e.watch_once(), 1)
        self.assertIsNone(self.batches[0][0]["new"])

    def test_each_file_the_facts_come_from_is_read_again(self):
        for rel in ("live-edit.json", sample_app.PROJECT, "Extra.xcconfig", "Ordinary/Ordinary.entitlements",
                    "Packages/Design/Package.swift"):
            with self.subTest(rel):
                self.settle()
                self.later(self.root / rel)
                self.e.watch_once()
                self.assertGreaterEqual(self.reads, 1)

    def test_a_named_config_file_that_appears_is_seen(self):
        (self.root / "Extra.xcconfig").unlink()
        self.settle()
        (self.root / "Extra.xcconfig").write_text("A = 2\n")
        self.e.watch_once()
        self.assertIn("xcode", self.asked)

    def test_a_changed_project_is_asked_about_before_the_next_edit_needs_it(self):
        self.touch(sample_app.PROJECT)
        self.e.watch_once()
        self.assertIn("xcode", self.asked)

    def test_a_file_changed_while_the_project_is_read_is_read_again(self):
        real = self.e.ctx

        def changed_meanwhile():
            ctx = real()
            self.later(self.root / "live-edit.json")
            self.e.ctx = real
            return ctx

        self.e.ctx = changed_meanwhile
        self.later(self.root / "live-edit.json")
        self.e.watch_once()
        self.reads = 0
        self.e.watch_once()
        self.assertEqual(self.reads, 1)

    def test_a_broken_config_stops_every_pass_and_loses_no_edit(self):
        good = (self.root / "live-edit.json").read_text()
        (self.root / "live-edit.json").write_text("{")
        self.touch(ROW)
        for _ in range(3):
            with self.assertRaises(Refusal):
                self.e.watch_once()
        self.assertEqual(self.batches, [])
        (self.root / "live-edit.json").write_text(good)
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_switch_to_another_worktree_rereads_the_tree(self):
        two = self.app("two")
        (two / ROW).write_text("// two\n")
        self.e.h.worktree = two
        self.assertEqual(self.e.watch_once(), 0)
        self.assertEqual((self.e.known_root, self.e.known[ROW]), (two, "// two\n"))
        self.assertEqual(self.batches, [])
        (two / ROW).write_text("// two, edited\n")
        self.later(two / ROW)
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_worktree_a_rebuild_reread_first_has_its_own_project_read(self):
        two = self.app("two")
        self.e.h.worktree = two
        self.e.reread_tree(self.ctx())
        self.e.listed_at = time.time()
        self.settle()
        self.later(two / "live-edit.json")
        self.e.watch_once()
        self.assertEqual(self.reads, 1)

    def test_a_new_file_is_found_by_the_listing_of_the_tree(self):
        (self.root / "Ordinary/New.swift").write_text("// new\n")
        self.assertEqual(self.e.watch_once(), 0)
        self.e.listed_at -= LIST_S + 1
        self.assertEqual(self.e.watch_once(), 1)
        self.assertEqual((self.batches[0][0]["rel"], self.batches[0][0]["old"]), ("Ordinary/New.swift", None))

    def test_the_listing_reads_the_project_too(self):
        """A folder that comes or goes (a second project, a package's target) changes the facts and no file watched here."""
        self.e.listed_at -= LIST_S + 1
        self.e.watch_once()
        self.assertEqual(self.reads, 1)

    # MARK: the system says which file was touched, so a pass without a touch compares no times at all

    def test_passes_with_nothing_touched_compare_no_file_times(self):
        self.assertEqual(self.compared(passes=5), 0)

    def test_every_way_of_saving_is_seen_at_the_next_pass_time_after_time(self):
        row = self.root / ROW

        def in_place(text):
            row.write_text(text)

        def replaced(text):
            new = row.with_name("new.tmp")
            new.write_text(text)
            new.replace(row)

        def renamed_away_first(text):
            row.rename(row.with_name("old.tmp"))
            row.write_text(text)

        for i, save in enumerate([in_place, in_place, replaced, replaced, renamed_away_first, in_place]):
            with self.subTest(save=save.__name__, i=i):
                self.batches.clear()
                save(f"// {i}\n")
                self.e.watch_once()
                self.assertEqual(self.queued(), [f"// {i}\n"])
                self.e.watch_once()

    def test_a_file_the_listing_found_is_followed_from_then_on(self):
        new = self.root / "Ordinary/New.swift"
        new.write_text("// 1\n")
        self.e.look(self.e.ctx(), list_new=True)  # a turn's Stop, from another thread
        self.batches.clear()
        self.e.watch_once()
        new.write_text("// 2\n")
        self.e.watch_once()
        self.assertEqual(self.queued(), ["// 2\n"])

    def test_a_save_the_system_did_not_tell_of_is_seen_by_the_whole_comparison(self):
        with mock.patch.object(self.e.touched, "check", return_value=False):
            (self.root / ROW).write_text("// untold\n")
            self.e.watch_once()
            self.assertEqual(self.batches, [])
            self.e.compared_at -= COMPARE_S
            self.e.watch_once()
        self.assertEqual(len(self.batches), 1)

    def test_with_too_few_open_files_allowed_every_pass_compares(self):
        with mock.patch("helper.touched.resource.getrlimit", return_value=(256, 256)):
            self.e.touched.close()
            self.e.compared_at = 0.0
            self.assertGreater(self.compared(), 0)
            self.assertGreater(self.compared(), 0)
            (self.root / ROW).write_text("// few\n")
            self.e.watch_once()
        self.assertEqual(len(self.batches), 1)

    def test_a_save_a_reload_left_out_is_queued_at_the_next_pass(self):
        """`Landing._unlanded_layout` on a file the watcher's books have the time of, so nothing touches it any more."""
        self.e.known[ROW] = "// what the app has\n"
        self.assertEqual(self.e.watch_once(), 0)
        landing = self.e.landing
        landing.classify = lambda ctx, files: {"route": "rebuild", "reason": "a new stored property"}
        landing.data_guard = lambda ctx, files: None
        self.assertEqual(landing._unlanded_layout(self.ctx(), ROW), "a new stored property")
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_file_put_back_by_undo_is_followed_from_then_on(self):
        """Undo (`Landing._swap`) writes the file and the watcher's books itself, so the pass after it has nothing to find."""
        row, text = self.root / ROW, (self.root / ROW).read_text()
        row.unlink()
        for _ in range(3):
            self.e.watch_once()
        row.write_text(text)
        self.e.known[ROW], self.e.mtimes[ROW] = text, os.stat(row).st_mtime_ns
        self.assertEqual(self.e.watch_once(), 0)
        self.touch(ROW)
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_file_that_joins_while_the_times_are_compared_is_followed_from_then_on(self):
        """A turn's Stop lists the tree from another thread, right after this pass has chosen the files to follow."""
        new, follow = self.root / "Ordinary/New.swift", self.e.touched.follow

        def then_a_stop(paths):
            follow(paths)
            if not new.exists():
                new.write_text("// 1\n")
                self.e.look(self.e.ctx(), list_new=True)
        with mock.patch.object(self.e.touched, "follow", then_a_stop):
            self.later(self.root / ROW)  # something to compare for
            os.utime(self.root / ROW, ns=(self.e.mtimes[ROW],) * 2)  # and nothing changed
            self.e.watch_once()
        self.e.watch_once()
        self.batches.clear()
        self.touch("Ordinary/New.swift")
        self.assertEqual(self.e.watch_once(), 1)



class IdleWatchAroundARebuild(Base):
    """`test_save_during_rebuild.py`'s saves, found by the watcher's own passes: after the Rebuild nothing is touched any more,
    and the project may have been read before it."""

    def rebuild(self, during) -> None:
        """What a Rebuild does to the watcher. It makes no pass meanwhile, but for those `during` makes itself."""
        ctx = self.ctx()
        self.e.tree_before_copy(ctx)
        during()
        self.e.tree_as_built(ctx)
        self.reads = 0

    def test_a_file_saved_during_it_is_queued_at_the_next_pass_against_the_built_text(self):
        built = (self.root / ROW).read_text()
        self.rebuild(lambda: self.touch(ROW, "// saved\n"))
        self.assertEqual(self.e.watch_once(), 1)
        [[item]] = self.batches
        self.assertEqual((item["rel"], item["old"], item["new"]), (ROW, built, built + "// saved\n"))
        self.assertEqual(self.e.watch_once(), 0)

    def test_so_is_one_the_watcher_was_told_of_before_the_build_was_taken_as_known(self):
        """A pass between the save and `tree_as_built` (one that began before the setup) uses the touch up."""
        def during():
            self.touch(ROW, "// saved\n")
            self.e.watch_once()
            self.e.watch_once()
            self.batches.clear()  # `drop_files`
        self.rebuild(during)
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_file_added_during_it_is_queued_at_the_next_pass(self):
        self.rebuild(lambda: (self.root / "Ordinary/New.swift").write_text("// new\n"))
        self.assertEqual(self.e.watch_once(), 1)

    def test_a_save_the_queue_has_from_the_turn_is_not_queued_again_and_the_next_one_is(self):
        for rel in (ROW, "Ordinary/New.swift"):  # one the build has in an older text, one it doesn't have
            with self.subTest(rel):
                self.held, path = [rel], self.root / rel
                self.rebuild(lambda: path.write_text("// the turn's\n"))
                self.assertEqual(self.e.watch_once(), 0)
                self.settle()
                self.assertEqual(self.batches, [])
                self.touch(rel, "// later\n")
                self.assertEqual(self.e.watch_once(), 1)
                self.batches.clear()

    def test_a_project_changed_during_it_is_read_at_the_next_pass_with_the_save(self):
        def during():
            self.touch(ROW)
            self.later(self.root / "live-edit.json")
        self.rebuild(during)
        self.assertEqual(self.e.watch_once(), 1)
        self.assertGreaterEqual(self.reads, 1)

    def test_a_first_pass_that_ends_after_the_build_was_taken_as_known_loses_no_save_and_goes_idle(self):
        """On a worktree the watcher doesn't know yet, a pass from before `tree_as_built` has read the files as saved."""
        for before in (None, self.tmp / "other"):  # a first start, a switch
            with self.subTest(before=before):
                self.e.known_root, self.e.known, self.e.mtimes = before, {}, {}
                self.batches.clear()
                ctx, read_tree, built = self.ctx(), self.e.read_tree, (self.root / ROW).read_text()
                self.e.tree_before_copy(ctx)
                self.touch(ROW, "// saved\n")

                def then_the_new_build(ctx):
                    self.e.read_tree = read_tree
                    tree = read_tree(ctx)
                    self.e.tree_as_built(ctx)
                    return tree
                self.e.read_tree = then_the_new_build
                self.assertEqual(self.e.watch_once(), 0)
                self.assertEqual(self.e.watch_once(), 1)
                self.assertEqual([(i["old"], i["new"]) for i in self.batches[0]], [(built, built + "// saved\n")])
                self.settle()
                self.assertEqual(self.compared(passes=5), 0)
                self.assertEqual((self.reads, len(self.batches)), (0, 1))

    def test_with_nothing_saved_the_passes_go_idle_again(self):
        self.rebuild(lambda: None)
        self.settle()
        self.assertEqual(self.compared(passes=5), 0)
        self.assertEqual((self.reads, self.batches), (0, []))


class ManyFiles(unittest.TestCase):
    """A followed file is an open one, and the helper waits for its connections with `select`, which takes numbers under 1,024."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = [f"{tmp.name}/{i}.swift" for i in range(1100)]
        for path in self.paths:
            Path(path).touch()
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, resource.getrlimit(resource.RLIMIT_NOFILE))
        self.touched = Touched()
        self.addCleanup(self.touched.close)

    def follow(self) -> None:
        self.touched.follow(self.paths)
        self.assertFalse(self.touched.check())
        Path(self.paths[-1]).write_text("saved")
        self.assertTrue(self.touched.check())

    def test_a_connection_opened_after_them_can_be_waited_for(self):
        self.follow()
        a, b = socket.socketpair()
        self.addCleanup(a.close)
        self.addCleanup(b.close)
        self.assertEqual(select.select([], [a, b], [], 1)[1], [a, b])

    def test_a_low_limit_on_open_files_is_raised_for_them(self):
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))  # what macOS gives by default
        self.follow()


class IdleBranchWatch(unittest.TestCase):
    """The branch watch looks at git's record ten times a second, and reads it only when it changed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "-q", "-b", "main")
        self.commit("one")
        self.watch = BranchWatch(None)
        self.watch._attach(self.root)
        self.reads = 0
        read_text = Path.read_text

        def counted(path, *a, **k):
            self.reads += path.name == "HEAD"
            return read_text(path, *a, **k)
        patch = mock.patch.object(Path, "read_text", counted)
        patch.start()
        self.addCleanup(patch.stop)

    def git(self, *args: str) -> None:
        subprocess.run(["/usr/bin/git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       check=True, capture_output=True)

    def commit(self, message: str) -> None:
        self.git("commit", "-q", "--allow-empty", "-m", message)

    def test_an_unchanged_record_is_not_read_again(self):
        for _ in range(5):
            self.assertEqual(len(self.watch._reflog()), 1)
        self.assertEqual(self.reads, 0)  # read when the watch attached

    def test_each_new_entry_is_read(self):
        self.commit("two")
        self.assertIn("two", self.watch._reflog()[-1])
        self.git("checkout", "-q", "-b", "other")
        self.assertIn("checkout: moving from main to other", self.watch._reflog()[-1])

    def test_a_record_that_goes_is_empty_and_is_read_when_it_is_back(self):
        log = self.root / ".git/logs/HEAD"
        aside = log.with_name("aside")
        log.rename(aside)
        self.assertEqual(self.watch._reflog(), [])
        aside.rename(log)
        self.assertEqual(len(self.watch._reflog()), 1)


if __name__ == "__main__":
    unittest.main()
