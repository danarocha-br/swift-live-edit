#!/usr/bin/env python3
"""A stand-in "installed app" for the copy tests (plan 3 step 2). Throwaway databases only.

    python3 dbwriter.py <db> [--lock <lockfile>] [--idle] [--exclusive] [--rows N] [--pause S] [--journal wal|delete]

- Takes `flock(LOCK_EX)` on the lock file (when given) before anything else, as Tidepool does, and holds it for life.
- Opens the database (WAL by default) and writes row pairs: two rows with the same `pair` in one transaction, so a copy taken
  between them would show half a pair.
- Prints `ready` once the lock is held and the first pair committed, then one line `pair <n>` per committed pair (flushed),
  so a test that kills it with -9 knows which pairs were committed.
- `--idle`: write `--rows` pairs, then hold the lock and the open connection without writing (wal_autocheckpoint off, so the
  `-wal` keeps its frames). `--exclusive`: one pair, then an open `BEGIN EXCLUSIVE` held for life (with `--journal delete`, every
  other reader is busy).
- Stops on SIGTERM (clean close) or when killed.
"""
import argparse
import fcntl
import os
import signal
import sqlite3
import sys
import time

ap = argparse.ArgumentParser()
ap.add_argument("db")
ap.add_argument("--lock")
ap.add_argument("--idle", action="store_true")
ap.add_argument("--exclusive", action="store_true")
ap.add_argument("--rows", type=int, default=0, help="pairs to write (0: until stopped; --idle default 50)")
ap.add_argument("--pause", type=float, default=0.0)
ap.add_argument("--journal", default="wal", choices=["wal", "delete"])
a = ap.parse_args()

stop = False


def on_term(*_):
    global stop
    stop = True


signal.signal(signal.SIGTERM, on_term)

lock_fd = None
if a.lock:
    lock_fd = os.open(a.lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

con = sqlite3.connect(a.db, isolation_level=None, timeout=10)
con.execute(f"PRAGMA journal_mode={a.journal}")
if a.idle:
    con.execute("PRAGMA wal_autocheckpoint=0")
con.execute("CREATE TABLE IF NOT EXISTS pairs (id INTEGER PRIMARY KEY, pair INTEGER NOT NULL, half INTEGER NOT NULL, "
            "pad BLOB)")
n = con.execute("SELECT coalesce(max(pair), 0) FROM pairs").fetchone()[0]


def write_pair():
    global n
    n += 1
    con.execute("BEGIN IMMEDIATE")
    con.execute("INSERT INTO pairs (pair, half, pad) VALUES (?, 0, randomblob(512))", (n,))
    con.execute("INSERT INTO pairs (pair, half, pad) VALUES (?, 1, randomblob(512))", (n,))
    con.execute("COMMIT")
    print(f"pair {n}", flush=True)


if a.exclusive:
    # A held write transaction. In rollback-journal mode (`--journal delete`) every reader gets SQLITE_BUSY after its busy
    # timeout. (In WAL a held write transaction does not block readers, so the busy fixture is rollback-journal.)
    write_pair()
    con.execute("BEGIN EXCLUSIVE")
    con.execute("INSERT INTO pairs (pair, half) VALUES (0, 0)")
    print("ready", flush=True)
    while not stop:
        time.sleep(0.05)
elif a.idle:
    for _ in range(a.rows or 50):
        write_pair()
    print("ready", flush=True)
    while not stop:
        time.sleep(0.05)
else:
    write_pair()
    print("ready", flush=True)
    count = 1
    while not stop and (a.rows == 0 or count < a.rows):
        write_pair()
        count += 1
        if a.pause:
            time.sleep(a.pause)
    while not stop and a.rows:
        time.sleep(0.05)

con.close()
if lock_fd is not None:
    os.close(lock_fd)
sys.exit(0)
