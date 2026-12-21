"""The kept compile commands (build.Commands): an older batch line gets its module's current file list (step 16)."""
import gzip
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper.build import Commands


def line(module: str, primaries: list[str], inputs: list[str]) -> str:
    parts = ["/usr/bin/swift-frontend", "-frontend", "-c"]
    for f in inputs:
        parts += ["-primary-file", f] if f in primaries else [f]
    return " ".join(parts + ["-module-name", module, "-o", "/tmp/out.o"])


class CommandsTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.src = self.dir / "copy"
        self.src.mkdir()
        self.a, self.b, self.c, self.new = (str(self.src / n) for n in ("A.swift", "B.swift", "C.swift", "New.swift"))
        for f in (self.a, self.b, self.c, self.new):
            Path(f).write_text("")
        self.cmds = Commands(self.dir / "store.json", self.dir / "logs", self.src)

    def test_an_older_line_gains_the_module_s_new_file(self):
        old = line("Kit", [self.a, self.b], [self.a, self.b, self.c])
        new = line("Kit", [self.a], [self.a, self.b, self.c, self.new])
        self.cmds.save({self.a: {"line": new, "build": "2", "t": 2}, self.b: {"line": old, "build": "1", "t": 1},
                        self.c: {"line": line("Kit", [self.c], [self.a, self.b, self.c]), "build": "1", "t": 1}})
        out = self.cmds.write()
        self.assertEqual(out["patched"], 2)
        text = gzip.open(self.cmds.log_file).read().decode()
        for l in text.split("\r"):
            if l:
                self.assertIn(self.new, l)

    def test_a_deleted_file_leaves_the_older_line(self):
        gone = str(self.src / "Gone.swift")
        old = line("Kit", [self.b], [self.a, self.b, gone])
        new = line("Kit", [self.a], [self.a, self.b])
        self.cmds.save({self.a: {"line": new, "build": "2", "t": 2}, self.b: {"line": old, "build": "1", "t": 1}})
        self.cmds.write()
        text = gzip.open(self.cmds.log_file).read().decode()
        self.assertNotIn(gone, text)

    def test_file_list_lines_are_never_given_plain_inputs(self):
        # Xcode 27: the module's files are in a -filelist; each batch line names only its own primaries.
        def fl(primaries):
            return " ".join(["/usr/bin/swift-frontend", "-frontend", "-c", "-filelist", "/tmp/sources-1"]
                            + [p for f in primaries for p in ("-primary-file", f)] + ["-module-name", "Kit", "-o", "/tmp/o"])
        old, new = fl([self.a, self.b]), fl([self.c, self.new])
        self.cmds.save({self.a: {"line": old, "build": "1", "t": 1}, self.c: {"line": new, "build": "2", "t": 2}})
        out = self.cmds.write()
        self.assertEqual(out["patched"], 0)
        self.assertEqual(gzip.open(self.cmds.log_file).read().decode(), old + "\r" + new + "\r")

    def fl(self, primaries, path="/tmp/sources-1"):
        return " ".join(["/usr/bin/swift-frontend", "-frontend", "-c", "-filelist", path]
                        + [p for f in primaries for p in ("-primary-file", f)] + ["-module-name", "Kit", "-o", "/tmp/o"])

    def written(self) -> list[list[str]]:
        import shlex
        return [shlex.split(l) for l in gzip.open(self.cmds.log_file).read().decode().split("\r") if l]

    @staticmethod
    def primaries(argv: list[str]) -> list[str]:
        return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "-primary-file"]

    def test_an_explicit_line_takes_the_newest_file_list(self):
        # Slice 9 step 12 (9a finding 5), as on Maccy: a batch line of 24 Nov names its files one by one and predates the
        # tagging runtime file (here New.swift); the module's newest line has Xcode 27's -filelist. InjectionNext compiled
        # HeaderView.swift (here B) from the old line, without the runtime file, so the reloaded views carried no tags.
        old = line("Kit", [self.a, self.b], [self.a, self.b, self.c])
        newest = self.fl([self.b])
        self.cmds.save({self.a: {"line": old, "build": "nov", "t": 1}, self.b: {"line": newest, "build": "dec", "t": 2},
                        self.c: {"line": self.fl([self.c], "/tmp/sources-1"), "build": "dec", "t": 2}})
        self.cmds.write()
        rewritten = next(a for a in self.written() if self.a in self.primaries(a))
        self.assertIn("-filelist", rewritten)
        self.assertEqual(rewritten[rewritten.index("-filelist") + 1], "/tmp/sources-1")
        self.assertEqual(self.primaries(rewritten), [self.a])  # B's own line is the newest one: it isn't a primary here
        self.assertEqual([t for t in rewritten if t.endswith(".swift") and t != self.a], [])  # no plain inputs by a list
        self.assertEqual([self.primaries(a) for a in self.written()].count([self.b]), 1)

    def test_the_input_right_after_c_goes_too(self):
        # Code review of 9b: in Xcode's lines the first plain input comes right after `-c` (159 of 159 lines on the trial
        # and Maccy). It was taken for `-c`'s value and kept beside the file list, which the compiler refuses.
        old = line("Kit", [self.b], [self.a, self.b, self.c])
        self.assertEqual(Commands._module_files(old.split())[1], [self.a, self.b, self.c])
        self.cmds.save({self.b: {"line": old, "build": "nov", "t": 1},
                        self.c: {"line": self.fl([self.c], "/tmp/sources-1"), "build": "dec", "t": 2}})
        self.cmds.write()
        rewritten = next(a for a in self.written() if self.b in self.primaries(a))
        self.assertIn("-filelist", rewritten)
        self.assertEqual([t for t in rewritten if t.endswith(".swift") and t != self.b], [])

    def test_a_file_is_a_primary_only_in_its_own_line(self):
        old = line("Kit", [self.a, self.b], [self.a, self.b, self.c])
        new = line("Kit", [self.b], [self.a, self.b, self.c])
        self.cmds.save({self.a: {"line": old, "build": "1", "t": 1}, self.b: {"line": new, "build": "2", "t": 2}})
        out = self.cmds.write()
        self.assertEqual(out["patched"], 1)
        lines = self.written()
        self.assertEqual(sorted(p for a in lines for p in self.primaries(a)), sorted([self.a, self.b]))
        older = next(a for a in lines if self.a in self.primaries(a))
        self.assertIn(self.b, older)  # still compiled with it, as a plain input

    def test_file_list_lines_drop_another_line_s_primary(self):
        old, new = self.fl([self.a, self.b]), self.fl([self.b, self.c])
        self.cmds.save({self.a: {"line": old, "build": "1", "t": 1}, self.b: {"line": new, "build": "2", "t": 2},
                        self.c: {"line": new, "build": "2", "t": 2}})
        self.cmds.write()
        older = next(a for a in self.written() if self.a in self.primaries(a))
        self.assertEqual(self.primaries(older), [self.a])
        self.assertNotIn(self.b, older)  # it's in the file list; a plain input next to a list is refused

    def test_current_lines_are_written_unchanged(self):
        only = line("Kit", [self.a], [self.a, self.b])
        self.cmds.save({self.a: {"line": only, "build": "1", "t": 1}})
        out = self.cmds.write()
        self.assertEqual(out["patched"], 0)
        self.assertEqual(gzip.open(self.cmds.log_file).read().decode(), only + "\r")


if __name__ == "__main__":
    unittest.main()
