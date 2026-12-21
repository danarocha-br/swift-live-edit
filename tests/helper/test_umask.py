"""Plan 5 step 5: the helper never changes the process umask (SourceKit-LSP spawned under 0o177 never answered)."""
import os
import socketserver
import stat
import tempfile
import unittest
from pathlib import Path

from tests.helper import support  # noqa: F401
from helper import daemon


class UmaskTests(unittest.TestCase):
    def test_serving_a_socket_leaves_the_umask_and_makes_it_private(self):
        before = os.umask(0o022)
        os.umask(before)
        with tempfile.TemporaryDirectory(dir="/tmp") as d:
            path = Path(d) / "t.sock"
            daemon.serve_unix(path, socketserver.StreamRequestHandler)
            now = os.umask(before)
            os.umask(now)
            self.assertEqual(now, before)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
