"""Small transactional LRU namespaces shared by gateway generations."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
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


class StateCache:
    def __init__(self, namespace: str, limit: int):
        self.db = _connect()
        self.lock = threading.Lock()
        self.namespace = namespace
        self.limit = limit

    def access(self, key: str, now: float, value: Any = None,
               ranks: dict[str, int] | None = None) -> Any:
        """Touch on read without extending TTL. Serialize tier upgrades across processes."""
        with self.lock, self.db as db:
            db.execute("DELETE FROM cache WHERE namespace=? AND expires<=?", (self.namespace, now))
            args = (self.namespace, key)
            if value is None:
                row = db.execute("SELECT value FROM cache WHERE namespace=? AND key=?", args).fetchone()
                if row is None:
                    return None
                db.execute("UPDATE cache SET seq=(SELECT MAX(seq)+1 FROM cache) "
                           "WHERE namespace=? AND key=?", args)
                return json.loads(row[0])
            if ranks:
                prior = db.execute("SELECT value FROM cache WHERE namespace=? AND key=?", args).fetchone()
                if prior:
                    value = max(value, json.loads(prior[0]), key=ranks.__getitem__)
            db.execute("INSERT OR REPLACE INTO cache(namespace,key,expires,value) VALUES(?,?,?,?)",
                       (*args, now + 1800, json.dumps(value, separators=(",", ":"))))
            db.execute("DELETE FROM cache WHERE seq IN (SELECT seq FROM cache WHERE namespace=? "
                       "ORDER BY seq DESC LIMIT -1 OFFSET ?)", (self.namespace, self.limit))
