"""Which files were touched, told by the system (`kqueue`) instead of asked one by one: on a quiet Mac, comparing the times of
a large app's 628 Swift files four times a second takes 2-3 % of a core by itself.

It only says that something happened to a file. What changed is for the caller to find out, and so is what it can't tell: a
folder above a file moved away, or a file on a disk that doesn't report. So the caller compares now and then all the same."""
from __future__ import annotations

import fcntl
import os
import resource
import select

ANY_TOUCH = (select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND | select.KQ_NOTE_ATTRIB | select.KQ_NOTE_DELETE
             | select.KQ_NOTE_RENAME)
FIRST_FD = 1024  # each followed file stays open, numbered from here: `select`, which waits for connections, takes only lower ones


def _allowed(files: int) -> bool:
    """Whether that many can be open from FIRST_FD on. macOS gives a program 256 unless it asks for more, so this asks."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    needed = FIRST_FD + files
    if soft >= needed:
        return True
    if needed > hard:
        return False
    try:
        resource.setrlimit(resource.RLIMIT_NOFILE, (needed, hard))
        return True
    except (OSError, ValueError):
        return False


class Touched:
    """One thread's: the watcher follows its files and asks; no other thread may."""

    def __init__(self):
        self.kq: select.kqueue | None = None  # None: nothing is followed, so it can't tell
        self.open: dict[str, int] = {}
        self.names: dict[int, str] = {}
        self.missing: list[str] = []  # couldn't be opened or followed: `check` looks whether they're there

    def follow(self, paths: list[str]) -> None:
        """These files or folders, and no others. Call it before comparing: a save from then on is told by `check`."""
        wanted = set(paths)
        if not _allowed(len(wanted)):
            self.close()
            return
        for path in self.open.keys() - wanted:
            self._drop(self.open[path])
        self.missing = []
        if self.kq is None:
            self.kq = select.kqueue()
        for path in wanted - self.open.keys():
            try:
                self._open(path)
            except OSError:  # not there; or it is and can't be followed, and then `check` says yes every time
                self.missing.append(path)

    def check(self) -> bool:
        """Whether a followed file was touched since the last time, or a missing one is there. True when it can't tell."""
        if self.kq is None:
            return True
        told = self.kq.control(None, len(self.open) + 1, 0)
        for event in told:
            self._drop(event.ident)  # the path may be another file now, so `follow` opens it again
        return bool(told) or any(os.path.exists(p) for p in self.missing)

    def _open(self, path: str) -> None:
        low = os.open(path, os.O_EVTONLY)
        try:
            fd = fcntl.fcntl(low, fcntl.F_DUPFD_CLOEXEC, FIRST_FD)
        finally:
            os.close(low)
        self.open[path], self.names[fd] = fd, path
        try:
            self.kq.control([select.kevent(fd, select.KQ_FILTER_VNODE, select.KQ_EV_ADD | select.KQ_EV_CLEAR, ANY_TOUCH)], 0)
        except OSError:
            self._drop(fd)
            raise

    def _drop(self, fd: int) -> None:
        del self.open[self.names.pop(fd)]
        os.close(fd)

    def close(self) -> None:
        for fd in list(self.names):
            self._drop(fd)
        if self.kq is not None:
            self.kq.close()
            self.kq = None
