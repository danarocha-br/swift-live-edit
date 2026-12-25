"""Slice 11's gate: "The rebuild failed: Tidepool didn't close…" stayed on the page after `swift-live-edit rebuild --force` had
rebuilt and launched the app. A Rebuild that worked takes the older failure's notice with it; a failure that is still true
shows, once."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from tests.helper.test_rebuild_branch import FakeEdits
from helper import datamode
from helper.routes import Routes

DIDNT_CLOSE = "Tidepool didn't close, so Swift Live Edit couldn't start it again. Close it yourself, then try again."


def not_closed() -> dict:
    return {"ok": False, "error": f"stop app: {DIDNT_CLOSE}", "refusal": {"id": "app-didnt-close", "sentence": DIDNT_CLOSE},
            "built": {"branch": "main"}, "steps": [{"step": "copy source", "ok": True}, {"step": "stop app", "ok": False}]}


def failed_build(why: str) -> dict:
    return {"ok": False, "error": f"build: {why}", "built": {"branch": "main"}, "steps": [{"step": "build", "ok": False}]}


def launched(prime: bool) -> dict:
    return {"ok": prime, "error": None if prime else "prime: no log path", "built": {"branch": "main"},
            "steps": [{"step": "build", "ok": True}, {"step": "launch", "ok": True}, {"step": "prime", "ok": prime}]}


class RebuildFailedNotice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.e = FakeEdits(Path(tmp.name), {})
        self.r = Routes(self.e)
        self.r.router.warm = lambda ctx: None
        self.e.h.on_new_build = self.r.after_new_build

    def from_page(self, out: dict | Exception, **kw) -> None:
        def run_setup(*a, **k):
            if isinstance(out, Exception):
                raise out
            return self.e.run_setup(out)
        self.e.h.run_setup = run_setup
        self.assertTrue(self.r.rebuild({}, **kw)["ok"])
        for t in threading.enumerate():
            if t.name == "rebuild":
                t.join(5)
        self.assertIsNone(self.r.rebuilding)

    def from_chat(self, out: dict) -> None:
        self.e.run_setup(out)

    def failures(self) -> list[str]:
        return [n["text"] for n in self.r.notices.visible() if n["kind"] == "rebuild-failed"]

    def test_a_rebuild_from_chat_that_works_takes_it_away(self):
        self.from_page(not_closed())
        self.assertEqual(self.failures(), ["The rebuild failed: " + DIDNT_CLOSE])
        self.from_chat(launched(prime=True))
        self.assertEqual(self.failures(), [])

    def test_the_pages_next_rebuild_that_works_takes_it_away(self):
        self.from_page(not_closed())
        self.from_page(launched(prime=True))
        self.assertEqual([n["kind"] for n in self.r.notices.visible()], ["rebuilt"])

    def test_a_rebuild_from_chat_that_launched_nothing_leaves_it(self):
        self.from_page(not_closed())
        self.from_chat(failed_build("no such module"))
        self.assertEqual(self.failures(), ["The rebuild failed: " + DIDNT_CLOSE])

    def test_a_rebuild_from_chat_that_fails_after_its_launch_leaves_it(self):
        """The new build's resets run for this one too, but chat adds no notice of its own: the page would show no failure
        at all."""
        self.from_page(launched(prime=False))
        self.from_chat(launched(prime=False))
        self.assertEqual(self.failures(), ["The rebuild failed: prime: no log path"])

    def test_a_failure_after_the_launch_shows_alone(self):
        self.from_page(not_closed())
        self.from_page(launched(prime=False))
        self.assertEqual(self.failures(), ["The rebuild failed: prime: no log path"])

    def test_two_failures_in_a_row_show_the_newest_only(self):
        second = {"a build": (failed_build("two"), {}, "build: two"),
                  "on real data": (failed_build("three"), {"real": True}, "build: three"),
                  "an error of the helper's own": (OSError("disk full"), {}, "OSError: disk full")}
        for name, (out, kw, reason) in second.items():
            # The app is still up on real data, so the real-data path leaves the record alone and says why it failed.
            with self.subTest(name), mock.patch.object(datamode, "on_real_data", lambda *a: True):
                self.from_page(failed_build("one"))
                self.from_page(out, **kw)
                self.assertEqual(self.failures(), ["The rebuild failed: " + reason])


if __name__ == "__main__":
    unittest.main()
