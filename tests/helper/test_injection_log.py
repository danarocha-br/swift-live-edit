"""A file saved outside the tagged copy is not this copy's failure (seen at slice 11's gate, 22 Dec 2026).

InjectionNext watches all of `~/Library/Developer`, so it also tries Swift files other programs save there, and tells the
app about each: "Could not locate command for <path>", then "Injection failed", which names no file. The lines here are the
ones its 2.0.2RC6 wrote at the gate, with the paths swapped. The compiles run one at a time, so an attempt's lines come
together and "Injection failed" ends the attempt before it.
"""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import injection

SCAN = ("🔥 Log scanning failed: cd \"{logs}\" && for log in `/bin/ls -t *.xcactivitylog`; do     if /usr/bin/gunzip <$log | "
        "/usr/bin/tr '\\r' '\\n' |         /usr/bin/grep -v builtin-ScanDependencies | /usr/bin/grep -v llvmcas:// |         "
        "/usr/bin/grep \" -primary-file {escaped} \" | /usr/bin/grep SDKs/MacOSX;     then echo $log && exit; fi; done\n")
HINTS = ("🔥 ⚠️ logsDir seems to be incorrect. Modify a file and rebuild.\n"
         "🔥 ℹ️ With Xcode 16.3+, have you tried adding build setting EMIT_FRONTEND_COMMAND_LINES?\n")
LOCATE = ("🔥 ⚠️ Could not locate command for {path}. Try editing a file and rebuilding/reopening your project. InjectionNext "
          "is not compatible with \"Whole Module\" Compilation Mode.\n")
FAILED = "🔥 ⚠️ Injection failed. Was your app connected?\n"
DLOPEN_LINE = "🔥 ⚠️ dlopen failed dlopen(/tmp/eval_V_12.dylib, 0x0002): symbol not found in flat namespace '_$s1M3gapvau'\n"
OUTSIDE = "/Users/someone/Library/Developer/le-outline/src/rtlog/LiveEditLive.swift"


def no_command(path, logs="/Users/someone/Library/Developer/swift-live-edit/54354618695e/Commands/Logs/Build") -> str:
    """What the app's log gets when InjectionNext has no compile command for `path`."""
    escaped = str(path).replace(" ", "\\\\\\ ")  # LogParser escapes a space for the shell with three backslashes
    return SCAN.format(logs=logs, escaped=escaped) + HINTS + LOCATE.format(path=path) + FAILED


def recompiling(name: str) -> str:
    return f"🔥 🔄 [{name}] Recompiling (SDKs/MacOSX)\n"


def reloaded(name: str, n: int) -> str:
    return (recompiling(name) + "🔥 ⚡ Compiled in 684ms\n🔥 ✅ Hot reload complete - Rebound 2 symbols, classes []\n"
            f"[live-edit] injected generation {n}\n")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)  # under /var, a symlink to /private/var: the copy's path and its real path differ
        self.copy = self.root / "copy"
        (self.copy / "Sources").mkdir(parents=True)
        self.file = self.copy / "Sources/V.swift"
        self.file.write_text("// v\n")
        self.log = self.root / "app.log"

    def read(self, text: str, before: str = "") -> str:
        self.log.write_text(before + text)
        return injection.own_log(self.log, len(before.encode()), self.copy)


class OwnLog(Base):
    def test_a_file_outside_the_copy_leaves_no_failure(self):
        left = self.read(no_command(OUTSIDE))
        self.assertEqual(left, HINTS)

    def test_several_outside_files_in_a_row(self):
        self.assertEqual(self.read(no_command(OUTSIDE) + no_command("/elsewhere/B.swift")), HINTS * 2)

    def test_a_file_of_the_copy_counts(self):
        text = no_command(self.file)
        self.assertEqual(self.read(text), text)

    def test_the_copy_s_real_path_counts(self):
        """InjectionNext reads real paths from the file system's events; the helper's copy path may go through a symlink."""
        real = Path(os.path.realpath(self.file))
        text = no_command(real)
        self.assertEqual(self.read(text), text)
        link = self.root / "link"
        link.symlink_to(self.copy, target_is_directory=True)
        self.log.write_text(text)
        self.assertEqual(injection.own_log(self.log, 0, link), text)

    def test_a_folder_the_copy_links_to_counts(self):
        """Reached through the copy, though its real place is outside."""
        (self.root / "Shared").mkdir()
        (self.copy / "Shared").symlink_to(self.root / "Shared", target_is_directory=True)
        text = no_command(self.copy / "Shared/S.swift")
        self.assertEqual(self.read(text), text)

    def test_a_link_that_leads_into_the_copy_counts(self):
        (self.root / "way-in").symlink_to(self.copy / "Sources", target_is_directory=True)
        text = no_command(self.root / "way-in/V.swift")
        self.assertEqual(self.read(text), text)

    def test_a_file_of_the_copy_that_is_gone_counts(self):
        text = no_command(self.copy / "Gone/Away.swift")
        self.assertEqual(self.read(text), text)

    def test_a_folder_whose_name_starts_like_the_copy_s_is_outside(self):
        self.assertEqual(self.read(no_command(self.root / "copy-2/Sources/V.swift")), HINTS)

    def test_a_path_with_a_space_is_read_whole(self):
        self.assertEqual(self.read(no_command("/Users/someone/Library/Developer/my tests/A.swift")), HINTS)

    def test_no_copy_on_disk_ignores_nothing(self):
        self.log.write_text(no_command(OUTSIDE))
        self.assertEqual(injection.own_log(self.log, 0, self.root / "no-copy"), no_command(OUTSIDE))

    def test_lines_that_name_no_file_count(self):
        for line in (FAILED, DLOPEN_LINE, "🔥 Injection could not load. If this was due to a default argument. Select the app's menu "
                     "item \"Unhide Symbols\".\n", "🔥 ⚠️ Could not locate command for \n",
                     "🔥 ⚠️ Logs dir not initialised. Edit a file and build your project.\n"):
            with self.subTest(line=line):
                self.assertEqual(self.read(line), line)

    def test_the_failure_after_an_outside_one_counts(self):
        """Only the first "Injection failed" is the outside file's: a reload that starts after it has its own."""
        own = recompiling("V.swift") + f"🔥 ❌ Compilation failed:\n{self.file}:1:1: error: cannot find 'x' in scope\n" + FAILED
        self.assertEqual(self.read(no_command(OUTSIDE) + own), HINTS + own)
        self.assertEqual(self.read(no_command(OUTSIDE) + FAILED), HINTS + FAILED)

    def test_a_reload_started_before_an_outside_answer_ended_keeps_its_failure(self):
        """The outside file's "Injection failed" never came: the next one belongs to the file being recompiled."""
        own = recompiling("V.swift") + FAILED
        self.assertEqual(self.read(LOCATE.format(path=OUTSIDE) + own), own)

    def test_the_copy_s_file_after_an_outside_one_counts(self):
        own = no_command(self.file)
        self.assertEqual(self.read(no_command(OUTSIDE) + own), HINTS + own)
        self.assertEqual(self.read(LOCATE.format(path=OUTSIDE) + LOCATE.format(path=self.file) + FAILED),
                         LOCATE.format(path=self.file) + FAILED)

    def test_a_stale_module_among_outside_lines_counts(self):
        """The app prints `dlopen failed` itself, so it can fall between InjectionNext's two lines."""
        self.assertEqual(self.read(LOCATE.format(path=OUTSIDE) + DLOPEN_LINE + FAILED), DLOPEN_LINE)

    def test_a_reload_that_begins_between_an_outside_file_s_two_lines(self):
        """The reload's offset fell after "Could not locate" and before its "Injection failed"."""
        self.assertEqual(self.read(FAILED, before=reloaded("U.swift", 1) + LOCATE.format(path=OUTSIDE)), "")

    def test_a_reload_that_begins_inside_an_outside_file_s_line(self):
        line = LOCATE.format(path=OUTSIDE)
        self.assertNotIn("Injection failed", self.read(line[60:] + FAILED, before=line[:60]))

    def test_what_came_before_the_offset_is_not_read_again(self):
        self.assertEqual(self.read(reloaded("V.swift", 2), before=no_command(self.file)), reloaded("V.swift", 2))

    def test_a_line_still_being_written_is_read_whole(self):
        line = LOCATE.format(path=OUTSIDE)
        self.log.write_text(line[:50])

        def rest():
            time.sleep(0.03)
            with open(self.log, "a") as f:
                f.write(line[50:] + FAILED)
        t = threading.Thread(target=rest)
        t.start()
        self.addCleanup(t.join)
        self.assertEqual(injection.own_log(self.log, 0, self.copy), "")

    def test_no_log_yet(self):
        self.assertEqual(injection.own_log(self.root / "none.log", 0, self.copy), "")


class Outcome(Base):
    def test_an_outside_file_is_no_error_of_the_reload(self):
        self.log.write_text(no_command(OUTSIDE) + reloaded("V.swift", 1))
        self.assertEqual(injection.outcome(self.log, 0, self.copy), {"rebound": 2, "errors": []})

    def test_the_copy_s_own_failure_is_one(self):
        self.log.write_text(no_command(self.file))
        self.assertEqual(len(injection.outcome(self.log, 0, self.copy)["errors"]), 3)


class Proof(Base):
    """Setup's proof, with a stand-in InjectionNext that answers each save of the copy."""

    def answer(self, outside: str) -> None:
        """Each changed file reloads; before a component's reload, the log gets `outside`, then a moment passes."""
        probe_src, seen, n = self.copy / "LiveEditRuntime/LiveEditProbe.swift", {}, 0
        for p in (probe_src, self.file):
            seen[p] = p.read_text()
        while not self.done.wait(0.01):
            for p in seen:
                body = p.read_text()
                if body == seen[p] or not body:
                    continue
                seen[p] = body
                n += 1
                if p == self.file:
                    self.append(outside)
                    time.sleep(0.2)
                self.append(reloaded(p.name, n))
                if p == probe_src:
                    self.probe.write_text(body)

    def append(self, text: str) -> None:
        with open(self.log, "a") as f:
            f.write(text)

    def prove(self, outside: str) -> dict:
        (self.copy / "LiveEditRuntime").mkdir()
        (self.copy / "LiveEditRuntime/LiveEditProbe.swift").write_text("marker=base\n")
        self.probe = self.root / "probe.txt"
        self.log.write_text("")
        self.done = threading.Event()
        t = threading.Thread(target=self.answer, args=(outside,), daemon=True)
        t.start()
        self.addCleanup(t.join, 2)
        self.addCleanup(self.done.set)
        time.sleep(0.05)
        return injection.proof(self.copy, "LiveEditRuntime", "Sources/V.swift", self.log, self.probe)

    def test_a_save_outside_the_copy_does_not_fail_the_setup(self):
        out = self.prove(no_command(OUTSIDE))
        self.assertEqual([c["errors"] for c in out["componentReloads"].values()], [[], []])

    def test_a_failure_of_the_copy_s_file_does(self):
        with self.assertRaisesRegex(RuntimeError, "didn't reload cleanly"):
            self.prove(no_command(self.file))


if __name__ == "__main__":
    unittest.main()
