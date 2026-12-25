"""Slice 10 step 12's follow-up: an iCloud app started from chat (`/swift-live-edit:run`) can reach `Start anyway`. Q15 holds:
the start waits until the user presses it, also with `"data": "none"`.

Three parts: the helper on a scratch copy of the sample app (a start from chat, then what the page's button calls), the
run skill's text, and the page's data panel run in node with a small DOM. No app is built or launched."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import sample_app, support
from helper import appctl, build, daemon, datamode, edits, injection, pins, setup, turns
from helper.ledger import ensure_state_folders
from helper.paths import Paths, clone_id
from helper.reasons import mark_repair

SENTENCE = "Ordinary syncs its data with iCloud, so a copy can't protect it."
HOME_CONFIG = {"schema": 1, "data": {"redirect": "home", "base": "container", "file": "default.store"}}
# `"data": "none"` is refused for an app whose code keeps data, so that one is an app that only talks to CloudKit.
CLOUD_ONLY = ("import CloudKit\nimport SwiftUI\n\n@main\nstruct OrdinaryApp: App {\n    let box = CKContainer.default()\n"
              "    var body: some Scene {\n        WindowGroup {\n            Text(\"a\")\n        }\n    }\n}\n")


@unittest.skipUnless(Path("/usr/bin/xcodebuild").exists(), "needs Xcode")
class StartFromChat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(os.path.realpath(tmp.name))
        self.paths = Paths(home=self.base / "home", plugin_data=self.base / "home" / "plugin-data")
        ensure_state_folders(self.paths)
        self.stopped_at = []
        for target, name, fake in (
                (pins, "status", lambda paths: {"state": "ok"}),
                (setup, "generate", lambda ctx, ledger, before_copy=None: {}),
                # The first thing after the data copy: getting here is getting past the hold, and nothing after it runs.
                (injection, "stop", self.stop_here),
                (injection, "start", self.never("injection.start")),
                (build, "build", self.never("build.build")),
                (appctl, "launch", self.never("appctl.launch"))):
            patch = mock.patch.object(target, name, fake)
            patch.start()
            self.addCleanup(patch.stop)
        self.h = daemon.H = daemon.Helper(self.paths)
        self.web = type("Web", (), {"routes": {}})
        edits.install(self.h, self.web)
        datamode.install(self.h, self.web)
        self.h.on_setup_begin = None  # no SourceKit-LSP
        self.addCleanup(setattr, self.h, "worktree", None)  # the branch watcher leaves the folder before it goes

    def stop_here(self, *a, **k):
        self.stopped_at.append("stop InjectionNext")
        raise RuntimeError("the test stops here")

    def never(self, name):
        def f(*a, **k):
            raise AssertionError(f"{name} was called")
        return f

    def app(self, config: dict) -> Path:
        folder = sample_app.make(None, self.base / "app")
        if config["data"] == "none":
            for swift in (folder / "Ordinary").glob("*.swift"):
                swift.unlink()
            (folder / sample_app.APP).write_text(CLOUD_ONLY)
        else:
            swift = folder / "Ordinary/WelcomeNotes.swift"
            swift.write_text("import CloudKit\n" + swift.read_text())
        (folder / "live-edit.json").write_text(json.dumps(config))
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "the app"]):
            subprocess.run(["/usr/bin/git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                           check=True)
        return folder

    def ctl(self, msg: dict) -> dict:
        handler = daemon.CtlHandler.__new__(daemon.CtlHandler)
        handler.rfile = io.BytesIO((json.dumps(msg) + "\n").encode())
        handler.wfile = io.BytesIO()
        handler.request = None
        handler.handle()
        return json.loads(handler.wfile.getvalue().decode().splitlines()[-1])

    def start(self, folder: Path) -> dict:
        return mark_repair(self.ctl({"type": "run", "worktree": str(folder)}))  # what `swift-live-edit start` prints

    def assert_held(self, reply: dict) -> None:
        self.assertFalse(reply["ok"], reply)
        self.assertEqual((reply["refusal"]["id"], reply["refusal"]["sentence"]), ("cloud-store", SENTENCE), reply)
        self.assertNotIn("repair", reply)
        self.assertEqual(self.stopped_at, [])  # nothing past the data copy

    def press_start_anyway(self) -> None:
        """What the page's button calls, in its order."""
        self.assertTrue(self.web.routes["/api/cloud-start"]({})["ok"])
        self.assertTrue(self.web.routes["/api/rebuild"]({})["ok"])
        end = time.monotonic() + 60
        while self.h.edits.routes.rebuilding and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(self.h.edits.routes.rebuilding, "the Rebuild didn't finish")

    def test_the_page_can_be_opened_after_the_refusal_and_start_anyway_lifts_it(self):
        for name, config in (("a private home", HOME_CONFIG), ("data none", {"schema": 1, "data": "none"})):
            with self.subTest(name):
                shutil.rmtree(self.base / "app", ignore_errors=True)
                shutil.rmtree(self.paths.apps_root, ignore_errors=True)
                self.stopped_at.clear()
                folder = self.app(config)
                self.assert_held(self.start(folder))
                # No app, and the page still gets its link and the answer it draws the button from.
                self.assertTrue(self.ctl({"type": "ticket"})["url"].startswith("http://127.0.0.1:"))
                status = self.h.status()
                self.assertEqual((status["app"], status["setup"]["last"]["refusal"]["id"]), (False, "cloud-store"))
                self.assert_held(self.start(folder))  # still waiting: asking again doesn't answer it
                self.assertFalse(self.paths.cloud_record(clone_id(folder)).exists())

                self.press_start_anyway()
                self.assertTrue(self.paths.cloud_record(clone_id(folder)).exists())
                self.assertEqual(self.stopped_at, ["stop InjectionNext"], self.h.setup["last"])
                steps = {s["step"]: s["ok"] for s in self.h.setup["last"]["steps"]}
                self.assertTrue(steps["copy data"], steps)

    def test_a_press_inside_an_open_turn_starts_nothing_and_the_next_one_does(self):
        turns.install(self.h, self.web)
        folder = self.app(HOME_CONFIG)
        chat = {"cwd": str(folder), "session_id": "s1"}  # the chat that runs `/swift-live-edit:run`
        self.assert_held(self.ctl({"type": "run", "worktree": str(folder),
                                   "session": {"CLAUDE_CODE_SESSION_ID": "s1", "cwd": str(folder)}}))
        self.h.turns.on_hook({"event": "UserPromptSubmit", "input": chat}, io.BytesIO())
        self.assertTrue(self.web.routes["/api/cloud-start"]({})["ok"])
        self.assertEqual(self.web.routes["/api/rebuild"]({}).get("id"), "turn-busy")
        self.assertEqual(self.stopped_at, [])
        self.h.turns.on_hook({"event": "Stop", "input": chat}, io.BytesIO())
        self.press_start_anyway()
        self.assertEqual(self.stopped_at, ["stop InjectionNext"], self.h.setup["last"])


class RunSkill(unittest.TestCase):
    def test_the_start_opens_the_page_and_never_presses(self):
        text = (support.PLUGIN_ROOT / "skills/run/SKILL.md").read_text()
        step = " ".join(text[text.index("5. Run `swift-live-edit start"):text.index("6. Run `swift-live-edit ticket")].split())
        for said in ("When `refusal.id` is `cloud-store`", '`"data": "none"`', "open the inspector page as step 6 does",
                     "nothing starts until they press `Start anyway` there", "Never press `Start anyway` for them"):
            self.assertIn(said, step)


DOM = """
class E {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ''; this.textContent = '';
    this.disabled = false; this.on = {}; this.classList = { toggle() {} }; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren() { this.children = []; }
  addEventListener(name, f) { this.on[name] = f; }
}
const nodes = {};
const $ = id => nodes[id] ||= new E(id);
const document = { createElement: t => new E(t), body: new E('body') };
const opened = [], calls = [];
function openDrawer(which) { opened.push(which); }
async function api(path) { calls.push(path); return { ok: true }; }
function poll() {}
let helper;
const all = n => [n, ...n.children.flatMap(all)];
const panel = () => ({
  chip: $('chipDataText').textContent,
  lines: all($('dataLine')).filter(n => n.tag === 'div' && n.textContent).map(n => n.textContent),
  buttons: all($('dataLine')).filter(n => n.tag === 'button').map(n => [n.textContent, n.disabled]),
});
const press = name => all($('dataLine')).find(n => n.tag === 'button' && n.textContent === name).on.click();
const draw = state => { helper = state; drawData(); return panel(); };
const held = (time, extra) => ({ app: false, setup: { running: false,
  last: { ok: false, time, refusal: { id: 'cloud-store', sentence: 'S syncs.', buttons: ['Try again'] } } }, ...extra });
const running = { app: true, data: { id: 'copy-mode', text: 'On a copy.' } };
"""
WORKING = "Claude is working. Press Start anyway after it finishes."
ASKING = [["Cancel", False], ["Start anyway", False]]


class DataPanel(unittest.TestCase):
    """`drawData` and `cloudHold` as they are in page.js."""

    def run_js(self, body: str):
        node = shutil.which("node")
        if not node:
            self.skipTest("node isn't installed")
        js = (support.PLUGIN_ROOT / "page/page.js").read_text()
        el = js[js.index("function el("):].split("\n", 1)[0]
        start = js.index("let dataKey = ''")
        end = js.index("\n}\n", js.index("function drawData(")) + 3
        prog = f"{DOM}\n{el}\n{js[start:end]}\n(async () => {{ {body} }})();"
        return json.loads(subprocess.run([node, "-e", prog], capture_output=True, text=True, check=True).stdout)

    def test_a_held_first_start_asks_and_start_anyway_runs_it(self):
        out = self.run_js("""
            const first = draw(held('10:00:00'));
            await press('Start anyway');
            console.log(JSON.stringify([first, calls, opened]));""")
        self.assertEqual(out, [{"chip": "Not started", "lines": ["S syncs."], "buttons": ASKING},
                               ["/api/cloud-start", "/api/rebuild"], ["data"]])

    def test_a_start_held_while_an_app_is_up_asks_above_that_apps_line(self):
        out = self.run_js("""
            const a = draw(held('10:00:00', running));
            const b = draw(held('10:00:00', { app: true, data: { id: 'real-data-banner', colour: 'real', text: 'Real.' } }));
            console.log(JSON.stringify([a, b, opened]));""")
        self.assertEqual(out, [{"chip": "Copy of data", "lines": ["S syncs.", "On a copy."], "buttons": ASKING},
                               {"chip": "Real data", "lines": ["S syncs.", "Real."], "buttons": ASKING},
                               ["data", "data"]])

    def test_cancel_stands_for_that_start_only(self):
        out = self.run_js("""
            draw(held('10:00:00'));
            press('Cancel');
            const cancelled = panel();
            const again = draw(held('10:05:00'));
            draw(held('10:05:00', running));
            press('Cancel');
            console.log(JSON.stringify([cancelled, again, panel(), calls]));""")
        self.assertEqual(out, [{"chip": "Not started", "lines": ["Not started."], "buttons": []},
                               {"chip": "Not started", "lines": ["S syncs."], "buttons": ASKING},
                               {"chip": "Copy of data", "lines": ["Not started.", "On a copy."], "buttons": []}, []])

    def test_start_anyway_waits_while_claude_is_working(self):
        out = self.run_js("""
            const busy = draw(held('10:00:00', { turnBusy: true }));
            const after = draw(held('10:00:00', { turnBusy: false }));
            console.log(JSON.stringify([busy, after]));""")
        self.assertEqual(out, [{"chip": "Not started", "lines": ["S syncs.", WORKING],
                                "buttons": [["Cancel", False], ["Start anyway", True]]},
                               {"chip": "Not started", "lines": ["S syncs."], "buttons": ASKING}])

    def test_another_refusal_leaves_a_running_apps_line_as_it_was(self):
        out = self.run_js("""
            console.log(JSON.stringify(draw({ ...running, setup: { running: false,
              last: { ok: false, time: '10:00:00', refusal: { id: 'copy-busy', sentence: 'Busy.' } } } })));""")
        self.assertEqual(out, {"chip": "Copy of data", "lines": ["On a copy."], "buttons": []})


if __name__ == "__main__":
    unittest.main()
