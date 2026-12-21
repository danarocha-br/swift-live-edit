"""Slice 8 step 4 (#21 §3): the hero's file line opens the file in Xcode at the line, inside the worktree only; and the
page gets kinds.py's name lists from `/api/state` when it asks for them."""
import http.client
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.helper import support  # noqa: F401  helper on sys.path
from helper import daemon, kinds, xcode


class Ran:
    def __init__(self, code=0, error=None):
        self.calls, self.code, self.error = [], code, error

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(argv, self.code, "", "")


class OpenAt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.wt = self.root / "wt"
        (self.wt / "App" / "Views").mkdir(parents=True)
        (self.wt / "App" / "Views" / "ComposerBar.swift").write_text("struct ComposerBar {}\n")
        (self.root / "secret.swift").write_text("outside\n")

    def test_opens_the_file_at_the_line(self):
        run = Ran()
        r = xcode.open_at(self.wt, "App/Views/ComposerBar.swift", 41, run=run)
        self.assertEqual(r, {"ok": True, "file": "App/Views/ComposerBar.swift", "line": 41})
        self.assertEqual(run.calls, [["/usr/bin/xed", "--line", "41",
                                      str((self.wt / "App/Views/ComposerBar.swift").resolve())]])

    def test_a_path_outside_the_worktree_is_refused(self):
        os.symlink(self.root / "secret.swift", self.wt / "link.swift")
        for rel in ("../secret.swift", "App/../../secret.swift", str(self.root / "secret.swift"), "link.swift",
                    "", ".", "App/Views/../../.."):
            run = Ran()
            r = xcode.open_at(self.wt, rel, 1, run=run)
            self.assertEqual(r, {"ok": False, "error": xcode.OUTSIDE}, rel)
            self.assertEqual(run.calls, [], rel)  # nothing is run for a refused path

    def test_no_worktree_is_refused(self):
        run = Ran()
        self.assertEqual(xcode.open_at(None, "App/Views/ComposerBar.swift", 1, run=run)["error"], xcode.OUTSIDE)
        self.assertEqual(run.calls, [])

    def test_a_missing_file_says_so(self):
        run = Ran()
        self.assertEqual(xcode.open_at(self.wt, "App/Gone.swift", 3, run=run), {"ok": False, "error": xcode.NO_FILE})
        self.assertEqual(run.calls, [])

    def test_no_xcode_says_so(self):
        for run in (Ran(code=1), Ran(error=FileNotFoundError()), Ran(error=subprocess.TimeoutExpired("xed", 15))):
            r = xcode.open_at(self.wt, "App/Views/ComposerBar.swift", 9, run=run)
            self.assertEqual(r, {"ok": False, "error": xcode.NO_XCODE})

    def test_a_bad_line_opens_at_line_one(self):
        run = Ran()
        for line in (None, "x", 0, -4):
            xcode.open_at(self.wt, "App/Views/ComposerBar.swift", line, run=run)
        self.assertEqual({c[2] for c in run.calls}, {"1"})


class Routes(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Web)
        self.addCleanup(self.server.server_close)
        port = self.server.server_address[1]
        fake = SimpleNamespace(port=port, key="k" * 32, last_page=0, log=lambda *a, **kw: None,
                               status=lambda: {"ok": True, "app": True})
        patch = mock.patch.object(daemon, "H", fake, create=True)
        patch.start()
        self.addCleanup(patch.stop)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.headers = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}",
                        "Content-Type": "application/json", "X-Live-Edit-Key": "k" * 32}

    def post(self, path, body):
        c = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        c.request("POST", path, body=json.dumps(body), headers=self.headers)
        r = c.getresponse()
        out = json.loads(r.read())
        c.close()
        return out

    def test_state_carries_the_kind_lists_only_when_asked(self):
        self.assertNotIn("kinds", self.post("/api/state", {}))
        self.assertEqual(self.post("/api/state", {"kinds": True})["kinds"], kinds.name_lists())

    def test_the_open_route_is_installed(self):
        web = SimpleNamespace(routes={})
        xcode.install(SimpleNamespace(worktree=None), web)
        self.assertEqual(web.routes["/api/open-in-xcode"]({"path": "../x", "line": 1}),
                         {"ok": False, "error": xcode.OUTSIDE})


if __name__ == "__main__":
    unittest.main()
