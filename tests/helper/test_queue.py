"""Plan 2 step 3: the apply queue (coalescing, module order, settling, a panel edit behind waiting files). No app."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.helper import support  # noqa: F401
from helper import applyqueue
from helper.applyqueue import ApplyQueue, ModuleOrder


def tree(root: Path) -> SimpleNamespace:
    files = {
        "pkgs/ds/Sources/DesignSystem/Space.swift": "public enum Space {}\n",
        "pkgs/kit/Sources/Core/Model.swift": "import Foundation\n",
        "pkgs/kit/Sources/FeatureInbox/InboxView.swift": "import SwiftUI\nimport DesignSystem\n@preconcurrency import Core\n",
        "pkgs/kit/Sources/FeatureAll/All.swift": "import FeatureInbox\n",
        "app/App/AppView.swift": "import FeatureAll\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return SimpleNamespace(worktree=root, facts=SimpleNamespace(packages=["pkgs/ds", "pkgs/kit"]))


class FakeEdits:
    def __init__(self, ctx, apply_s=0.05):
        self.c = ctx
        self.lock = threading.Lock()
        self.applied: list[tuple] = []
        self.apply_s = apply_s
        self.h = SimpleNamespace(log=lambda *a, **k: None)

    def ctx(self):
        return self.c

    def apply_files(self, items):
        for i in items:
            time.sleep(self.apply_s)
            self.applied.append(("file", i["rel"], i["new"]))


def wait_for(cond, limit=5.0):
    end = time.time() + limit
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class ModuleOrderTests(unittest.TestCase):
    def test_lower_modules_first_app_last(self):
        with tempfile.TemporaryDirectory() as d:
            order = ModuleOrder()
            order.refresh(tree(Path(d)))
            r = order.rank
            self.assertEqual(r("pkgs/ds/Sources/DesignSystem/Space.swift"), 0)
            self.assertEqual(r("pkgs/kit/Sources/Core/Model.swift"), 0)
            self.assertEqual(r("pkgs/kit/Sources/FeatureInbox/InboxView.swift"), 1)
            self.assertEqual(r("pkgs/kit/Sources/FeatureAll/All.swift"), 2)
            self.assertEqual(r("app/App/AppView.swift"), 3)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = tree(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_reverse_saves_apply_in_module_order(self):
        e = FakeEdits(self.ctx)
        q = ApplyQueue(e)
        for rel in ("app/App/AppView.swift", "pkgs/kit/Sources/FeatureInbox/InboxView.swift",
                    "pkgs/ds/Sources/DesignSystem/Space.swift"):
            q.add_files([{"rel": rel, "old": "a", "new": "b"}])
            time.sleep(0.06)  # within the settle window, in separate watcher looks
        self.assertTrue(wait_for(lambda: len(e.applied) == 3))
        self.assertEqual([a[1] for a in e.applied], ["pkgs/ds/Sources/DesignSystem/Space.swift",
                                                     "pkgs/kit/Sources/FeatureInbox/InboxView.swift", "app/App/AppView.swift"])

    def test_repeated_saves_coalesce_newest_wins(self):
        e = FakeEdits(self.ctx)
        q = ApplyQueue(e)
        for n in range(5):
            q.add_files([{"rel": "app/App/AppView.swift", "old": "v0", "new": f"v{n + 1}"}])
            time.sleep(0.05)
        self.assertTrue(wait_for(lambda: e.applied))
        time.sleep(applyqueue.SETTLE_S + 0.2)
        self.assertEqual(e.applied, [("file", "app/App/AppView.swift", "v5")])

    def test_panel_edit_goes_behind_waiting_files_and_later_files_behind_it(self):
        e = FakeEdits(self.ctx, apply_s=0.3)
        q = ApplyQueue(e)
        q.add_files([{"rel": "app/App/AppView.swift", "old": "a", "new": "b"},
                     {"rel": "pkgs/kit/Sources/Core/Model.swift", "old": "a", "new": "b"}])
        result = {}

        def panel():
            result["r"] = q.run_panel(lambda: e.applied.append(("panel",)) or "landed")
        t = threading.Thread(target=panel)
        t.start()
        time.sleep(0.05)
        q.add_files([{"rel": "pkgs/ds/Sources/DesignSystem/Space.swift", "old": "a", "new": "b"}])  # after the panel edit
        t.join(5)
        self.assertEqual(result["r"], "landed")
        self.assertTrue(wait_for(lambda: len(e.applied) == 4))
        self.assertEqual([a[0] if a[0] == "panel" else a[1] for a in e.applied],
                         ["pkgs/kit/Sources/Core/Model.swift", "app/App/AppView.swift", "panel",
                          "pkgs/ds/Sources/DesignSystem/Space.swift"])

    def test_a_panel_edit_with_nothing_waiting_does_not_settle(self):
        e = FakeEdits(self.ctx)
        q = ApplyQueue(e)
        t = time.time()
        self.assertEqual(q.run_panel(lambda: "ok"), "ok")
        self.assertLess(time.time() - t, 0.15)


if __name__ == "__main__":
    unittest.main()
