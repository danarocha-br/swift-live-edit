"""A project folder that was moved took SourceKit-LSP's index with it, and the module cache in it kept the LSP from
answering at the new place ("Loading the standard library failed"), so the panel's fields stayed on "Still reading the
project…" for good. The helper now clears that module cache, and only it, when it can show the index is its own and stale.

The first group needs no toolchain. The last test runs the real generator and the real SourceKit-LSP on a copy of the sample
app in a scratch home (no app is launched); it takes about a minute, so it runs only with LIVE_EDIT_LSP=1.
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper import sample_app
from tests.helper.test_names import FakeLSP
from helper import build, config, edits, names
from helper.ledger import Ledger
from helper.paths import Paths

PKG = "Packages/Kit"
CACHE = "arm64-apple-macosx/debug/ModuleCache"


def make_index(root: Path, made_at: Path, pkg: str = PKG) -> Path:
    """What SourceKit-LSP's background index leaves in a package, as made at `made_at` and then taken to `root`. Returns the
    index folder."""
    index = root / pkg / ".build" / "index-build"
    debug = index / "arm64-apple-macosx" / "debug"
    (debug / "ModuleCache").mkdir(parents=True)
    (debug / "ModuleCache" / "Swift-ABC.swiftmodule").write_text("cached")
    (debug / "Kit.build").mkdir()
    old = f"{made_at / pkg}/.build/index-build/arm64-apple-macosx/debug/Kit.build".replace(" ", "\\ ")
    (debug / "Kit.build" / "Kit.d").write_text(f"{old}/A~partial.swiftmodule : /SDK/Swift.swiftinterface "
                                               f"{str(made_at / pkg).replace(' ', chr(92) + ' ')}/Sources/Kit/A.swift\n")
    (debug / "description.json").write_text("{}")
    (index / "debug").symlink_to("arm64-apple-macosx/debug")
    (index / "debug.yaml").write_text(f'"{made_at / pkg}/Sources/Kit/"')
    return index


class ClearMovedIndex(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.ledger = Ledger(Paths(home=self.base / "home", plugin_data=self.base / "data"))
        self.old = self.base / "old place" / "App"
        self.new = self.base / "new place" / "App"
        self.new.mkdir(parents=True)

    def made_by_us(self, root: Path) -> None:
        edits.remember_lsp_index(self.ledger, root, [PKG])  # as the helper does, before its LSP makes the index

    def test_a_moved_index_loses_its_module_cache_and_nothing_else(self):
        self.made_by_us(self.old)
        index = make_index(self.new, self.old)
        cleared = names.clear_moved_index(self.ledger, self.new, [PKG])
        self.assertEqual(cleared, [index / CACHE])
        self.assertFalse((index / CACHE).exists())
        for kept in ("debug.yaml", "arm64-apple-macosx/debug/description.json", "arm64-apple-macosx/debug/Kit.build/Kit.d"):
            self.assertTrue((index / kept).exists(), kept)

    def test_the_index_is_ours_at_the_new_place_too(self):
        """So uninstall finds it: the ledger had only the old place's."""
        self.made_by_us(self.old)
        index = make_index(self.new, self.old)
        names.clear_moved_index(self.ledger, self.new, [PKG])
        self.assertTrue(self.ledger.live(index))

    def test_a_retry_that_rewrote_the_build_files_is_still_found(self):
        """The first try at the new place rewrote `debug.yaml` (it names the new place) and left the old depfiles."""
        self.made_by_us(self.old)
        index = make_index(self.new, self.old)
        (index / "debug.yaml").write_text(f'"{self.new / PKG}/Sources/Kit/"')
        self.assertEqual(len(names.clear_moved_index(self.ledger, self.new, [PKG])), 1)

    def test_an_index_made_where_it_is_is_left_alone(self):
        self.made_by_us(self.new)
        index = make_index(self.new, self.new)
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [])
        self.assertTrue((index / CACHE).exists())

    def test_a_place_reached_through_a_link_is_the_same_place(self):
        self.made_by_us(self.new)
        link = self.base / "link"
        link.symlink_to(self.new)
        index = make_index(self.new, link)
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [])
        self.assertTrue((index / CACHE).exists())

    def test_an_index_the_ledger_does_not_hold_is_not_ours_to_clear(self):
        index = make_index(self.new, self.old)  # nothing recorded: an editor's own background index, say
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [])
        self.assertTrue((index / CACHE).exists())

    def test_an_index_the_ledger_has_as_removed_is_not_ours_either(self):
        self.made_by_us(self.old)
        self.ledger.forget(self.old / PKG / ".build" / "index-build", "test")
        index = make_index(self.new, self.old)
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [])
        self.assertTrue((index / CACHE).exists())

    def test_a_copied_folder_is_cleared_too_and_the_original_is_left_as_it_was(self):
        self.old.mkdir(parents=True)
        self.made_by_us(self.old)
        original = make_index(self.old, self.old)
        copy = make_index(self.new, self.old)
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [copy / CACHE])
        self.assertTrue((original / CACHE).exists())

    def test_a_stale_index_that_is_not_ours_is_reported_not_cleared(self):
        index = make_index(self.new, self.old)
        told = []
        names.clear_moved_index(self.ledger, self.new, [PKG], log=lambda event, **kw: told.append((event, kw)))
        self.assertEqual([e for e, _ in told], ["lsp_index_not_ours"])
        self.assertEqual(told[0][1]["madeAt"], [str(self.old / PKG)])
        self.assertTrue((index / CACHE).exists())

    def test_a_build_folder_that_is_a_link_elsewhere_is_not_followed(self):
        self.made_by_us(self.old)
        elsewhere = self.base / "elsewhere"
        make_index(elsewhere, self.old)  # `elsewhere/Packages/Kit/.build/...`
        (self.new / PKG).mkdir(parents=True)
        (self.new / PKG / ".build").symlink_to(elsewhere / PKG / ".build")
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG]), [])
        self.assertTrue((elsewhere / PKG / ".build" / "index-build" / CACHE).exists())

    def test_a_package_without_an_index_has_nothing_to_clear(self):
        (self.new / PKG).mkdir(parents=True)
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG, "Packages/Missing"]), [])

    def test_only_the_packages_that_moved_are_cleared(self):
        self.made_by_us(self.old)
        moved = make_index(self.new, self.old)
        other = make_index(self.new, self.new, "Packages/Other")  # made at this place already
        self.assertEqual(names.clear_moved_index(self.ledger, self.new, [PKG, "Packages/Other"]), [moved / CACHE])
        self.assertTrue((other / CACHE).exists())


class EnsureNamesClearsFirst(unittest.TestCase):
    """The cache goes before the LSP starts: one that has started on it has loaded it already."""

    def test_the_module_cache_is_gone_when_the_lsp_starts(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        paths = Paths(home=base / "home", plugin_data=base / "data")
        old, new = base / "old", base / "new"
        (new / "wt").mkdir(parents=True)
        edits.remember_lsp_index(Ledger(paths), old, [PKG])
        index = make_index(new, old)
        seen = []

        class Watching(FakeLSP):
            def __init__(self, root, log):
                super().__init__(root, log)
                seen.append((index / CACHE).exists())

        events = []
        helper = SimpleNamespace(paths=paths, log=lambda event, **kw: events.append((event, kw)))
        ctx = SimpleNamespace(worktree=new, wt=base / "wt", gen_state=base / "gen", facts=SimpleNamespace(packages=[PKG]))
        with mock.patch.object(edits, "warm_probe", lambda c: None), mock.patch.object(names, "LSP", Watching):
            n = edits.Edits(helper).ensure_names(ctx)
        for _ in range(100):
            if seen:
                break
            time.sleep(0.02)
        self.assertEqual(seen, [False])
        self.assertEqual([e for e, _ in events], ["lsp_index_moved"])
        self.assertIsNotNone(n)


GEN = support.PLUGIN_ROOT / "generator/.build/release/live-edit-gen"
PACKAGES = ["Packages/Design", "Packages/NoteViews"]


@unittest.skipUnless(os.environ.get("LIVE_EDIT_LSP") == "1" and GEN.is_file(),
                     "real SourceKit-LSP on the sample app: LIVE_EDIT_LSP=1, with the generator built")
class RealLSP(unittest.TestCase):
    """The sample app, moved: SourceKit-LSP answers at the new place only because the stale module cache went."""

    def warm(self, real: Path, base: Path, paths: Paths) -> names.Names:
        """The helper's own start of the names LSP (`Edits.ensure_names`) on `real`, waited on until it is ready."""
        state = base / "gen"
        state.mkdir(parents=True)
        data = config.DataSection(none=False, file="default.store", base="container", redirect="home")
        cfg = config.Config(root=real, schema=1, entry_points=[], data=data)
        facts = config.ProjectFacts("Ordinary.xcodeproj", "Ordinary", ["Ordinary"], PACKAGES)
        (state / "options.json").write_text(json.dumps(config.gen_options(cfg, facts, build.RUNTIME_SRC)))
        r = subprocess.run([str(GEN), "all", str(real), str(base / "copy"), str(state), "--options", str(state / "options.json")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        ctx = SimpleNamespace(worktree=real, wt=base / "wt", gen_state=state, facts=SimpleNamespace(packages=PACKAGES))
        n = edits.Edits(SimpleNamespace(paths=paths, log=lambda *a, **k: None)).ensure_names(ctx)
        self.addCleanup(lambda: n.lsp and n.lsp.stop())  # `lsp` is set by the thread that starts it
        end = time.time() + 150
        while time.time() < end and n.state != "ready":
            time.sleep(1)
        return n

    def test_the_fields_unlock_after_the_folder_moved(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        (base / "home").mkdir()
        paths = Paths(home=base / "home", plugin_data=base / "data")
        env = mock.patch.dict(os.environ, {"HOME": str(base / "home")})  # the LSP's own caches stay in the scratch home
        env.start()
        self.addCleanup(env.stop)
        a = sample_app.make(None, base / "a" / "Ordinary")
        subprocess.run(["/usr/bin/git", "init", "-q", "-b", "main", str(a)], check=True)
        subprocess.run(["/usr/bin/git", "-C", str(a), "add", "-A"], check=True)
        first = self.warm(a, base / "state-a", paths)
        self.assertEqual(first.state, "ready")  # the first run at the first place: nothing to clear
        first.lsp.stop()  # a helper that ended: the folder is moved while no LSP has it open
        time.sleep(2)
        b = base / "b" / "Ordinary"
        b.parent.mkdir()
        shutil.move(str(a), str(b))
        moved = self.warm(b, base / "state-b", paths)
        self.assertEqual(moved.state, "ready", moved.last_answer)


if __name__ == "__main__":
    unittest.main()
