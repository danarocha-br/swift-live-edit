"""Plan 2 step 8: requests from the page to the pinned session, their progress, and what Claude is told. A fake message
socket stands in for the session; the turn runs on the real apply queue with a fake apply. No app, no real session."""
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from tests.helper.test_queue import FakeEdits, tree, wait_for
from helper.applyqueue import ApplyQueue
from helper.asks import CARRIED_LEAD, CARRY_S, FIRST_LINE, PAGE_CLOSED_LINE, PLUGIN_TEXT, REPLIED, WAITING, ends_with_question, transcript_ask
from helper.ledger import ensure_state_folders
from helper.paths import Paths
from helper.turns import Turns

WT = "/tmp/wt-asks-test"
TOKEN = "tok-asks-" + "q" * 30


class FakeSession:
    """A message socket that records every line it gets (the session's side of the route)."""

    def __init__(self, folder: str):
        self.path = os.path.join(folder, "m.sock")
        self.lines: list[dict] = []
        self.srv = socket.socket(socket.AF_UNIX)
        self.srv.bind(self.path)
        self.srv.listen(4)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            data = b""
            while True:
                chunk = c.recv(65536)
                if not chunk:
                    break
                data += chunk
            self.lines += [json.loads(x) for x in data.decode().splitlines() if x.strip()]
            c.close()

    def close(self):
        self.srv.close()


class AskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sockdir = tempfile.mkdtemp(dir="/tmp")  # an AF_UNIX path must stay short
        root = Path(self.tmp.name)
        paths = Paths(home=root, plugin_data=root / "data")
        ensure_state_folders(paths)
        self.fake = FakeEdits(tree(root / "wt"))
        self.q = ApplyQueue(self.fake)
        self.h = SimpleNamespace(paths=paths, worktree=Path(WT), edits=SimpleNamespace(queue=self.q), last_page=0.0)
        self.t = Turns(self.h)
        self.h.turns = self.t
        self.q.hold_mode = self.t.hold_mode
        self.q.on_batch_done = self.t.batch_done
        self.a = self.t.asks
        self.session = FakeSession(self.sockdir)

    def tearDown(self):
        self.session.close()
        os.unlink(self.session.path)
        os.rmdir(self.sockdir)
        self.tmp.cleanup()

    def pin(self, mode="auto", socket_path=None):
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "CLAUDE_CODE_MESSAGING_SOCKET":
                                           socket_path or self.session.path, "CLAUDE_CODE_MESSAGING_TOKEN": TOKEN,
                                           "CLAUDE_PID": str(os.getpid()), "cwd": WT}}, "ticket")
        self.hook("Stop", mode=mode)  # a hook that carries the mode (nothing open: answered at once)

    def hook(self, event, prompt=None, last=None, mode="auto", sid="pinned-1", transcript=None):
        data = {"session_id": sid, "cwd": WT, "permission_mode": mode}
        if transcript is not None:
            data["transcript_path"] = transcript
        if prompt is not None:
            data["prompt"] = prompt
        if last is not None:
            data["last_assistant_message"] = last
        out = io.BytesIO()
        self.t.on_hook({"event": event, "input": data}, out)
        return json.loads(out.getvalue().decode().splitlines()[-1])

    SEL = {"path": "pkgs/ds/Sources/DesignSystem/Row.swift", "line": 42, "column": 9, "key": "k", "name": "ActivityRow"}

    # MARK: the post

    def test_post_sends_auth_then_the_framed_request(self):
        self.pin()
        self.a.selected({"selection": self.SEL})
        r = self.a.ask({"text": "Make the title bold."})
        self.assertTrue(r["ok"], r)
        self.assertTrue(wait_for(lambda: len(self.session.lines) == 2))
        auth, user = self.session.lines
        self.assertEqual(auth, {"type": "auth", "token": TOKEN})
        self.assertEqual(user["type"], "user")
        content = user["message"]["content"]
        self.assertEqual(content.splitlines()[0], FIRST_LINE)
        self.assertEqual(content.splitlines()[1],
                         "Selected in the Swift Live Edit inspector: `pkgs/ds/Sources/DesignSystem/Row.swift:42:9` (`ActivityRow`)")
        self.assertTrue(content.endswith("\n\nMake the title bold."))
        self.assertEqual(self.a.view()["text"], "Sent to Claude")

    def test_no_session_is_not_sent_with_the_text_to_copy(self):
        r = self.a.ask({"text": "Make the title bold."})
        self.assertTrue(r["notSent"])
        self.assertTrue(r["request"]["text"].startswith("Not sent: this Claude session can't take requests from the page."))
        self.assertIn("Make the title bold.", r["request"]["copy"])
        self.assertTrue(r["request"]["copy"].startswith(FIRST_LINE))

    def test_a_not_sent_request_goes_along_with_the_next_prompt(self):
        # Gate 11: a Terminal `claude` hands over no message socket, so the request rides on the user's next message.
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "CLAUDE_PID": str(os.getpid()),
                                           "cwd": WT}}, "ticket")
        r = self.a.ask({"text": "Make the title bold."})
        self.assertTrue(r["notSent"])
        self.assertIn('"go" will do', r["request"]["text"])
        out = self.hook("UserPromptSubmit", prompt="go")["output"]["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(out.startswith(CARRIED_LEAD))
        self.assertIn(FIRST_LINE, out)
        self.assertTrue(out.endswith("Make the title bold."))
        self.assertEqual(self.a.view()["state"], "working")
        self.hook("Stop", last="ok")
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="hi")["output"])  # once only

    def test_a_not_sent_request_copied_in_is_not_carried_too(self):
        r = self.a.ask({"text": "x"})
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "cwd": WT}}, "ticket")
        self.assertIsNone(self.hook("UserPromptSubmit", prompt=r["request"]["copy"])["output"])
        self.assertEqual(self.a.view()["state"], "working")

    def test_an_old_not_sent_request_is_not_carried(self):
        self.t.sessions.carry({"session": {"CLAUDE_CODE_SESSION_ID": "pinned-1", "cwd": WT}}, "ticket")
        self.a.ask({"text": "x"})
        self.a.request["at"] -= CARRY_S + 1
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="hi")["output"])

    def test_bypass_permissions_is_not_posted(self):
        self.pin(mode="bypassPermissions")
        r = self.a.ask({"text": "x"})
        self.assertTrue(r["notSent"])
        self.assertIn("bypass-permissions mode", r["request"]["text"])
        time.sleep(0.2)
        self.assertEqual(self.session.lines, [])

    def test_a_dead_socket_is_not_sent(self):
        self.pin(socket_path=os.path.join(self.sockdir, "nobody.sock"))
        r = self.a.ask({"text": "x"})
        self.assertTrue(r["notSent"])
        self.assertTrue(r["request"]["text"].startswith("Not sent: the session didn't answer"))

    def test_the_same_request_twice_in_flight_is_refused(self):
        self.pin()
        self.assertTrue(self.a.ask({"text": "Same."})["ok"])
        r = self.a.ask({"text": "Same."})
        self.assertFalse(r["ok"])
        self.assertEqual(r["error"], "This request is already on its way.")
        self.assertTrue(wait_for(lambda: len(self.session.lines) == 2))  # one auth, one request

    def test_the_token_is_in_no_file(self):
        self.pin()
        self.a.selected({"selection": self.SEL})
        self.a.ask({"text": "Make the title bold."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n…")
        for f in Path(self.tmp.name).rglob("*"):
            if f.is_file():
                self.assertNotIn(TOKEN.encode(), f.read_bytes(), f)

    # MARK: progress

    def test_progress_from_sent_to_done_after_the_batch(self):
        self.pin()
        self.fake.apply_s = 0.3
        self.a.ask({"text": "Change it."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nChange it.")
        self.assertEqual(self.a.view()["text"], "Claude working")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.assertEqual(self.a.view()["text"], "Claude working · AppView.swift")
        self.assertEqual(self.hook("Stop", last="Done."), {"output": None})
        self.assertTrue(wait_for(lambda: self.a.view()["state"] == "done"))
        self.assertRegex(self.a.view()["text"], r"^Done in \d+(\.\d)? s$")
        self.assertEqual(len(self.fake.applied), 1)

    def test_a_question_box_that_holds_the_turn_open_shows_waiting(self):
        """Plan 4 step 7: Desktop's question box keeps the turn open (no Stop); the session's status says `waiting`."""
        self.pin()
        self.a.ask({"text": "Make every card's corners rounder."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nMake every card's corners rounder.")
        self.assertEqual(self.a.view()["text"], "Claude working")
        self.t.signal = {"state": "ok", "status": "waiting", "waitingFor": "input needed"}
        v = self.a.view()
        self.assertEqual((v["state"], v["text"]), ("waiting", "Waiting for your answer in chat"))
        self.assertEqual(self.a.request["state"], "working")  # shown, not stored
        self.t.signal = {"state": "ok", "status": "busy", "waitingFor": None}
        self.assertEqual(self.a.view()["text"], "Claude working")

    def test_a_question_with_no_file_waits_and_clears_at_the_next_prompt(self):
        self.pin()
        self.a.ask({"text": "Change the token's own value."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nChange the token's own value.")
        self.hook("Stop", last="That touches 52 files and 802 snapshots. Should I go ahead? ")
        self.assertEqual(self.a.view()["text"], WAITING)
        self.hook("UserPromptSubmit", prompt="yes")  # the user answers in chat
        self.assertEqual(self.a.view()["text"], "Claude working")
        self.q.add_files([{"rel": "pkgs/ds/Sources/DesignSystem/Space.swift", "old": "a", "new": "b"}])
        self.hook("Stop", last="Done.")
        self.assertTrue(wait_for(lambda: self.a.view()["state"] == "done"))

    def transcript(self, *rows):
        path = Path(self.tmp.name) / "t.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))
        return str(path)

    @staticmethod
    def prompt_row(text):
        return {"type": "user", "message": {"role": "user", "content": text}}

    @staticmethod
    def wrap_up_row(ask=None):
        inp = {"recap": "Nothing changed yet."}
        if ask:
            inp.update(ask=ask, blocked=True)
        return {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": inp}]}}

    def test_a_desktop_question_in_wrap_up_waits(self):
        """Desktop puts the question in the next-step box; the text ends in "." (step 8 check, the token request)."""
        self.pin()
        self.a.ask({"text": "Change the token's own value."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nChange the token's own value.")
        t = self.transcript(self.prompt_row(FIRST_LINE + "\n\nChange the token's own value."),
                            {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ok"}]}},
                            self.wrap_up_row(ask="Set space.4 to 18px again and regenerate Tokens.swift?"),
                            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Se confirmar, ponho."}]}})
        self.hook("Stop", last="Se confirmar, ponho 18px de novo.", transcript=t)
        self.assertEqual(self.a.view()["text"], WAITING)
        self.hook("UserPromptSubmit", prompt="No, keep 16")
        self.hook("Stop", last="Certo, fica em 16px.")
        self.assertEqual(self.a.view()["text"], REPLIED)

    def test_a_wrap_up_from_an_earlier_turn_does_not_count(self):
        t = self.transcript(self.wrap_up_row(ask="Old question?"), self.prompt_row("x"), self.wrap_up_row())
        self.assertIsNone(transcript_ask(t))
        self.assertIsNone(transcript_ask(self.transcript(self.prompt_row("x"))))
        self.assertIsNone(transcript_ask(str(Path(self.tmp.name) / "missing.jsonl")))
        self.assertIsNone(transcript_ask(None))

    def test_no_file_and_no_question_is_replied_not_done(self):
        self.pin()
        self.a.ask({"text": "What is this padding?"})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nWhat is this padding?")
        t = self.transcript(self.prompt_row(FIRST_LINE), self.wrap_up_row())
        self.hook("Stop", last="It is Space.s4, 16 pt.", transcript=t)
        self.assertEqual(self.a.view(), {"id": 1, "state": "replied", "text": REPLIED})

    def test_a_question_without_a_question_mark_shows_replied(self):
        """Slice 9 step 2 (#39 Q2, accepted): a question with no "?" reads as a reply; "Claude replied in chat" still sends
        the person to the chat, and a looser guess would show "Waiting" on replies that aren't questions."""
        self.pin()
        self.a.ask({"text": "Change the token's own value."})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nChange the token's own value.")
        t = self.transcript(self.prompt_row(FIRST_LINE), self.wrap_up_row())
        self.hook("Stop", last="That touches 52 files. Tell me if I should go ahead.", transcript=t)
        self.assertEqual(self.a.view(), {"id": 1, "state": "replied", "text": REPLIED})

    def test_a_question_after_a_file_changed_is_not_waiting(self):
        self.pin()
        self.a.ask({"text": "x"})
        self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n\nx")
        self.q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"}])
        self.hook("Stop", last="Done. Want me to update the tests too?")
        self.assertTrue(wait_for(lambda: self.a.view()["state"] == "done"))

    def test_a_typed_turn_with_no_request_shows_nothing(self):
        self.pin()
        self.hook("UserPromptSubmit", prompt="hello")
        self.hook("Stop", last="Hi?")
        self.assertIsNone(self.a.view())

    def test_ends_with_question_ignores_spaces_quotes_and_markup(self):
        for text in ("Go ahead?", "Go ahead?  ", "**Go ahead?**", "“Go ahead?”", "`x`?\n", "Go ahead?)"):
            self.assertTrue(ends_with_question(text), text)
        for text in ("Done.", "", None, "Is it? Yes.\n\nDone.", "Ran `x?y` and it passed.", "```\na?\n```"):
            self.assertFalse(ends_with_question(text), text)

    def test_a_question_inside_the_last_paragraph_counts(self):
        """The step 8 check: Claude asked mid-paragraph and ended with a sentence that tells how to answer."""
        real = ("Não mudei o `space.4`: há pouco você me disse para deixar em 16. O inspetor mandou o mesmo pedido de novo, e "
                "como ele muda um token de design usado em 65 lugares, quero ouvir de você aqui no chat antes de mexer.\n\n"
                "Nenhum arquivo mudou, e `space.4` continua em 16px. Você quer mudar para 18px agora? Se sim, responda aqui "
                "que eu faço e gero o `Tokens.swift` de novo.")
        self.assertTrue(ends_with_question(real))
        self.assertTrue(ends_with_question("Is it? Yes."))

    # MARK: what Claude is told

    def test_session_start_gets_the_plugin_text(self):
        out = self.hook("SessionStart")
        self.assertEqual(out["output"]["hookSpecificOutput"]["additionalContext"], PLUGIN_TEXT)
        self.assertIn("Waiting for your answer in chat", PLUGIN_TEXT)
        self.assertIn("AGENTS.md", PLUGIN_TEXT)

    def test_the_inspector_skill_holds_the_same_text(self):
        skill = Path(__file__).resolve().parents[2] / "plugins/live-edit/skills/inspector/SKILL.md"
        self.assertIn(PLUGIN_TEXT, skill.read_text())

    def test_session_start_outside_the_served_folder_is_silent(self):
        out = io.BytesIO()
        self.t.on_hook({"event": "SessionStart", "input": {"session_id": "x", "cwd": "/elsewhere"}}, out)
        self.assertEqual(json.loads(out.getvalue()), {"output": None})

    def test_a_typed_prompt_gets_the_selection_line(self):
        self.pin()
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="hi")["output"])
        self.hook("Stop", last="ok")
        self.a.selected({"selection": self.SEL})
        out = self.hook("UserPromptSubmit", prompt="hi")
        self.assertEqual(out["output"]["hookSpecificOutput"]["additionalContext"],
                         "Selected in the Swift Live Edit inspector: `pkgs/ds/Sources/DesignSystem/Row.swift:42:9` (`ActivityRow`)")

    def test_the_selection_line_names_the_custom_modifiers_applied(self):
        # slice 7 step 9 (#10): the call site, then what styles it
        self.pin()
        self.h.edits.styled_by = lambda sel: [{"name": "typeStyle", "path": "pkgs/ds/LineHeight.swift", "line": 38,
                                               "params": True}, {"name": "capMiddle", "path": "pkgs/ds/Cap.swift",
                                                                 "line": 4, "params": False}]
        self.a.selected({"selection": self.SEL})
        out = self.hook("UserPromptSubmit", prompt="hi")
        self.assertEqual(out["output"]["hookSpecificOutput"]["additionalContext"],
                         "Selected in the Swift Live Edit inspector: `pkgs/ds/Sources/DesignSystem/Row.swift:42:9` (`ActivityRow`)"
                         ", styled by `typeStyle(…)` (`pkgs/ds/LineHeight.swift:38`), `capMiddle()` (`pkgs/ds/Cap.swift:4`)")

    def test_a_failing_styled_by_leaves_the_plain_line(self):
        self.h.log = lambda *a, **k: None

        def boom(sel):
            raise OSError("gone")
        self.h.edits.styled_by = boom
        self.assertEqual(self.a.selection_line(self.SEL),
                         "Selected in the Swift Live Edit inspector: `pkgs/ds/Sources/DesignSystem/Row.swift:42:9` (`ActivityRow`)")

    def test_a_row_request_carries_its_origin(self):
        from helper.asks import NEW_VALUE, prepared
        row = {"prop": "width", "label": "Width", "set": "metric", "value": "SnapshotHeaderMetrics.arrow.width",
               "readOnly": True, "hint": "a constant that is an expression",
               "origin": {"kind": "metric", "name": "SnapshotHeaderMetrics.arrow", "path": "ds/SnapshotHeader.swift",
                          "line": 8, "uses": 3}}
        text = prepared("row", {"path": "ds/SnapshotHeader.swift", "line": 75, "name": "Image"}, row,
                        info={"places": ["ds/SnapshotHeader.swift:75", "ds/SnapshotHeader.swift:76", "app/Back.swift:9"]})
        self.assertEqual(text, "Change the width of this Image (`ds/SnapshotHeader.swift:75`). It's "
                               "`SnapshotHeaderMetrics.arrow.width` now. It comes from `SnapshotHeaderMetrics.arrow` "
                               "(`ds/SnapshotHeader.swift:8`), used 3 times (`ds/SnapshotHeader.swift:75`, "
                               "`ds/SnapshotHeader.swift:76`, `app/Back.swift:9`). The panel can't change it here: a "
                               "constant that is an expression. Change it to: " + NEW_VALUE)

    def test_a_panel_request_does_not_get_the_selection_line_twice(self):
        self.pin()
        self.a.selected({"selection": self.SEL})
        self.assertIsNone(self.hook("UserPromptSubmit", prompt=FIRST_LINE + "\n…")["output"])

    def test_an_unpinned_session_gets_no_line(self):
        self.pin()
        self.a.selected({"selection": self.SEL})
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="hi", sid="other")["output"])

    def test_page_closed_line_after_ten_seconds_without_a_poll(self):
        self.pin()
        self.h.last_page = time.time() - 11
        out = self.hook("UserPromptSubmit", prompt="hi")
        self.assertEqual(out["output"]["hookSpecificOutput"]["additionalContext"], PAGE_CLOSED_LINE)
        self.hook("Stop", last="ok")
        self.h.last_page = time.time()
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="hi")["output"])


if __name__ == "__main__":
    unittest.main()
