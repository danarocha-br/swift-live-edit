"""/api/app passes only the inspector commands page.js sends. `insp shot` writes a PNG to a path it is given, so the page
can't ask for it; helper/images.py asks the app directly and never comes through here."""
import http.client
import json
import re
import threading
import unittest
from unittest import mock
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

from tests.helper import support
from helper import daemon

KEY = "k" * 32


class AppRouteTests(unittest.TestCase):
    def setUp(self):
        self.asked, self.logged = [], []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), daemon.Web)
        self.addCleanup(self.server.server_close)
        port = self.server.server_address[1]
        fake = SimpleNamespace(
            port=port, key=KEY, last_page=0,
            log=lambda event, **kw: self.logged.append((event, kw)),
            ask_app=lambda cmd, args=None: (self.asked.append((cmd, args)), {"ok": True, "cmd": cmd})[1])
        patch = mock.patch.object(daemon, "H", fake, create=True)  # H is only annotated until main() sets it
        patch.start()
        self.addCleanup(patch.stop)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.headers = {"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}",
                        "Content-Type": "application/json", "X-Live-Edit-Key": KEY}

    def post(self, body):
        c = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        c.request("POST", "/api/app", body=json.dumps(body), headers=self.headers)
        r = c.getresponse()
        out = r.status, json.loads(r.read())
        c.close()
        return out

    def test_a_page_command_reaches_the_app(self):
        status, body = self.post({"cmd": "insp row", "args": {"id": "0/1"}})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": True, "cmd": "insp row"})
        self.assertEqual(self.asked, [("insp row", {"id": "0/1"})])

    def test_the_pages_answers_reach_the_tile_and_a_refused_command_does_not(self):
        seen = []
        daemon.H.on_app_reply = seen.append
        self.post({"cmd": "insp state"})
        self.post({"cmd": "insp shot", "args": {"path": "/tmp/x.png"}})
        self.assertEqual(seen, [{"ok": True, "cmd": "insp state"}])

    def test_a_failing_tile_never_changes_the_pages_answer(self):
        def boom(reply):
            raise ValueError("no")
        daemon.H.on_app_reply = boom
        status, body = self.post({"cmd": "insp state"})
        self.assertEqual((status, body), (200, {"ok": True, "cmd": "insp state"}))
        self.assertEqual(self.logged[-1][0], "tile_error")

    def test_insp_shot_is_refused_and_logged(self):
        status, body = self.post({"cmd": "insp shot", "args": {"path": "/tmp/overwritten.png"}})
        self.assertEqual(status, 200)
        self.assertEqual(body, {"ok": False, "error": "app command not allowed"})
        self.assertEqual(self.asked, [])
        self.assertEqual(self.logged, [("http_refused", {"path": "/api/app", "reason": "app command not allowed",
                                                         "cmd": "insp shot"})])

    def test_the_allowlist_is_what_page_js_sends(self):
        js = (support.PLUGIN_ROOT / "page" / "page.js").read_text()
        sent = {"insp " + c for c in re.findall(r"\binsp\('(\w+)'", js)}
        sent |= set(re.findall(r"api\('/api/app', \{ cmd: '(insp \w+)'", js))  # not insp()'s own 'insp ' + cmd
        self.assertEqual(sent, daemon.PAGE_APP_COMMANDS)  # a command the page drops leaves the list too


if __name__ == "__main__":
    unittest.main()
