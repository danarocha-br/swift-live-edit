"""Plan 4 step 9: `base: "container"` (G3), on a scratch home with a fake container. Never a real container."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from tests.helper import support  # noqa: F401
from helper import config as C, datacheck, datamode
from helper.config import DataSection
from helper.paths import Paths, source_key
from helper.reasons import Refusal
from tests.helper.test_datacheck import build_stand_in
from tests.helper.test_project_facts import Runner, target
from tests.helper.test_queue import wait_for

PBX = """// !$*UTF8*$!
{
	objects = {
		AAAAAAAAAAAAAAAAAAAAAAA1 /* Maccy */ = {
			isa = PBXNativeTarget;
			buildConfigurationList = AAAAAAAAAAAAAAAAAAAAAAA2 /* Build configuration list for PBXNativeTarget "Maccy" */;
			name = Maccy;
			productType = "com.apple.product-type.application";
		};
		AAAAAAAAAAAAAAAAAAAAAAA2 /* Build configuration list for PBXNativeTarget "Maccy" */ = {
			isa = XCConfigurationList;
			buildConfigurations = (
				AAAAAAAAAAAAAAAAAAAAAAA3 /* Debug */,
				AAAAAAAAAAAAAAAAAAAAAAA4 /* Release */,
			);
		};
		AAAAAAAAAAAAAAAAAAAAAAA3 /* Debug */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				PRODUCT_BUNDLE_IDENTIFIER = @@ID@@;
			};
			name = Debug;
		};
		AAAAAAAAAAAAAAAAAAAAAAA4 /* Release */ = {
			isa = XCBuildConfiguration;
			buildSettings = {
				PRODUCT_BUNDLE_IDENTIFIER = org.example.Release;
			};
			name = Release;
		};
	};
}
"""

DOC = {"schema": 1, "entryPoints": [{"template": "dataRedirect", "file": "Maccy/Storage.swift",
                                     "anchor": "private let url = ", "args": {"case": "real", "fileName": "rawValue"}}],
       "data": {"base": "container", "folder": "Maccy", "file": "Storage.sqlite"}}


class ContainerConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Maccy").mkdir()
        (self.root / "Maccy/Storage.swift").write_text("    private let url = URL.applicationSupportDirectory\n")

    def tearDown(self):
        self.tmp.cleanup()

    def facts(self, bundle: str, doc=None):
        (self.root / "Maccy.xcodeproj").mkdir(exist_ok=True)
        (self.root / "Maccy.xcodeproj/project.pbxproj").write_text(PBX.replace("@@ID@@", bundle))
        (self.root / "live-edit.json").write_text(json.dumps(doc or DOC))
        cfg = C.read(self.root)
        # What Xcode says the Debug bundle id is (plan 10 step 3): canned, so the scratch project needn't be one Xcode reads.
        return cfg, C.project_facts(cfg, run=Runner([target("Maccy", bundle=bundle)]))

    def test_the_path_is_built_from_the_projects_debug_bundle_id(self):
        cfg, facts = self.facts("org.p0deje.Maccy")
        self.assertEqual(facts.bundle_id, "org.p0deje.Maccy")
        home = Path("/scratch/home")
        self.assertEqual(cfg.data.real_folder(home),
                         home / "Library/Containers/org.p0deje.Maccy/Data/Library/Application Support/Maccy")
        self.assertEqual(cfg.data.plain_base(home), home / "Library/Application Support")

    def test_a_bundle_id_in_the_config_is_an_unknown_key(self):
        doc = json.loads(json.dumps(DOC))
        doc["data"]["bundleId"] = "evil/../x"
        (self.root / "live-edit.json").write_text(json.dumps(doc))
        with self.assertRaises(Refusal) as cm:
            C.read(self.root)
        self.assertEqual(cm.exception.id, "data-unknown-key") if cm.exception.id.startswith("data") else None

    def test_a_bad_bundle_id_is_refused_by_name(self):
        for bad in ("org.ex/../evil", "org..evil", "../x", "$(PRODUCT_BUNDLE_IDENTIFIER_BASE).app", "noDots", "a" * 300 + ".b"):
            with self.subTest(bad=bad), self.assertRaises(Refusal) as cm:
                self.facts(bad)
            self.assertEqual(cm.exception.id, "data-bad-bundle-id")
            self.assertEqual(cm.exception.sentence, f"The app's bundle id `{bad}` isn't one I can build a container path from.")

    def test_a_real_data_plan_carries_the_container_folder(self):
        """Plan 4 step 12: the unsandboxed copy's own path would be the plain folder, so the plan names the container's."""
        from types import SimpleNamespace as NS
        cfg, facts = self.facts("org.p0deje.Maccy")
        paths = Paths(home=self.root / "home", plugin_data=self.root / "pdata")
        datamode.write_record(paths, "c" * 12, {"mode": "real", "safety": {"madeAt": 0}})
        plan = datamode.real_plan(paths, NS(config=cfg), "c" * 12)
        self.assertEqual(plan["realFolder"], str(paths.app_home / "Library/Containers/org.p0deje.Maccy/Data/Library"
                                                 "/Application Support/Maccy"))

    def test_application_support_keeps_its_source_key(self):
        d = DataSection(none=False, folder="Tidepool", file="tidepool.sqlite")
        self.assertEqual(datamode.key_for(d), source_key("applicationSupport", "Tidepool", "tidepool.sqlite"))
        c = DataSection(none=False, folder="Tidepool", file="tidepool.sqlite", base="container", bundle_id="a.b")
        self.assertNotEqual(datamode.key_for(c), datamode.key_for(d))

    def test_shared_stores_by_rule(self):
        self.assertEqual(datamode.shared_stores("Maccy", "container"), ["Keychain"])
        self.assertEqual(datamode.shared_stores("Other", "applicationSupport"),
                         ["UserDefaults", "Keychain", "any permission you granted it"])


class InterposableTests(unittest.TestCase):
    """Plan 4 step 14: the copy's classic project says `-interposable`, so InjectionNext offers no patch (a modal alert)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.copy = Path(self.tmp.name)
        (self.copy / "Maccy.xcodeproj").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_on(self, pbx: str) -> str:
        from helper import build
        (self.copy / "Maccy.xcodeproj/project.pbxproj").write_text(pbx)
        self.assertEqual(build.mark_interposable(self.copy, "Maccy.xcodeproj", "Maccy"), {"interposable": "added"})
        self.assertEqual(build.mark_interposable(self.copy, "Maccy.xcodeproj", "Maccy"), {"interposable": "already"})
        return (self.copy / "Maccy.xcodeproj/project.pbxproj").read_text()

    def test_added_to_the_debug_configuration_only(self):
        out = self.run_on(PBX.replace("@@ID@@", "org.p0deje.Maccy"))
        debug = out[out.index("AAAAAAAAAAAAAAAAAAAAAAA3 /* Debug */ = {"):out.index("AAAAAAAAAAAAAAAAAAAAAAA4 /* Release */ = {")]
        self.assertIn('OTHER_LDFLAGS = (\n\t\t\t\t\t"$(inherited)",\n\t\t\t\t\t"-Xlinker",\n\t\t\t\t\t"-interposable",', debug)
        self.assertEqual(out.count("-interposable"), 1)

    def test_an_existing_single_value_becomes_a_list(self):
        pbx = PBX.replace("@@ID@@", "org.p0deje.Maccy").replace(
            "PRODUCT_BUNDLE_IDENTIFIER = org.p0deje.Maccy;", "OTHER_LDFLAGS = \"-ObjC\";\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = org.p0deje.Maccy;")
        out = self.run_on(pbx)
        self.assertIn('OTHER_LDFLAGS = (\n\t\t\t\t\t"-ObjC",\n\t\t\t\t\t"-Xlinker",\n\t\t\t\t\t"-interposable",\n\t\t\t\t);', out)


class ContainerCopy(unittest.TestCase):
    def test_the_engine_copies_from_the_container_path_in_a_scratch_home(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "home"
            paths = Paths(home=home, plugin_data=Path(d) / "pdata")
            data = DataSection(none=False, folder="Maccy", file="Storage.sqlite", base="container", bundle_id="org.p0deje.Maccy")
            real = data.real_folder(home)
            real.mkdir(parents=True)
            con = sqlite3.connect(real / "Storage.sqlite")
            con.execute("create table t(x)")
            con.execute("insert into t values (1)")
            con.commit()
            con.close()
            plan = datamode.ensure_copy(paths, data, "Maccy", "Maccy")
            self.assertEqual(plan["mode"], "copy")
            self.assertEqual(plan["base"], "container")
            self.assertTrue((Path(plan["folder"]) / "Storage.sqlite").is_file())
            self.assertFalse((home / "Library/Application Support/Maccy").exists())


class ContainerCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.exe = build_stand_in(cls.base)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_check(self, which: str):
        home = self.base / f"home-{which}"
        data = DataSection(none=False, folder="Maccy", file="Storage.sqlite", base="container", bundle_id="org.p0deje.Maccy")
        container, plain = data.real_base(home), data.plain_base(home)
        for b in (container, plain):
            (b / "Maccy").mkdir(parents=True)
        private = self.base / f"private-{which}"
        private.mkdir()
        target = (container if which == "container" else plain) / "Maccy" / "Storage.sqlite"
        log = self.base / f"out-{which}.txt"
        p = subprocess.Popen([str(self.exe)], env={"STANDIN_OPEN": str(target), "STANDIN_DELAY": "0.6"},
                             stdout=open(log, "w"), stderr=subprocess.STDOUT)
        killed = []
        datacheck.watch(p.pid, home=home, folder_name="Maccy", private_folder=private, data_file="Storage.sqlite",
                        log=self.base / f"lsof-{which}.jsonl", app_name="Maccy", real_base=container, also_bases=(plain,),
                        on_kill=killed.append)
        p.wait(timeout=15)
        if p.returncode == -9:  # the watcher reports just after the kill
            wait_for(lambda: killed)
        return p.returncode, killed

    def test_a_file_open_in_the_container_is_killed(self):
        rc, killed = self.run_check("container")
        self.assertEqual(rc, -9)
        self.assertEqual(killed[0].id, "real-file-open")

    def test_a_file_open_in_the_plain_application_support_folder_is_killed(self):
        rc, killed = self.run_check("plain")
        self.assertEqual(rc, -9)
        self.assertEqual(killed[0].id, "real-file-open")


if __name__ == "__main__":
    unittest.main()


class RealDataRefusedOnContainerTests(unittest.TestCase):
    """Plan 5 step 9 (H2, T12): real data is not offered on a `container` app; the copy line names the default settings."""

    class Watch:
        confirmed_at = 1.0
        started = 0.0

    def plan(self, base):
        return {"mode": "copy", "base": base, "dataCode": ["Maccy/Storage.swift"], "copy": {"madeAt": 0}}

    def test_no_real_data_button_and_the_reason_on_a_container_app(self):
        line = datamode.data_line(self.plan("container"), self.Watch(), "Maccy")
        self.assertEqual([b["label"] for b in line["buttons"]], ["Refresh copy"])
        self.assertEqual(line["realNote"], "Real data isn't offered for Maccy: it keeps its settings in its container, and "
                                           "the copy can't read them, so it could change your data with default settings.")
        self.assertTrue(line["text"].endswith(" Runs with Maccy's default settings."))

    def test_with_no_data_file_the_line_still_names_the_default_settings(self):
        line = datamode.data_line({"mode": "no-file", "base": "container", "missing": "/x/Storage.sqlite"}, None, "Maccy")
        self.assertTrue(line["text"].endswith(" Runs with Maccy's default settings."))
        self.assertNotIn("buttons", line)

    def test_an_application_support_app_keeps_its_button(self):
        line = datamode.data_line(self.plan("applicationSupport"), self.Watch(), "Tidepool")
        self.assertEqual([b["label"] for b in line["buttons"]], ["Refresh copy", "Use real data…"])
        self.assertNotIn("realNote", line)

    def test_the_gate_refuses_a_container_app(self):
        class H:
            worktree = Path("/tmp")
            app_rec = {"data": {"mode": "copy", "base": "container", "dataCode": ["x"]}}
        rd = datamode.RealData.__new__(datamode.RealData)
        rd.h = H()
        rd._ctx = lambda: NS(facts=NS(app_module="Maccy", app_name="Maccy"))
        refused = rd._gate()
        self.assertEqual(refused["id"], "real-data-container")
        H.app_rec = {"data": {"mode": "copy", "dataCode": ["x"]}}  # a plan read back after a restart, with no base
        rd._ctx = lambda: NS(facts=NS(app_module="Maccy", app_name="Maccy"), config=NS(data=NS(base="container")))
        self.assertEqual(rd._gate()["id"], "real-data-container")
