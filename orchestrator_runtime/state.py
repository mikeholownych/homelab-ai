"""Small transactional LRU namespaces shared by gateway generations."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import weakref
from typing import Any


def _connect() -> sqlite3.Connection:
    path = os.getenv("AIHOST_GATEWAY_STATE_DB")
    if path:
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.fchmod(fd, 0o600)
            finally:
                os.close(fd)
            db = sqlite3.connect(path, timeout=1, check_same_thread=False)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                _initialize(db)
                return db
            except sqlite3.Error:
                db.close()
                raise
        except (OSError, sqlite3.Error):
            pass
    db = sqlite3.connect(":memory:", check_same_thread=False)
    _initialize(db)
    return db


def _initialize(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS cache (
        seq INTEGER PRIMARY KEY, namespace TEXT, key TEXT, expires REAL, value TEXT,
        UNIQUE(namespace, key))""")


def _decode_cached(raw: Any, ranks: dict[str, int] | None) -> Any:
    if ranks is None:
        return json.loads(raw)
    # A stale or malformed advisory tier must not block routing or its replacement.
    try:
        tier = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (TypeError, ValueError, RecursionError):
        return None
    return tier if isinstance(tier, str) and tier in ranks else None


class StateCache:
    def __init__(self, namespace: str, limit: int):
        self.db = _connect()
        # Route closures may form cycles. Close the database when its cache is collected.
        weakref.finalize(self, self.db.close)
        # Cache maintenance must never wait for a different gateway writer.
        self.db.execute("PRAGMA busy_timeout=0")
        self.lock = threading.Lock()
        self.namespace = namespace
        self.limit = limit

    def access(self, key: str, now: float, value: Any = None,
               ranks: dict[str, int] | None = None) -> Any:
        """Touch on read without extending TTL. Serialize tier upgrades across processes."""
        args = (self.namespace, key)
        if value is None:
            with self.lock:
                row = self.db.execute(
                    "SELECT seq,CAST(value AS BLOB) FROM cache WHERE namespace=? AND key=? AND expires>?",
                    (*args, now),
                ).fetchone()
                # LRU and expiry maintenance are optional when another writer owns the WAL.
                try:
                    with self.db as db:
                        db.execute("DELETE FROM cache WHERE expires<=?", (now,))
                        if row is not None:
                            db.execute("UPDATE cache SET seq=(SELECT MAX(seq)+1 FROM cache) "
                                       "WHERE namespace=? AND key=? AND seq=?", (*args, row[0]))
                except sqlite3.OperationalError:
                    pass
                return _decode_cached(row[1], ranks) if row is not None else None
        with self.lock, self.db as db:
            db.execute("DELETE FROM cache WHERE expires<=?", (now,))
            if ranks:
                prior = db.execute("SELECT CAST(value AS BLOB) FROM cache WHERE namespace=? AND key=?", args).fetchone()
                previous = _decode_cached(prior[0], ranks) if prior else None
                if previous is not None:
                    value = max(value, previous, key=ranks.__getitem__)
            db.execute("INSERT OR REPLACE INTO cache(namespace,key,expires,value) VALUES(?,?,?,?)",
                       (*args, now + 1800, json.dumps(value, separators=(",", ":"))))
            db.execute("DELETE FROM cache WHERE seq IN (SELECT seq FROM cache WHERE namespace=? "
                       "ORDER BY seq DESC LIMIT -1 OFFSET ?)", (self.namespace, self.limit))
