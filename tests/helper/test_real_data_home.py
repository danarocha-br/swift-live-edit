"""Slice 10 step 7a: real data isn't offered for an app on the private home folder (`"redirect": "home"`; plan §8 row 3).

The panel's data line has no `Use real data…` for it and says why, the button built on its own is disabled, and the routes
refuse it whatever the page asks, from the plan or, after a restart, from the config. Scratch home only (rule 18).
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from tests.helper import support  # noqa: F401
from helper import datamode
from helper.config import DataSection
from helper.paths import Paths

HOME_SENTENCE = ("Real data isn't offered for Ordinary: it runs in a private home folder of its own, so its data can't be "
                 "reached from this run. Your real data isn't touched.")


class Watch:
    started, confirmed_at = 0.0, 1.0


def plan(base="applicationSupport", redirect="home"):
    out = {"mode": "copy", "base": base, "dataCode": ["Ordinary/OrdinaryApp.swift"], "copy": {"madeAt": 0}}
    if redirect:
        out["redirect"] = redirect
    return out


class DataLineTests(unittest.TestCase):
    def test_no_real_data_button_and_the_reason(self):
        for base in ("applicationSupport", "container"):
            with self.subTest(base):
                line = datamode.data_line(plan(base), Watch(), "Ordinary")
                self.assertEqual([b["label"] for b in line["buttons"]], ["Refresh copy"])
                self.assertEqual(line["realNote"], HOME_SENTENCE)
                self.assertNotIn("codeNote", line)

    def test_a_container_app_on_the_home_folder_still_says_default_settings(self):
        line = datamode.data_line(plan("container"), Watch(), "Ordinary")
        self.assertTrue(line["text"].endswith(" Runs with Ordinary's default settings."))

    def test_without_redirect_nothing_changes(self):
        line = datamode.data_line(plan(redirect=None), Watch(), "Tidepool")
        self.assertEqual([b["label"] for b in line["buttons"]], ["Refresh copy", "Use real data…"])
        self.assertNotIn("realNote", line)

    def test_the_button_on_its_own_is_disabled(self):
        button = datamode.real_button(plan(), None, "Ordinary")
        self.assertEqual((button["enabled"], button["title"]), (False, HOME_SENTENCE))
        self.assertNotIn("confirm", button)
        self.assertTrue(datamode.real_button(plan(redirect=None), None, "Tidepool")["enabled"])


class GateTests(unittest.TestCase):
    def rd(self, data_plan, config_data):
        class H:
            worktree = Path("/tmp")
            app_rec = {"data": data_plan}
        rd = datamode.RealData.__new__(datamode.RealData)
        rd.h = H()
        rd._ctx = lambda: NS(facts=NS(app_module="Ordinary", app_name="Ordinary"), config=NS(data=config_data))
        return rd

    def test_the_gate_refuses_from_the_plan(self):
        refused = self.rd(plan(), NS(base="applicationSupport", redirect=None))._gate()
        self.assertEqual((refused["ok"], refused["id"], refused["sentence"]), (False, "real-data-home", HOME_SENTENCE))

    def test_the_gate_refuses_from_the_config_after_a_restart(self):
        refused = self.rd(plan(redirect=None), NS(base="applicationSupport", redirect="home"))._gate()
        self.assertEqual(refused["id"], "real-data-home")

    def test_its_reason_wins_over_the_containers(self):
        self.assertEqual(self.rd(plan("container"), NS(base="container", redirect="home"))._gate()["id"], "real-data-home")

    def test_confirm_and_start_never_reach_the_real_file(self):
        rd = self.rd(plan(), NS(base="applicationSupport", redirect="home"))
        for route in (rd.confirm, rd.start):
            with self.subTest(route.__name__):
                self.assertEqual(route()["id"], "real-data-home")

    def test_an_app_with_a_redirect_entry_keeps_its_gate(self):
        rd = self.rd(plan(redirect=None), NS(base="applicationSupport", redirect=None))
        rd._routes = lambda: None
        self.assertIsNone(rd._gate())


class PlanTests(unittest.TestCase):
    """`ensure_copy` and `refresh_copy` put `redirect` in the plan, so the data line knows without the config."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # The plugin's data inside the home, as Claude Code keeps it: a private home outside it is refused (7b).
        self.paths = Paths(home=Path(self.tmp.name) / "home", plugin_data=Path(self.tmp.name) / "home" / "pdata")
        self.data = DataSection(none=False, folder=None, file="default.store", redirect="home")
        self.real = self.paths.app_home / "Library" / "Application Support"
        self.real.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def make_db(self):
        con = sqlite3.connect(self.real / "default.store")
        con.execute("CREATE TABLE t (x)")
        con.commit()
        con.close()

    def test_every_plan_carries_it(self):
        none = datamode.ensure_copy(self.paths, self.data, "Ordinary", "Ordinary")
        self.assertEqual((none["mode"], none.get("redirect")), ("no-file", "home"))
        self.make_db()
        made = datamode.ensure_copy(self.paths, self.data, "Ordinary", "Ordinary")
        self.assertEqual((made["mode"], made["made"], made.get("redirect")), ("copy", True, "home"))
        kept = datamode.ensure_copy(self.paths, self.data, "Ordinary", "Ordinary")
        self.assertEqual((kept["made"], kept.get("redirect")), (False, "home"))
        refreshed = datamode.refresh_copy(self.paths, self.data, "Ordinary", "Ordinary")
        self.assertEqual(refreshed.get("redirect"), "home")
        self.assertTrue(str(made["folder"]).startswith(str(self.paths.copies)))

    def test_a_redirect_entry_app_has_none(self):
        data = DataSection(none=False, folder="live-edit-stand-in-u", file="u.sqlite")
        self.assertNotIn("redirect", datamode.ensure_copy(self.paths, data, "StandIn", "StandIn"))


if __name__ == "__main__":
    unittest.main()
