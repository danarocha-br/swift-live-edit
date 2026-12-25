"""Slice 10 step 7a: iCloud detection catches SwiftData, CloudKit, iCloud Drive and the iCloud entitlement (spec 3b.2).

Scratch folders only. Each form is one Swift line in an app folder, or one entitlements file the project names.
"""
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from tests.helper import support  # noqa: F401
from helper import datamode

# Each must hold the start: the store's name says where it was found.
SYNCS = {
    "swiftdata automatic": "let c = ModelConfiguration(schema: schema, cloudKitDatabase: .automatic)",
    "swiftdata private": 'let c = ModelConfiguration(cloudKitDatabase: .private("iCloud.dev.example"))',
    "swiftdata long form": "let c = ModelConfiguration(cloudKitDatabase: ModelConfiguration.CloudKitDatabase.automatic)",
    "swiftdata no space": "ModelConfiguration(cloudKitDatabase:.automatic)",
    "swiftdata next line": "ModelConfiguration(\n    cloudKitDatabase:\n        .private(\"iCloud.x\"))",
    "swiftdata a comment saying none": "ModelConfiguration(cloudKitDatabase: /* .none */ .automatic)",
    "swiftdata a line comment saying none": "ModelConfiguration(cloudKitDatabase: // .none for now\n    .automatic)",
    "ckcontainer default": "let db = CKContainer.default().privateCloudDatabase",
    "ckcontainer named": 'let c = CKContainer(identifier: "iCloud.dev.example")',
    "ubiquity url": "let url = FileManager.default.url(forUbiquityContainerIdentifier: nil)",
    # Kept from before: the old pattern's forms still count.
    "import cloudkit": "import CloudKit",
    "key value store": "NSUbiquitousKeyValueStore.default.synchronize()",
    "core data cloudkit": 'let c = NSPersistentCloudKitContainer(name: "Model")',
    "dot cloudkitdatabase": "if config.cloudKitDatabase == .none { }",
}

# Each must not: SwiftData told not to sync, or a name that only looks like one.
QUIET = {
    "swiftdata none": "let c = ModelConfiguration(schema: schema, cloudKitDatabase: .none)",
    "swiftdata none long": "let c = ModelConfiguration(cloudKitDatabase: ModelConfiguration.CloudKitDatabase.none)",
    "swiftdata none spaced": "ModelConfiguration(cloudKitDatabase :  . none)",
    # Comments before `.none`, and the module-qualified spelling.
    "swiftdata none after a comment": "ModelConfiguration(cloudKitDatabase: /* local only */ .none)",
    "swiftdata none after a line comment": "ModelConfiguration(cloudKitDatabase: // no sync yet\n    .none)",
    "swiftdata none qualified": "ModelConfiguration(cloudKitDatabase: SwiftData.ModelConfiguration.CloudKitDatabase.none)",
    "swiftdata none qualified, comments": "ModelConfiguration(cloudKitDatabase: /* a */ SwiftData . /* b */ ModelConfiguration"
                                          ".CloudKitDatabase // c\n .none)",
    "a longer name": "let useCloudKitDatabase: Bool = false",
    "a prefixed name": "let mycloudKitDatabase: Int = 0",
    "ckcontainer in a name": "struct FakeCKContainerBox {}",
    "ckcontainer suffix": "let CKContainerish = 1",
    "plain swiftdata": "let c = ModelConfiguration(schema: schema, isStoredInMemoryOnly: false)",
    "import a lookalike": "import CloudKitty",
}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "clone"
        (self.root / "App").mkdir(parents=True)
        (self.root / "App.xcodeproj").mkdir()
        (self.root / "App" / "App.swift").write_text("import SwiftUI\n@main struct A: App { var body: some Scene { "
                                                     "WindowGroup { Text(\"x\") } } }\n")

    def tearDown(self):
        self.tmp.cleanup()

    def ctx(self, entitlements=None, none=False, cloud=()):
        data = NS(none=none, cloud=list(cloud))
        facts = NS(project="App.xcodeproj", entitlements=entitlements, app_folders=["App"], packages=[], linked_globs=None,
                   app_name="App")
        return NS(config=NS(root=self.root, data=data), facts=facts)

    def write_entitlements(self, values, name="App/App.entitlements"):
        (self.root / name).parent.mkdir(parents=True, exist_ok=True)
        (self.root / name).write_bytes(plistlib.dumps(values))
        return name


class CodeTests(Base):
    def test_each_form_holds_the_start(self):
        for label, line in SYNCS.items():
            with self.subTest(label):
                (self.root / "App" / "Store.swift").write_text(f"import SwiftData\n\n{line}\n")
                self.assertEqual(datamode.cloud_stores(self.ctx()), ["icloud (App/Store.swift)"], line)

    def test_near_misses_do_not(self):
        for label, line in QUIET.items():
            with self.subTest(label):
                (self.root / "App" / "Store.swift").write_text(f"import SwiftData\n\n{line}\n")
                self.assertEqual(datamode.cloud_stores(self.ctx()), [], line)

    def test_none_and_a_sync_in_one_file_still_holds(self):
        (self.root / "App" / "Store.swift").write_text("let a = ModelConfiguration(cloudKitDatabase: .none)\n"
                                                       "let b = ModelConfiguration(cloudKitDatabase: .automatic)\n")
        self.assertEqual(datamode.cloud_stores(self.ctx()), ["icloud (App/Store.swift)"])

    def test_data_none_is_still_detected(self):
        # Q15: `"none"` with iCloud keeps the hold.
        (self.root / "App" / "Store.swift").write_text("let c = ModelConfiguration(cloudKitDatabase: .automatic)\n")
        self.assertEqual(datamode.cloud_stores(self.ctx(none=True)), ["icloud (App/Store.swift)"])

    def test_the_sample_app_does_not_sync(self):
        from tests.helper import sample_app
        import re
        for swift in [*(sample_app.SOURCE / "Ordinary").glob("*.swift"),
                      *(sample_app.SOURCE / "Packages").glob("*/Sources/**/*.swift")]:
            self.assertIsNone(re.search(datamode.CLOUD_PATTERN, swift.read_text(), re.M), swift.name)


class EntitlementTests(Base):
    def test_each_icloud_key_holds_the_start(self):
        for key, value in [("com.apple.developer.icloud-services", ["CloudKit"]),
                           ("com.apple.developer.icloud-services", ["CloudDocuments"]),
                           ("com.apple.developer.icloud-container-identifiers", ["iCloud.dev.example"]),
                           ("com.apple.developer.ubiquity-container-identifiers", ["iCloud.dev.example"]),
                           ("com.apple.developer.ubiquity-kvstore-identifier", "$(TeamIdentifierPrefix)dev.example")]:
            with self.subTest(key):
                name = self.write_entitlements({"com.apple.security.app-sandbox": True, key: value})
                self.assertEqual(datamode.cloud_stores(self.ctx(entitlements=name)),
                                 ["icloud (App/App.entitlements)"])

    def test_entitlements_without_icloud_do_not(self):
        cases = {
            "sandbox only": {"com.apple.security.app-sandbox": True},
            "empty services": {"com.apple.developer.icloud-services": [],
                               "com.apple.developer.icloud-container-identifiers": []},
            "app group": {"com.apple.security.application-groups": ["group.dev.example"]},
            "push only": {"aps-environment": "development"},
            "empty kv store": {"com.apple.developer.ubiquity-kvstore-identifier": ""},
        }
        for label, values in cases.items():
            with self.subTest(label):
                name = self.write_entitlements(values)
                self.assertEqual(datamode.cloud_stores(self.ctx(entitlements=name)), [])

    def test_no_entitlements_file_named(self):
        self.assertEqual(datamode.cloud_stores(self.ctx(entitlements=None)), [])

    def test_a_named_file_that_is_missing_says_nothing(self):
        self.assertEqual(datamode.cloud_stores(self.ctx(entitlements="App/Gone.entitlements")), [])

    def test_a_damaged_file_says_nothing(self):
        (self.root / "App" / "App.entitlements").write_text("<plist><dict><key>broken")
        self.assertEqual(datamode.cloud_stores(self.ctx(entitlements="App/App.entitlements")), [])

    def test_a_file_outside_the_clone_is_not_read(self):
        outside = Path(self.tmp.name) / "Outside.entitlements"
        outside.write_bytes(plistlib.dumps({"com.apple.developer.icloud-services": ["CloudKit"]}))
        self.assertEqual(datamode.cloud_stores(self.ctx(entitlements="../Outside.entitlements")), [])

    def test_the_path_is_relative_to_the_project_folder(self):
        # The project in a subfolder: CODE_SIGN_ENTITLEMENTS is relative to it, the store names the in-clone path.
        (self.root / "App.xcodeproj").rmdir()
        (self.root / "mac" / "App.xcodeproj").mkdir(parents=True)
        self.write_entitlements({"com.apple.developer.icloud-services": ["CloudKit"]}, "mac/App/App.entitlements")
        ctx = self.ctx(entitlements="App/App.entitlements")
        ctx.facts.project = "mac/App.xcodeproj"
        self.assertEqual(datamode.cloud_stores(ctx), ["icloud (mac/App/App.entitlements)"])

    def test_code_and_entitlement_both_named_with_the_declared_store(self):
        (self.root / "App" / "Store.swift").write_text("let c = CKContainer.default()\n")
        name = self.write_entitlements({"com.apple.developer.icloud-services": ["CloudKit"]})
        self.assertEqual(datamode.cloud_stores(self.ctx(entitlements=name, cloud=["icloud"])),
                         ["icloud", "icloud (App/App.entitlements)", "icloud (App/Store.swift)"])


if __name__ == "__main__":
    unittest.main()
