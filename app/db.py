from collections import deque
from contextlib import contextmanager, closing, nullcontext
import os
from pathlib import Path
from uuid import uuid4
import sqlite3
import threading
from . import config as cfg

_local = threading.local()
_queue = deque()
_guard = threading.Lock()


def uid():
    return uuid4().hex


def connect():
    db = sqlite3.connect(cfg.DB_PATH, isolation_level=None, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def init():
    Path(cfg.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(Path(__file__).with_name("schema.sql").read_text())


def connection():
    # Reuse the SQLite page and statement caches, never a connection across threads.
    key = (os.getpid(), cfg.DB_PATH)
    if getattr(_local, "key", None) != key:
        if hasattr(_local, "db"):
            _local.db.close()
        db = connect()
        _local.db, _local.key = db, key
    return _local.db


@contextmanager
def writer_turn():
    # SQLite's busy handler has no fairness guarantee. Wake only the next writer.
    # Other processes still coordinate through SQLite's BEGIN IMMEDIATE lock.
    ticket = threading.Event()
    with _guard:
        _queue.append(ticket)
        if len(_queue) == 1:
            ticket.set()
    try:
        ticket.wait()
        yield
    finally:
        with _guard:
            _queue.remove(ticket)
            if _queue:
                _queue[0].set()


@contextmanager
def transaction(write=False):
    db = connection()
    if db.in_transaction:
        raise RuntimeError("Nested transactions are not supported")
    with writer_turn() if write else nullcontext():
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def record(db, order_id, kind, at, rider_id=None):
    db.execute("INSERT INTO events(order_id,kind,at,rider_id) VALUES(?,?,?,?)",
               (order_id, kind, at, rider_id))
