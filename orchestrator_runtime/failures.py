"""Request-local failure metadata. Never accept paths, bodies, headers or exception text."""
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
import json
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
