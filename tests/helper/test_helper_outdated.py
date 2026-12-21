"""Slice 10 step 14: after a plugin update the helper already running is the old one. The new
launcher never sends `start` or `rebuild` to a helper older than its control protocol (helper/protocol.py)."""
import importlib.machinery
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from tests.helper import support
from helper import daemon
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.protocol import CTL_PROTOCOL
from helper.reasons import HELPER_OUTDATED


def launcher():
    path = support.PLUGIN_ROOT / "bin" / "swift-live-edit"
    loader = importlib.machinery.SourceFileLoader("live_edit_launcher", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class TheHelperSaysItsProtocol(unittest.TestCase):
    def test_status_reports_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = Paths(home=Path(tmp) / "home", plugin_data=Path(tmp) / "pdata")
            ensure_state_folders(paths)
            self.assertEqual(daemon.Helper(paths).status()["protocol"], CTL_PROTOCOL)


class TheLauncherChecksIt(unittest.TestCase):
    def setUp(self):
        self.le = launcher()
        self.paths = Paths(home=Path("/nonexistent/home"), plugin_data=Path("/nonexistent/pdata"))
        self.sent: list[dict] = []

    def run_verb(self, status: dict | None, verb: str, *flags: str) -> tuple[int, dict]:
        def ctl(paths, msg, timeout=5.0):
            self.sent.append(msg)
            return status if msg["type"] == "status" else {"ok": True, "steps": []}

        def start_helper(paths, data):  # as the real one: it asks for status, and keeps what an existing helper said
            st = ctl(paths, {"type": "status"})
            # A blank answer is falsy: the real one starts a helper, waits for a status that never comes, and gives up.
            return {"started": False, "status": st} if st else {"started": False, "error": "the helper didn't start"}
        out = io.StringIO()
        with mock.patch.object(self.le, "ctl", ctl), mock.patch.object(self.le, "start_helper", start_helper), \
                mock.patch.object(self.le.Paths, "default", lambda d: self.paths), redirect_stdout(out):
            code = self.le.main([verb, "--data", "/nonexistent/pdata", *flags])
        return code, json.loads(out.getvalue())

    def test_an_old_helper_without_the_number_is_refused_for_start_and_rebuild(self):
        for verb in ("start", "rebuild"):
            with self.subTest(verb=verb):
                self.sent.clear()
                code, out = self.run_verb({"ok": True, "helper": "running", "pid": 4242}, verb, "--force")
                self.assertEqual(code, 1)
                self.assertEqual((out["id"], out["sentence"]), ("helper-outdated", HELPER_OUTDATED))
                self.assertEqual(out["helper"], {"pid": 4242, "protocol": 0, "needs": CTL_PROTOCOL})
                self.assertEqual([m["type"] for m in self.sent], ["status"])  # never the run, so never the force

    def test_a_lower_number_is_refused(self):
        code, out = self.run_verb({"ok": True, "protocol": CTL_PROTOCOL - 1}, "rebuild")
        self.assertEqual(out["id"], "helper-outdated")

    def test_a_number_that_isnt_one_is_refused(self):
        for bad in ("1", True, None, 1.5):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_verb({"ok": True, "protocol": bad}, "start")[1]["id"], "helper-outdated")

    def test_a_current_helper_gets_the_request_and_the_force(self):
        code, out = self.run_verb({"ok": True, "protocol": CTL_PROTOCOL}, "rebuild", "--force")
        self.assertEqual(code, 0)
        self.assertEqual([m["type"] for m in self.sent], ["status", "rebuild"])
        self.assertIs(self.sent[1]["force"], True)

    def test_a_blank_or_failed_status_is_no_answer_not_an_old_helper(self):
        for status in ({}, {"ok": False, "error": "boom"}):
            with self.subTest(status=status):
                self.sent.clear()
                code, out = self.run_verb(status, "rebuild", "--force")
                self.assertEqual((code, out["ok"]), (1, False))
                self.assertNotEqual(out.get("id"), "helper-outdated")
                self.assertIn("error", out)
                self.assertEqual({m["type"] for m in self.sent}, {"status"})

    def test_ticket_is_refused_too_so_the_old_page_is_never_opened(self):
        code, out = self.run_verb({"ok": True, "helper": "running"}, "ticket", "--chat")
        self.assertEqual((code, out["id"]), (1, "helper-outdated"))
        self.assertEqual([m["type"] for m in self.sent], ["status"])
        self.sent.clear()
        self.assertEqual(self.run_verb({"ok": True, "protocol": CTL_PROTOCOL}, "ticket")[0], 0)
        self.assertEqual([m["type"] for m in self.sent], ["status", "ticket"])

    def test_a_reply_that_isnt_an_object_is_no_answer(self):
        import socket
        import threading
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            paths = Paths(home=Path(tmp) / "h", plugin_data=Path(tmp) / "p")
            paths.ctl_sock.parent.mkdir(parents=True, exist_ok=True)
            srv = socket.socket(socket.AF_UNIX)
            srv.bind(str(paths.ctl_sock))
            srv.listen(1)

            def answer():
                c, _ = srv.accept()
                c.recv(65536)
                c.sendall(b"[1, 2]\n")
                c.close()
            t = threading.Thread(target=answer)
            t.start()
            self.assertIsNone(self.le.ctl(paths, {"type": "status"}))
            t.join()
            srv.close()

    def test_a_newer_helper_is_fine(self):
        self.assertEqual(self.run_verb({"ok": True, "protocol": CTL_PROTOCOL + 1}, "start")[0], 0)


if __name__ == "__main__":
    unittest.main()
