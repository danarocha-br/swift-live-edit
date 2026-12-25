"""Plan 6 step 9: the approved English goes in by rounds; a file whose round is done holds no draft string any more (a `# draft`
or `// draft` mark, or a refusal raised with `draft=True`)."""
import re
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "live-edit"
DRAFT = re.compile(r"(#|//|<!--)\s*(\(?\w*\s*)?drafts?\b|draft=True")
DONE_ROUNDS = {  # round → the files its ids live in
    1: ["helper/done.py", "helper/images.py", "helper/review.py", "helper/undo.py"],
    2: ["helper/fields.py", "helper/names.py", "helper/asks.py", "helper/sessions.py", "helper/turns.py"],
    3: ["page/page.js", "helper/build.py", "helper/config.py", "helper/pins.py"],
    4: ["helper/reasons.py"],
    5: ["helper/origins.py", "helper/edits.py", "skills/inspector/SKILL.md"],  # slice 7
    6: ["helper/inserts.py", "helper/origin_edits.py", "helper/envkeys.py"],  # slice 7's 7b
    7: ["page/page.js", "helper/xcode.py"],  # slice 8's 8a
    8: ["page/page.js", "helper/config.py"],  # slice 8's 8b: the In the app tile and `pictures`
    10: ["page/page.js", "page/index.html"],  # slice 9's 9a: PR4b, PR4e, PR9b, PR14
    11: ["helper/daemon.py", "helper/review.py", "page/page.js"],  # slice 9's 9a: S9-1 to S9-3
    12: ["helper/onboard.py", "helper/buildsettings.py", "helper/setup.py", "helper/config.py", "helper/build.py",
         "skills/run/SKILL.md", "generator/Sources/LiveEditGenCore/AppShape.swift",
         "generator/Sources/LiveEditGenCore/Scan.swift",
         "generator/Sources/LiveEditGenCore/EntryPoints.swift"],  # slice 10's 10b
    13: ["helper/landing.py"],  # slice 11's step 8: S11-1 to S11-9
}


# Drafts that may stand in a finished round's file while their own round is open, as slice 9's did until round 11. Empty: a release never ships with it set.
OPEN_DRAFTS = ()


class StringRoundTests(unittest.TestCase):
    def test_no_draft_left_in_a_finished_round(self):
        for rnd, files in DONE_ROUNDS.items():
            for name in files:
                lines = [i + 1 for i, ln in enumerate((PLUGIN / name).read_text().splitlines())
                         if DRAFT.search(ln) and not any(o in ln for o in OPEN_DRAFTS)]
                self.assertEqual(lines, [], f"round {rnd}: {name} still has drafts at {lines}")


if __name__ == "__main__":
    unittest.main()
