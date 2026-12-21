"""Plan 5 step 8 (T10, T11): spec 9.10's component rule, first rule that applies, on fixtures shaped like Tidepool and Maccy."""
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import components as K

ROW = "struct HistoryItemView: View {\n  var body: some View { Text(\"x\") }\n}\n"
USE = "struct ListView: View {\n  var body: some View { HistoryItemView() }\n}\n"


class ComponentRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def files(self, d: dict[str, str]) -> list[str]:
        for rel, text in d.items():
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return sorted(d)

    def test_rule_1_the_config_list_alone_decides(self):
        """Tidepool (H3): `components: ["DesignSystem"]` keeps its feature modules screens."""
        rels = self.files({"packages/ds/Sources/DesignSystem/IconTile.swift": ROW,
                           "packages/kit/Sources/FeatureInbox/InboxView.swift": USE,
                           "app/tidepool/PanelFrame.swift": USE})
        d = K.decide(self.root, rels, "Tidepool", ["DesignSystem"])
        self.assertEqual(d["files"], {"DesignSystem/IconTile.swift": "Component: config `DesignSystem`"})
        self.assertEqual(d["rule"], 1)

    def test_rule_1_takes_folders_too(self):
        rels = self.files({"App/UI/IceUI/Row.swift": ROW, "App/Screens/List.swift": USE})
        d = K.decide(self.root, rels, "App", ["App/UI/IceUI"])
        self.assertEqual(d["files"], {"App/Row.swift": "Component: config `App/UI/IceUI`"})

    def test_rule_2_another_module_without_a_config_list(self):
        """Spec issue (plan §9 item 1): Tidepool without the list would make FeatureInbox a component."""
        rels = self.files({"packages/kit/Sources/FeatureInbox/InboxView.swift": USE, "app/tidepool/PanelFrame.swift": USE})
        d = K.decide(self.root, rels, "Tidepool", None)
        self.assertEqual(d["files"], {"FeatureInbox/InboxView.swift": "Component: package `FeatureInbox`"})

    def test_rule_3_folder_names(self):
        rels = self.files({"Maccy/Views/Components/Pill.swift": ROW, "Maccy/IceUI/Bar.swift": ROW,
                           "Maccy/Views/ListView.swift": USE})
        d = K.decide(self.root, rels, "Maccy", None)
        self.assertEqual(d["files"]["Maccy/Pill.swift"], "Component: folder `Components`")
        self.assertEqual(d["files"]["Maccy/Bar.swift"], "Component: folder `IceUI`")
        self.assertNotIn("Maccy/ListView.swift", d["files"])

    def test_rule_4_a_view_used_from_three_other_files(self):
        uses = {f"Maccy/Views/V{i}.swift": USE.replace("ListView", f"V{i}") for i in range(3)}
        rels = self.files({"Maccy/Views/HistoryItemView.swift": ROW, **uses})
        d = K.decide(self.root, rels, "Maccy", None)
        self.assertEqual(d["files"]["Maccy/HistoryItemView.swift"], "Component: used from 3 files")
        self.assertEqual(d["rule4"], [{"type": "HistoryItemView", "file": "Maccy/Views/HistoryItemView.swift", "files": 3}])
        rels = self.files({"Maccy/Views/V2.swift": "struct V2: View { var body: some View { Text(\"no use\") } }\n"})
        d = K.decide(self.root, sorted(set(rels) | set(uses) | {"Maccy/Views/HistoryItemView.swift"}), "Maccy", None)
        self.assertNotIn("Maccy/HistoryItemView.swift", d["files"])  # 2 files: not a component

    def test_same_name_types_are_noted(self):
        rels = self.files({"A/Row.swift": ROW, "B/Row.swift": ROW})
        self.assertEqual(K.decide(self.root, rels, "App", None)["sameName"], ["HistoryItemView"])


if __name__ == "__main__":
    unittest.main()
