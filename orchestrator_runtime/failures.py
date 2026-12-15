"""Request-local failure metadata. Never accept paths, bodies, headers or exception text."""
from contextlib import closing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
import json
import logging
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

DIRECTORY = Path("/var/log/local-ai/failures")
_lock = Lock()


@dataclass
class FailureContext:
    route: str  # normalized middleware label
    routed_model: str | None = None  # registry ID only
    worker_id: str | None = None
    estimated_tokens: int | None = None
    recorded_status: int | None = None

    def finish_error(self, status: int, second: int) -> None:
        """Count the final HTTP result independently of per-attempt trace rotation."""
        if status != self.recorded_status:
            self.record(status)
        with _lock:
            try:
                with closing(sqlite3.connect(DIRECTORY / "http-errors.sqlite", timeout=1)) as db, db:
                    db.execute("CREATE TABLE IF NOT EXISTS errors (second INTEGER, status INTEGER, "
                               "total INTEGER NOT NULL, PRIMARY KEY (second, status)) WITHOUT ROWID")
                    db.execute("DELETE FROM errors WHERE second <= ?", (second - 3600,))
                    db.execute("INSERT INTO errors VALUES (?, ?, 1) ON CONFLICT(second, status) "
                               "DO UPDATE SET total = total + 1", (second, status))
            except sqlite3.Error:
                logging.getLogger(__name__).warning("Could not persist final HTTP error count")

    def record(self, status: int, code: str = "") -> None:
        if code not in {"timeout", "warming", "worker", "invalid_provider_response",
                        "adapter_unavailable", "pre_generation", "provider", "upstream_error"}:
            try:
                code = HTTPStatus(status).name.lower()
            except ValueError:
                code = "request_failed"
        data = dict(timestamp=datetime.now(timezone.utc).isoformat(), route=self.route,
                    routed_model=self.routed_model, estimated_tokens=self.estimated_tokens,
                    status_code=status, error_code=code)
        if self.worker_id:
            data["worker_id"] = self.worker_id
        with _lock:
            try:
                with NamedTemporaryFile(mode="w", dir=DIRECTORY, prefix="failure-", delete=False) as trace:
                    json.dump(data, trace)
                path = Path(trace.name)
                path.rename(path.with_suffix(".json"))
                self.recorded_status = status
                files = sorted(DIRECTORY.glob("failure-*.json"), key=lambda f: f.stat().st_mtime_ns)
                for expired in files[:-50]:
                    expired.unlink()
            except OSError:
                pass


current: ContextVar[FailureContext | None] = ContextVar("failure", default=None)
