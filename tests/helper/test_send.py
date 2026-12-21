"""Plan 6 step 8: a write to the app's socket never blocks for good (the carried finding: an app that stopped reading made
a second `stop` hang until the script's 20-minute timeout)."""
import socket
import threading
import time
import unittest

from tests.helper import support  # noqa: F401
from helper.daemon import send_bounded


class SendTests(unittest.TestCase):
    def test_a_reader_that_stopped_reading_times_the_write_out(self):
        a, b = socket.socketpair()
        try:
            t = time.monotonic()
            with self.assertRaises(TimeoutError):
                for _ in range(100000):  # fill the buffer; nobody reads b
                    send_bounded(a, b"x" * 65536, 0.3)
            self.assertLess(time.monotonic() - t, 5)
        finally:
            a.close()
            b.close()

    def test_a_closed_socket_raises_oserror_for_ask_app(self):
        a, b = socket.socketpair()
        a.close()  # the app quit while the page was polling: ask_app catches OSError only
        with self.assertRaises(OSError):
            send_bounded(a, b"x\n", 0.3)
        b.close()

    def test_a_reading_peer_gets_the_whole_message(self):
        a, b = socket.socketpair()
        got = bytearray()

        def read():
            while len(got) < 300000:
                chunk = b.recv(65536)
                if not chunk:
                    return
                got.extend(chunk)
        th = threading.Thread(target=read)
        th.start()
        send_bounded(a, b"y" * 300000, 5.0)
        th.join(5)
        self.assertEqual(bytes(got), b"y" * 300000)
        a.close()
        b.close()


if __name__ == "__main__":
    unittest.main()
