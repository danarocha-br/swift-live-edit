"""Slice 9 step 12 (#35 Q2): the prime is read from InjectionNext's own log buffer as well as its log file.

The cause, found at 9a's gate and reproduced with InjectionNext RC6 alone: at its start, InjectionNext copies its stdout
into a pipe and passes it on to the file it was started with, through a duplicate of that file's descriptor. Sometimes that
duplicate is closed during its start, and its number taken by another socket (seen: the 8919 compatibility server). Its
`print` lines, "Setting derivedLog" among them, then never reach `injectionnext.log`, while its NSLog lines still do and
reloads still work. The same lines are still in its in-memory log, which its control socket serves (`get_logs`).
"""

import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import injection


class FakeControl:
    """InjectionNext's control socket: answers `get_logs` with the messages it holds, as its LogManager strips them."""

    def __init__(self, path: Path, messages: list[str] | None = None):
        self.path, self.messages, self.asked = path, messages or [], []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self.stop = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop:
            try:
                c, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            with c:
                req = json.loads(c.recv(65536).decode().strip() or "{}")
                self.asked.append(req)
                since = req.get("since", 0)
                logs = [{"timestamp": time.time(), "message": m, "level": "info"} for m in self.messages if since <= time.time()]
                c.sendall((json.dumps({"success": True, "data": {"logs": logs, "count": len(logs)}}) + "\n").encode())

    def close(self):
        self.stop = True
        self.thread.join(2)
        self.sock.close()


class Commands:
    def __init__(self, log_file: Path, on_write=None):
        self.log_file, self.writes, self.on_write = log_file, 0, on_write

    def write(self):
        self.writes += 1
        if self.on_write:
            self.on_write(self.writes)
        return {"commands": 3}


class Prime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a short path: AF_UNIX allows 104 bytes
        root = Path(self.tmp.name)
        self.sock = root / "c.sock"
        self.in_log = root / "injectionnext.log"
        self.in_log.write_text("2026-12-10 22:53:15.826 InjectionNext[1:2] 🔥 ControlServer: listening\n")
        self.target = root / "Commands" / "Logs" / "Build" / "all.xcactivitylog"
        self.orig = (injection.SOCK, injection.ROUND_S, injection.PRIME_ROUNDS, injection.saved_log_path,
                      injection.save_log_path)
        injection.SOCK, injection.ROUND_S = self.sock, 0.6
        self.saved_path = str(root / "Commands" / "Logs" / "Build" / "start.xcactivitylog")  # what clear_stale writes
        self.resets = []
        injection.saved_log_path = lambda: self.saved_path  # never the real InjectionNext domain

        def save(path):
            self.resets.append(path)
            self.saved_path = path
        injection.save_log_path = save
        self.control = None

    def tearDown(self):
        (injection.SOCK, injection.ROUND_S, injection.PRIME_ROUNDS, injection.saved_log_path,
         injection.save_log_path) = self.orig
        if self.control:
            self.control.close()
        self.tmp.cleanup()

    def test_the_line_only_in_its_memory_passes(self):
        # 9a's gate, 5 of 5: nothing printed reached the file, and the prime failed though reloads worked.
        self.control = FakeControl(self.sock, [f"Setting derivedLog: {self.target}"])
        out = injection.prime(Commands(self.target), self.in_log)
        self.assertEqual(out["seenIn"], "memory")
        self.assertEqual(out["rounds"], 1)
        self.assertTrue(self.control.asked and self.control.asked[0]["action"] == "get_logs")

    def test_the_line_in_the_file_passes_as_before(self):
        self.control = FakeControl(self.sock, [])

        def printed(_n):
            with open(self.in_log, "a") as f:
                f.write(f"🔥  Setting derivedLog: {self.target}\n")
        out = injection.prime(Commands(self.target, printed), self.in_log)
        self.assertEqual(out["seenIn"], "log")

    def test_the_saved_log_path_alone_passes(self):
        # Slice 9 step 16, the trial's start from the installed 0.13.0, and InjectionNext alone (3 of the 21 starts where its watch began): what it
        # prints sometimes reaches neither the file nor the memory. The same didSet that prints "Setting derivedLog"
        # writes the path to its defaults, which none of its descriptors carries.
        self.control = FakeControl(self.sock, ["Watching for source changes under /x"])

        def took(n):
            if n == 3:  # round 2: the watcher's replay arrives late
                self.saved_path = str(self.target)
        injection.PRIME_ROUNDS = 3
        out = injection.prime(Commands(self.target, took), self.in_log)
        self.assertEqual(out["seenIn"], "saved")
        self.assertEqual(out["rounds"], 2)

    def test_a_saved_path_left_by_the_last_prime_proves_nothing(self):
        # Code review of 0.13.1: a relaunch, or a setup that isn't stale, doesn't run clear_stale, so the key still names
        # the command log from the last prime. The prime puts back what clear_stale writes, and only a new event counts.
        self.saved_path = str(self.target)
        injection.PRIME_ROUNDS = 1
        self.control = FakeControl(self.sock, [])
        with self.assertRaises(RuntimeError):
            injection.prime(Commands(self.target), self.in_log)
        self.assertEqual(self.resets, [str(self.target.with_name("start.xcactivitylog"))])

    def test_after_the_reset_the_watcher_s_event_passes(self):
        self.saved_path = str(self.target)
        self.control = FakeControl(self.sock, [])

        def took(n):
            if n == 2:
                self.saved_path = str(self.target)
        out = injection.prime(Commands(self.target, took), self.in_log)
        self.assertEqual(out["seenIn"], "saved")
        self.assertTrue(out["savedReset"])

    def test_the_failure_keeps_0_13_0_s_words(self):
        # Rule 55: the reason reaches the page's Rebuild line, so its wording doesn't change without a strings round.
        injection.PRIME_ROUNDS = 1
        self.control = FakeControl(self.sock, [])
        with self.assertRaises(RuntimeError) as e:
            injection.prime(Commands(self.target), self.in_log)
        self.assertEqual(str(e.exception), "InjectionNext's log path isn't the command log after priming: None")

    def test_another_log_path_in_memory_is_not_a_pass(self):
        injection.PRIME_ROUNDS = 2
        self.control = FakeControl(self.sock, ["Setting derivedLog: /Users/x/Library/Developer/Xcode/DerivedData/a.xcactivitylog"])
        with self.assertRaises(RuntimeError) as e:
            injection.prime(Commands(self.target), self.in_log)
        self.assertIn("InjectionNext's log path isn't the command log after priming", str(e.exception))

    def test_no_control_socket_reads_the_file_only(self):
        injection.PRIME_ROUNDS = 2
        with self.assertRaises(RuntimeError):
            injection.prime(Commands(self.target), self.in_log)

    def test_control_logs_without_a_socket_is_none(self):
        self.assertIsNone(injection.control_logs(0))


if __name__ == "__main__":
    unittest.main()
