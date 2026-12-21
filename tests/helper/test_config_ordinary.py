"""Plan 10 step 4: the config of an ordinary app (`data.redirect`, `window`, no `entryPoints`) and its refusals.

Rule 58: each app has one way of keeping off its real data. `"redirect": "home"` is the private home folder; without it a
`dataRedirect` or `dataRedirectInit` entry is required, as before. Both together are refused.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helper import support  # noqa: F401
from helper import config as C
from helper import setup
from helper.config import Config, DataSection
from helper.reasons import Refusal

ORDINARY = {"schema": 1, "data": {"redirect": "home", "base": "container", "file": "default.store"}}
REDIRECT_ENTRY = {"template": "dataRedirect", "file": "App/Db.swift", "anchor": "var url: URL {",
                  "args": {"case": "real", "fileName": "rawValue"}}
START_ENTRY = {"template": "reload-start", "file": "App/Panel.swift", "anchor": "let host = NSHostingView("}
ATTACH_ENTRY = {"template": "attach-window", "file": "App/Panel.swift", "anchor": "window.contentView = host",
                "args": {"window": "window"}}

# Two hand-written configs: a menu panel app's and a popup app's (Maccy's). Onboarding leaves both as they were.
TIDEPOOL = {
    "schema": 1,
    "entryPoints": [
        {"template": "reload-start", "file": "app/tidepool/SidePanel.swift", "anchor": "let host = NSHostingView("},
        {"template": "attach-window", "file": "app/tidepool/SidePanel.swift", "anchor": "window.contentView = host",
         "args": {"window": "window", "tabs": "tabs", "tabType": "PanelTab", "open": "show", "openWith": "inbox"}},
        {"template": "hold-keep-open", "file": "app/tidepool/SidePanel.swift", "anchor": "private func lostTheTop() {"},
        {"template": "root-id", "file": "app/tidepool/SidePanel.swift", "anchor": ".background(.bg)"},
        {"template": "dataRedirect", "file": "app/tidepool/DatabaseFile.swift", "anchor": "var url: URL {",
         "args": {"case": "real", "fileName": "rawValue"}},
    ],
    "data": {"folder": "Tidepool", "file": "tidepool.sqlite", "lock": "tidepool.lock", "backups": "Backups"},
    "copy": {"extra": ["app/config/Local.xcconfig"]},
    "components": ["DesignSystem"],
    "tag": {"exclude": ["packages/design-system/Sources/DesignSystem/components/SliderNotches.swift"]},
}
MACCY = {
    "schema": 1,
    "pictures": False,
    "entryPoints": [
        {"template": "reload-start", "file": "Maccy/FloatingPanel.swift", "anchor": "contentView = NSHostingView("},
        {"template": "attach-window", "file": "Maccy/FloatingPanel.swift", "anchor": "applyRoundedCorners()",
         "args": {"window": "self"}},
        {"template": "hold-keep-open", "file": "Maccy/FloatingPanel.swift",
         "anchor": "if NSApp.alertWindow == nil && !AppState.shared.suppressPopupAutoClose {"},
        {"template": "root-id", "file": "Maccy/FloatingPanel.swift", "anchor": ".ignoresSafeArea()"},
        {"template": "dataRedirectInit", "file": "Maccy/Storage.swift",
         "anchor": 'private let url = URL.applicationSupportDirectory.appending(path: "Maccy/Storage.sqlite")',
         "args": {"file": "Storage.sqlite"}},
    ],
    "data": {"base": "container", "folder": "MaccyLiveEditNoData", "file": "Storage.sqlite"},
}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "app/config").mkdir(parents=True)
        (self.root / "app/config/Local.xcconfig").write_text("X = 1\n")
        (self.root / "packages/design-system/Sources/DesignSystem/components").mkdir(parents=True)

    def write(self, doc) -> None:
        (self.root / "live-edit.json").write_text(doc if isinstance(doc, str) else json.dumps(doc, indent=2))

    def read(self, doc) -> Config:
        self.write(doc)
        return C.read(self.root)

    def refusal(self, doc) -> Refusal:
        self.write(doc)
        with self.assertRaises(Refusal) as cm:
            C.read(self.root)
        return cm.exception


class OrdinaryApp(Base):
    def test_the_whole_file_of_an_ordinary_app_reads(self):
        c = self.read(ORDINARY)
        self.assertEqual(c.entry_points, [])
        self.assertEqual(c.data.redirect, "home")
        self.assertIsNone(c.data.folder)
        self.assertEqual((c.data.file, c.data.base, c.data.none), ("default.store", "container", False))
        self.assertIsNone(c.window)

    def test_a_folder_may_still_be_given(self):
        c = self.read({**ORDINARY, "data": {**ORDINARY["data"], "folder": "Ordinary"}})
        self.assertEqual(c.data.folder, "Ordinary")

    def test_entry_points_may_be_an_empty_list(self):
        self.assertEqual(self.read({**ORDINARY, "entryPoints": []}).entry_points, [])

    def test_a_custom_window_names_its_entries_and_the_redirect(self):
        """Q10: Claude's entries for a custom panel, on the private home folder."""
        c = self.read({**ORDINARY, "entryPoints": [START_ENTRY, ATTACH_ENTRY]})
        self.assertEqual([e["template"] for e in c.entry_points], ["reload-start", "attach-window"])
        self.assertEqual(c.data.redirect, "home")

    def test_an_app_that_keeps_no_data_needs_no_entry_points(self):
        c = self.read({"schema": 1, "data": "none"})
        self.assertTrue(c.data.none)
        self.assertEqual(c.entry_points, [])

    def test_the_other_keys_keep_their_meaning(self):
        c = self.read({**ORDINARY, "project": "app/X.xcodeproj", "scheme": "Ordinary", "pictures": True,
                       "copy": {"extra": ["app/config/Local.xcconfig"]}, "tag": {"exclude": ["a/**"]}})
        self.assertEqual((c.project, c.scheme, c.pictures, c.copy_extra, c.tag_exclude),
                         ("app/X.xcodeproj", "Ordinary", True, ["app/config/Local.xcconfig"], ["a/**"]))


class Refusals(Base):
    def test_redirect_with_any_other_value(self):
        for value in ("real", "Home", "", None, 1, ["home"]):
            with self.subTest(value=value):
                r = self.refusal({**ORDINARY, "data": {**ORDINARY["data"], "redirect": value}})
                self.assertEqual(r.id, "data-bad-redirect")
                self.assertEqual(r.sentence, f"`data.redirect` `{value}` isn't one I know. The only one is `home`.")

    def test_redirect_together_with_a_redirect_entry(self):
        for entry in (REDIRECT_ENTRY, {"template": "dataRedirectInit", "file": "App/Db.swift", "anchor": "let url = x",
                                       "args": {"file": "default.store"}}):
            with self.subTest(entry["template"]):
                r = self.refusal({**ORDINARY, "entryPoints": [START_ENTRY, entry]})
                self.assertEqual(r.id, "redirect-and-entry")
                self.assertEqual(r.sentence, f"`data.redirect` and a `{entry['template']}` entry are both in `live-edit.json`. "
                                 "Each app has one way of keeping off its real data: keep one of them.")

    def test_folder_left_out_without_redirect(self):
        r = self.refusal({**TIDEPOOL, "data": {"file": "tidepool.sqlite"}})
        self.assertEqual(r.id, "data-folder-missing")
        self.assertEqual(r.sentence, "`data.folder` is missing. It can be left out only with `\"redirect\": \"home\"`: "
                         "add the folder, or add `redirect`.")

    def test_window_together_with_an_attach_window_entry(self):
        r = self.refusal({**ORDINARY, "window": "LibraryView", "entryPoints": [START_ENTRY, ATTACH_ENTRY]})
        self.assertEqual(r.id, "window-and-attach")
        self.assertEqual(r.sentence, "`window` and an `attach-window` entry are both in `live-edit.json`. The entry already "
                         "names the window: keep one of them.")

    def test_no_entry_points_and_no_redirect_is_todays_refusal_word_for_word(self):
        for doc in ({"schema": 1, "data": {"folder": "A", "file": "a.sqlite"}},
                    {"schema": 1, "entryPoints": [], "data": {"folder": "A", "file": "a.sqlite"}},
                    {"schema": 1}, {"schema": 1, "entryPoints": []}):
            with self.subTest(doc=doc):
                r = self.refusal(doc)
                self.assertEqual(r.id, "config-missing")
                self.assertEqual(r.sentence, "No config file for this app. Ask Claude to write one.")

    def test_an_entry_list_that_is_not_a_list_is_todays_refusal_even_with_a_redirect(self):
        for eps in ("", 0, {}, False):
            for data in (ORDINARY["data"], "none"):
                with self.subTest(eps=eps, data=data):
                    r = self.refusal({"schema": 1, "entryPoints": eps, "data": data})
                    self.assertEqual(r.id, "config-missing")

    def test_entries_without_a_redirect_of_either_kind_is_todays_refusal(self):
        r = self.refusal({**TIDEPOOL, "entryPoints": TIDEPOOL["entryPoints"][:1]})
        self.assertEqual(r.id, "redirect-missing")
        self.assertEqual(r.sentence, "No `dataRedirect` entry in `entryPoints`, so I can't keep this run off your real data. "
                         "Ask Claude to add it.")

    def test_the_names_are_still_checked_on_an_ordinary_app(self):
        r = self.refusal({**ORDINARY, "data": {**ORDINARY["data"], "folder": "../x"}})
        self.assertEqual(r.id, "data-bad-name")
        r = self.refusal({**ORDINARY, "data": {**ORDINARY["data"], "file": "a/b.store"}})
        self.assertEqual(r.id, "data-bad-name")
        r = self.refusal({**ORDINARY, "data": {"redirect": "home", "base": "container"}})
        self.assertEqual(r.id, "config-bad")
        self.assertIn("missing entry `data.file`", r.sentence)

    def test_an_unknown_key_in_data_is_still_refused(self):
        r = self.refusal({**ORDINARY, "data": {**ORDINARY["data"], "home": "/tmp/x"}})
        self.assertIn("unknown entry `data.home`", r.sentence)


class Window(Base):
    def test_a_type_name_is_read(self):
        self.assertEqual(self.read({**ORDINARY, "window": "LibraryView"}).window, "LibraryView")
        self.assertEqual(self.read({**ORDINARY, "window": "App.LibraryView"}).window, "App.LibraryView")

    def test_it_goes_with_an_app_that_keeps_no_data_too(self):
        self.assertEqual(self.read({"schema": 1, "data": "none", "window": "LibraryView"}).window, "LibraryView")

    def test_it_goes_with_the_entries_that_are_not_attach_window(self):
        c = self.read({**ORDINARY, "window": "LibraryView", "entryPoints": [START_ENTRY]})
        self.assertEqual(c.window, "LibraryView")

    def test_it_is_a_plain_name_never_code(self):
        for bad in ("LibraryView()", "Library View", "a;b", "", "1View", 3, ["LibraryView"], "x" * 70, "A\nB", "$(HOME)",
                    "LibraryView\n", "A.", ".A", "A..B", "A.1B", None):
            with self.subTest(bad=bad):
                r = self.refusal({**ORDINARY, "window": bad})
                self.assertEqual(r.id, "config-bad")
                self.assertIn("`window` must be the plain name of the window's root view", r.sentence)

    def test_it_is_not_checked_against_the_code(self):
        """Whether the type exists is the generator's question (step 5), not the config's."""
        self.assertEqual(self.read({**ORDINARY, "window": "NoSuchView"}).window, "NoSuchView")


class TodaysConfigs(Base):
    """The Tidepool and Maccy files read to the same `Config` as before this step."""

    def test_tidepool(self):
        c = self.read(TIDEPOOL)
        self.assertEqual(len(c.entry_points), 5)
        self.assertEqual(c.data, DataSection(none=False, folder="Tidepool", file="tidepool.sqlite", base="applicationSupport",
                                             lock="tidepool.lock", backups="Backups"))
        self.assertEqual((c.copy_extra, c.components, c.tag_exclude, c.pictures, c.window),
                         (["app/config/Local.xcconfig"], ["DesignSystem"],
                          ["packages/design-system/Sources/DesignSystem/components/SliderNotches.swift"], False, None))
        self.assertIsNone(c.data.redirect)

    def test_maccy(self):
        c = self.read(MACCY)
        self.assertEqual(c.data, DataSection(none=False, folder="MaccyLiveEditNoData", file="Storage.sqlite", base="container"))
        self.assertEqual([e["template"] for e in c.entry_points],
                         ["reload-start", "attach-window", "hold-keep-open", "root-id", "dataRedirectInit"])
        self.assertIsNone(c.window)

    def test_their_generator_options_are_unchanged(self):
        facts = C.ProjectFacts("app/Tidepool.xcodeproj", "Tidepool", ["app/tidepool"], ["packages/tidepool-kit"])
        opts = C.gen_options(self.read(TIDEPOOL), facts, None)
        self.assertEqual(opts["data"], {"folder": "Tidepool", "file": "tidepool.sqlite"})
        self.assertEqual(len(opts["entryPoints"]), 5)
        self.assertNotIn("redirect", opts)
        self.assertNotIn("window", opts)
        facts = C.ProjectFacts("Maccy.xcodeproj", "Maccy", ["Maccy"], [])
        opts = C.gen_options(self.read(MACCY), facts, None)
        self.assertEqual(opts["data"], {"folder": "MaccyLiveEditNoData", "file": "Storage.sqlite"})
        self.assertEqual([e["template"] for e in opts["entryPoints"]],
                         ["reload-start", "attach-window", "hold-keep-open", "root-id", "dataRedirectInit"])
        self.assertNotIn("redirect", opts)
        self.assertNotIn("window", opts)


class GeneratorOptions(Base):
    def test_no_folder_is_left_out_not_sent_as_null(self):
        facts = C.ProjectFacts("A.xcodeproj", "A", ["A"], [])
        opts = C.gen_options(self.read(ORDINARY), facts, None)
        self.assertEqual(opts["data"], {"file": "default.store"})
        self.assertEqual(opts["entryPoints"], [])
        self.assertTrue(json.dumps(opts))

    def test_redirect_and_window_reach_the_generator(self):
        """Plan 10 step 5: with them, `all` places the guard and the window hook in the App through `AppShape`."""
        facts = C.ProjectFacts("A.xcodeproj", "A", ["A"], [])
        opts = C.gen_options(self.read({**ORDINARY, "window": "LibraryView"}), facts, None)
        self.assertEqual((opts["redirect"], opts["window"], opts["entryPoints"]), ("home", "LibraryView", []))

    def test_no_window_is_left_out(self):
        facts = C.ProjectFacts("A.xcodeproj", "A", ["A"], [])
        opts = C.gen_options(self.read(ORDINARY), facts, None)
        self.assertEqual(opts["redirect"], "home")
        self.assertNotIn("window", opts)

    def test_data_none_with_no_entry_points_has_no_redirect(self):
        facts = C.ProjectFacts("A.xcodeproj", "A", ["A"], [])
        opts = C.gen_options(self.read({"schema": 1, "data": "none", "window": "LibraryView"}), facts, None)
        self.assertEqual((opts["entryPoints"], opts["window"]), ([], "LibraryView"))
        self.assertNotIn("redirect", opts)
        self.assertNotIn("data", opts)


class Paths(unittest.TestCase):
    """The data section gives its paths through methods, so no caller joins them itself."""

    HOME = Path("/Users/x")
    SUPPORT = HOME / "Library/Application Support"
    CONTAINER = HOME / "Library/Containers/org.ex.App/Data/Library/Application Support"

    def section(self, **kw):
        return DataSection(none=False, file="Storage.sqlite", bundle_id="org.ex.App", **kw)

    def test_with_a_folder(self):
        d = self.section(folder="Maccy")
        self.assertEqual(d.real_folder(self.HOME), self.SUPPORT / "Maccy")
        self.assertEqual(d.real_file(self.HOME), self.SUPPORT / "Maccy/Storage.sqlite")
        self.assertEqual(d.declared, "Maccy/Storage.sqlite")

    def test_in_a_container(self):
        d = self.section(folder="Maccy", base="container", lock="Storage.lock")
        self.assertEqual(d.real_file(self.HOME), self.CONTAINER / "Maccy/Storage.sqlite")
        self.assertEqual(d.real_lock(self.HOME), self.CONTAINER / "Maccy/Storage.lock")

    def test_with_no_folder_the_file_sits_directly_in_the_base(self):
        d = self.section()
        self.assertEqual(d.real_folder(self.HOME), self.SUPPORT)
        self.assertEqual(d.real_file(self.HOME), self.SUPPORT / "Storage.sqlite")
        self.assertEqual(d.declared, "Storage.sqlite")
        c = self.section(base="container")
        self.assertEqual(c.real_file(self.HOME), self.CONTAINER / "Storage.sqlite")

    def test_the_side_files_sit_beside_the_real_file(self):
        d = self.section(folder="Maccy")
        self.assertEqual(d.side_files(self.HOME),
                         [self.SUPPORT / "Maccy/Storage.sqlite-wal", self.SUPPORT / "Maccy/Storage.sqlite-shm"])
        self.assertEqual(self.section().side_files(self.HOME),
                         [self.SUPPORT / "Storage.sqlite-wal", self.SUPPORT / "Storage.sqlite-shm"])

    def test_no_lock_declared_gives_none(self):
        self.assertIsNone(self.section(folder="A").real_lock(self.HOME))

    def test_the_private_file_is_where_the_app_looks_inside_a_private_home(self):
        """The copy runs with the sandbox off, so even a container app looks in the plain Application Support."""
        private = Path("/Users/x/Library/Application Support/swift-live-edit/worktrees/ab/home")
        want = private / "Library/Application Support"
        self.assertEqual(self.section().private_file(private), want / "Storage.sqlite")
        self.assertEqual(self.section(folder="Maccy", base="container").private_file(private), want / "Maccy/Storage.sqlite")

    def test_a_section_with_no_data_has_no_paths(self):
        with self.assertRaises(AssertionError):
            DataSection(none=True).real_file(self.HOME)

    def test_the_source_key_tells_no_folder_from_a_folder(self):
        from helper import datamode
        self.assertNotEqual(datamode.key_for(self.section()), datamode.key_for(self.section(folder="Maccy")))
        self.assertEqual(datamode.key_for(self.section(folder="Maccy")),
                         datamode.key_for(DataSection(none=False, folder="Maccy", file="Storage.sqlite")))


class ReadConfigStarts(Base):
    """Step 7 launches on the private home folder, so the temporary refusal of steps 4 and 5 (`ordinary-app-not-built`) is
    gone: `read config` lets a redirect config through, after its own checks."""

    def cfg(self, doc) -> Config:
        return self.read(doc)

    def ctx(self, cfg, facts=None):
        return setup.Context(None, self.root, cfg, facts or C.ProjectFacts("A.xcodeproj", "A", ["A"], []))

    def test_a_redirect_config_starts(self):
        ctx = self.ctx(self.cfg(ORDINARY))
        with mock.patch.object(setup, "context", lambda paths, wt: ctx):
            self.assertIs(setup.read_config(None, self.root), ctx)
        self.assertFalse(hasattr(setup, "refuse_unbuilt"))

    def test_an_app_group_is_still_refused(self):
        cfg = self.cfg(ORDINARY)
        facts = C.ProjectFacts("A.xcodeproj", "A", ["A"], [], entitlements="A.entitlements", app_groups=["group.a"])
        with mock.patch.object(setup, "context", lambda paths, wt: self.ctx(cfg, facts)):
            with self.assertRaises(Refusal) as cm:
                setup.read_config(None, self.root)
        self.assertEqual(cm.exception.id, "app-group-entitlement")

    def test_a_real_contradiction_of_none_is_still_refused(self):
        """`data: none` with data code and no entry points: `data-none-contradicted`."""
        self.write({"schema": 1, "data": "none"})
        (self.root / "App.swift").write_text("import SwiftData\n")
        cfg = C.read(self.root)
        ctx = setup.Context(None, self.root, cfg, None)
        with mock.patch.object(setup, "context", lambda paths, wt: ctx), \
                mock.patch.object(setup.datamode, "scope_files", lambda c: ["App.swift"]):
            with self.assertRaises(Refusal) as cm:
                setup.read_config(None, self.root)
        self.assertEqual(cm.exception.id, "data-none-contradicted")

    def test_todays_configs_start_as_before(self):
        for doc in (TIDEPOOL, MACCY):
            ctx = self.ctx(self.cfg(doc))
            with mock.patch.object(setup, "context", lambda paths, wt: ctx):
                self.assertIs(setup.read_config(None, self.root), ctx)


if __name__ == "__main__":
    unittest.main()
