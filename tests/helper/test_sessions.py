"""Plan 2 step 2: the session table, the pin and its line (no app, no real session)."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.turns import Turns

WT = "/tmp/wt-sessions-test"


class FakeHelper:
    def __init__(self, home: Path):
        from types import SimpleNamespace
        from helper.applyqueue import ApplyQueue
        from tests.helper.test_queue import FakeEdits, tree
        self.paths = Paths(home=home, plugin_data=home / "data")
        ensure_state_folders(self.paths)
        self.worktree = Path(WT)
        self.edits = SimpleNamespace(queue=ApplyQueue(FakeEdits(tree(home / "wt"))))


def env(sid, token="tok-" + "x" * 20, cwd=WT):
    return {"CLAUDE_CODE_SESSION_ID": sid, "CLAUDE_PID": "4242", "CLAUDE_CODE_MESSAGING_SOCKET": "/tmp/m.sock",
            "CLAUDE_CODE_MESSAGING_TOKEN": token, "cwd": cwd}


def hook(turns, event, sid, cwd=WT, mode="auto", token="tok-" + "x" * 20):
    msg = {"event": event, "input": {"session_id": sid, "cwd": cwd, "permission_mode": mode},
           "handover": {k: v for k, v in env(sid, token).items() if k != "cwd"}}
    out = io.BytesIO()
    turns.on_hook(msg, out)
    return json.loads(out.getvalue().decode().splitlines()[0])


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.h = FakeHelper(Path(self.tmp.name))
        self.t = Turns(self.h)
        self.h.turns = self.t
        self.s = self.t.sessions

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_session_line(self):
        self.assertEqual(self.s.line()["text"], "No Claude session yet")

    def test_hooks_alone_never_pin(self):
        self.assertEqual(hook(self.t, "UserPromptSubmit", "aaaa1111-1"), {"output": None})
        self.assertIsNone(self.s.pinned)
        self.assertIn("aaaa1111-1", self.s.table)

    def test_unserved_hooks_are_not_kept(self):
        hook(self.t, "UserPromptSubmit", "bbbb", cwd="/elsewhere")
        self.assertNotIn("bbbb", self.s.table)

    def test_ticket_pins_and_line_shows_mode_from_last_hook(self):
        self.s.carry({"session": env("aaaa1111-1")}, "ticket")
        self.assertEqual(self.s.pinned, "aaaa1111-1")
        self.assertEqual(self.s.line()["text"], "Claude: session aaaa1111 · mode not known yet")
        hook(self.t, "Stop", "aaaa1111-1", mode="acceptEdits")
        self.assertEqual(self.s.line()["text"], "Claude: session aaaa1111 · acceptEdits")
        hook(self.t, "SessionStart", "aaaa1111-1", mode=None)  # SessionStart carries no mode: the last one stays
        self.assertEqual(self.s.line()["permissionMode"], "acceptEdits")

    def test_second_session_prompt_does_not_move_pin_its_ticket_does(self):
        self.s.carry({"session": env("aaaa1111-1")}, "start")
        hook(self.t, "UserPromptSubmit", "cccc2222-2")
        self.assertEqual(self.s.pinned, "aaaa1111-1")
        self.s.carry({"session": env("cccc2222-2")}, "ticket")
        self.assertEqual(self.s.pinned, "cccc2222-2")

    def test_ticket_from_unserved_folder_pins_nothing(self):
        self.s.carry({"session": env("dddd", cwd="/elsewhere")}, "ticket")
        self.assertIsNone(self.s.pinned)

    def test_restart_keeps_only_the_id_and_restores_on_next_hook(self):
        token = "tok-secret-" + "y" * 30
        self.s.carry({"session": env("aaaa1111-1", token=token)}, "start")
        restarted = Turns(self.h)
        self.h.turns = restarted
        self.assertEqual(restarted.sessions.pinned, "aaaa1111-1")
        self.assertEqual(restarted.sessions.line()["text"],
                         "No Claude session yet. Send any message in chat to connect it.")
        hook(restarted, "UserPromptSubmit", "cccc2222-2")
        self.assertFalse(restarted.sessions.line()["connected"])
        hook(restarted, "UserPromptSubmit", "aaaa1111-1", token=token)
        self.assertTrue(restarted.sessions.line()["connected"])
        for f in Path(self.tmp.name).rglob("*"):
            if f.is_file():
                self.assertNotIn(token.encode(), f.read_bytes(), f)


if __name__ == "__main__":
    unittest.main()
