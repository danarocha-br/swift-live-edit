"""An InjectionNext started for one worktree must not serve another. When `two`'s app
connected, it replayed the saves in `one`'s copy, so `two`'s app loaded `one`'s files and crashed."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import injection, setup

FINGERPRINT = {k: "same" for k in ("branch", "head", "derivedData", "xcode", "injectionNext", "generator", "runtime",
                                   "envKeys", "envTaps", "config")}


class OtherWorktreeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = SimpleNamespace(run_dir=self.root)
        for patch in (mock.patch.object(setup, "fingerprint", lambda ctx: FINGERPRINT),
                      mock.patch.object(injection, "ours", lambda paths: 7)):
            patch.start()
            self.addCleanup(patch.stop)

    def worktree(self, name: str) -> SimpleNamespace:
        """A worktree with a trusted setup and nothing changed since."""
        wt = self.root / name
        wt.mkdir()
        (wt / "trust.json").write_text(json.dumps(FINGERPRINT))
        return SimpleNamespace(wt=wt, paths=self.paths)

    def started_for(self, ctx: SimpleNamespace) -> None:
        """The record `injection.start` leaves when setup starts InjectionNext for this worktree."""
        injection.pid_file(self.paths).write_text(json.dumps({"pid": 7, "log": str(ctx.wt / "logs" / "injectionnext.log")}))

    def test_an_injectionnext_of_another_worktree_is_stale(self):
        one, two = self.worktree("one"), self.worktree("two")
        self.started_for(one)
        self.assertEqual(setup.stale_reasons(two), ["InjectionNext runs for another worktree"])

    def test_the_worktrees_own_injectionnext_is_kept(self):
        one = self.worktree("one")
        self.started_for(one)
        self.assertEqual(setup.stale_reasons(one), [])


if __name__ == "__main__":
    unittest.main()
