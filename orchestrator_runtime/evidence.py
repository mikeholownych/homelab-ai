"""Tamper-evident evidence chain (R11) and the prompt data policy.

Each record carries the previous record's hash; the chain continues across gateway restarts (the last persisted hash is
read and the chain verified at start). A break is never repaired in place: it is evidenced and the chain continues from
an explicit link record. Every ANCHOR_EVERY records the chain head is written to the journal, which the gateway user
cannot rewrite, so editing the file is detectable even if the attacker recomputes every hash.

Data policy (default ``hash``): evidence never stores prompt text unless explicitly configured to.

    python3 -m orchestrator_runtime.evidence_cli verify <file>     # exit 0 when the chain is intact
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from typing import Iterable, Iterator

import fcntl
import hashlib
import json
import os
import re
import socket
import sys
import threading
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ANCHOR_EVERY = 100
ANCHOR_SECONDS = 300.0
PROMPT_POLICIES = ("hash", "redact", "store")
_LONG_TOKEN = re.compile(r"[A-Za-z0-9+/=_\-]{24,}")


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def record_hash(record: dict[str, Any]) -> str:
    body = {k: v for k, v in record.items() if k != "record_hash"}
    return hashlib.sha256(canonical(body).encode()).hexdigest()


def verify_lines(lines: Iterable[str | bytes]) -> tuple[bool, int, str | None, list[str]]:
    """(intact, records, head_hash, problems). A link record (event=chain_break_detected) legitimately restarts linkage."""
    previous: str | None = None
    problems = deque(maxlen=50)
    count = 0
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            problems.append(f"line {number}: not JSON")
            previous = None
            continue
        if not isinstance(record, dict):
            problems.append(f"line {number}: record must be an object")
            previous = None
            continue
        count += 1
        if record.get("record_hash") != record_hash(record):
            problems.append(f"line {number}: record_hash mismatch")
        if record.get("event") == "chain_genesis" and (count != 1 or record.get("previous_hash") is not None):
            problems.append(f"line {number}: chain_genesis is only valid as the first record")
        if count == 1 and record.get("previous_hash") is not None:
            problems.append(f"line {number}: first record must not link to a missing predecessor")
        if count > 1 and record.get("previous_hash") != previous:
            problems.append(f"line {number}: previous_hash does not link to line before")
        previous = record.get("record_hash")
    return not problems, count, previous, list(problems)


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path) -> tuple[bool, int, str | None, list[str]]:
    """Verify current and sealed predecessors with a bounded working set per segment."""
    current = path
    total, final_head = 0, None
    problems = deque(maxlen=50)
    visited = set()
    expected_head = None
    while current not in visited:
        visited.add(current)
        with current.open("rb") as stream:
            first_line = stream.readline()
            try:
                first = json.loads(first_line) if first_line.strip() else {}
            except ValueError:
                first = {}
            stream.seek(0)
            intact, count, head, faults = verify_lines(stream)
        if current == path:
            final_head = head
        elif not expected_head or head != expected_head:
            problems.append("sealed predecessor head mismatch")
        total += count
        problems.extend(faults)
        previous = first.get("sealed_predecessor") if isinstance(first, dict) else None
        if not previous:
            return not problems, total, final_head, list(problems)
        if not isinstance(previous, dict):
            problems.append("invalid sealed predecessor")
            break
        expected_head = previous.get("head")
        name = previous.get("file", "")
        if not name or Path(name).name != name:
            problems.append("invalid sealed predecessor path")
            break
        predecessor = current.parent / name
        if not predecessor.is_file() or file_digest(predecessor) != previous.get("sha256"):
            problems.append("sealed predecessor missing or digest mismatch")
            break
        current = predecessor
    else:
        problems.append("sealed predecessor cycle")
    return False, total, final_head, list(problems)


def scrub(text: str, policy: str) -> str:
    """Apply the data policy to free text that may echo prompt content (e.g. a provider error body)."""
    if policy == "store":
        return text
    digest = hashlib.sha256(text.encode()).hexdigest()[:16]
    if policy == "redact":
        return _LONG_TOKEN.sub("<redacted>", text[:120]) + f" [sha256:{digest}]"
    return f"[sha256:{digest} len:{len(text)}]"


class SyslogEvidenceStreamer:
    """Streams evidence records to a stream/file/socket in RFC 5424 structured syslog format."""

    def __init__(
        self,
        stream: Any = None,
        app_name: str = "aihost-gateway",
        facility: int = 16,
        *,
        host: str | None = None,
        port: int = 514,
        protocol: str = "udp",
    ) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.app_name = app_name
        self.facility = facility  # local0 by default
        self.host = host
        self.port = port
        self.protocol = protocol.lower()
        self._sock: socket.socket | None = None
        self._sock_lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "SyslogEvidenceStreamer" | None:
        host = os.environ.get("ORCHESTRATOR_SYSLOG_HOST")
        if not host:
            if os.environ.get("ORCHESTRATOR_SYSLOG_ENABLED") == "true":
                return cls()
            return None
        port = int(os.environ.get("ORCHESTRATOR_SYSLOG_PORT", "514"))
        protocol = os.environ.get("ORCHESTRATOR_SYSLOG_PROTOCOL", "udp")
        app_name = os.environ.get("ORCHESTRATOR_SYSLOG_APP_NAME", "aihost-gateway")
        facility = int(os.environ.get("ORCHESTRATOR_SYSLOG_FACILITY", "16"))
        return cls(host=host, port=port, protocol=protocol, app_name=app_name, facility=facility)

    def _send_network(self, data: bytes) -> None:
        with self._sock_lock:
            try:
                if self.protocol == "tcp":
                    if self._sock is None:
                        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        sock.settimeout(2.0)
                        sock.connect((self.host, self.port))
                        self._sock = sock
                    self._sock.sendall(data)
                else:
                    if self._sock is None:
                        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    self._sock.sendto(data, (self.host, self.port))
            except Exception:
                if self._sock:
                    try:
                        self._sock.close()
                    except Exception:
                        pass
                self._sock = None

    def __call__(self, record: dict[str, Any]) -> None:
        severity = 4 if ("failed" in record.get("event", "") or "rejected" in record.get("event", "")) else 6
        pri = (self.facility * 8) + severity
        ts = record.get("recorded_at") or datetime.now(timezone.utc).isoformat()
        event_name = record.get("event", "event")
        payload = canonical(record)
        msg = f"<{pri}>1 {ts} - {self.app_name} - {event_name} - {payload}\n"
        if self.host:
            self._send_network(msg.encode("utf-8"))
        else:
            try:
                self.stream.write(msg)
                self.stream.flush()
            except Exception:
                pass

    def close(self) -> None:
        with self._sock_lock:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None


class EvidenceStore:
    def __init__(self, path: str | Path | None = None, *, anchor_stream=None) -> None:
        self.path = Path(path) if path else None
        self._records = deque(maxlen=max(1, int(os.environ.get("ORCHESTRATOR_EVIDENCE_RING_SIZE", "1024"))))
        self._streamers: list[Callable[[dict[str, Any]], None]] = []
        self._lock = threading.Lock()
        # Health must never wait for file writes, rotation fsync or external streamers.
        self._head_lock = threading.Lock()
        self._anchor_stream = anchor_stream if anchor_stream is not None else sys.stderr
        self._head: str | None = None
        self._total_records = 0
        self._since_anchor = 0
        self._anchored_at = time.monotonic()
        self._fingerprint = None
        self._needs_separator = False
        self._sync_pending = False
        self.chain_valid = True
        self.chain_problems: list[str] = []
        env_streamer = SyslogEvidenceStreamer.from_env()
        if env_streamer:
            self.add_streamer(env_streamer)
        if self.path and self.path.exists():
            with self._transaction():
                pass

    def add_streamer(self, streamer: Callable[[dict[str, Any]], None]) -> None:
        """Register an external streamer (e.g. SyslogEvidenceStreamer or SIEM forwarder)."""
        with self._lock:
            self._streamers.append(streamer)

    def genesis(self, **fields: Any) -> str:
        """Start a new chain explicitly (e.g. after sealing a legacy file); only valid on an empty store."""
        with self._transaction():
            if self._head is not None:
                raise ValueError("chain_genesis is only valid at the start of an empty chain")
            return self._append_locked("chain_genesis", **fields)

    def _identity(self) -> tuple[int, int, int, int, int]:
        info = self.path.stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        with self._lock:
            self._pending_stream = []
            try:
                if not self.path:
                    yield
                    return
                self.path.parent.mkdir(parents=True, exist_ok=True)
                # The data inode changes on rotation. Lock a stable sibling instead.
                lock_path = self.path.with_name("." + self.path.name + ".lock")
                fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "r+b"):
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    if self._sync_pending:
                        self._sync_directory()
                    if self.path.exists():
                        identity = self._identity()
                        if identity != self._fingerprint:
                            # A different writer may have failed after rename. Its
                            # pending sync flag cannot survive a process handoff.
                            if self._fingerprint is None or identity[:2] != self._fingerprint[:2]:
                                self._sync_directory()
                            self._resume()
                    elif self._fingerprint is not None:
                        raise OSError("active evidence file disappeared")
                    yield
            finally:
                # External callbacks must not hold the cross-process lock.
                for record in self._pending_stream:
                    for streamer in self._streamers:
                        try:
                            streamer(record)
                        except Exception:
                            pass
                self._pending_stream.clear()

    def _resume(self) -> None:
        try:
            intact, count, head, problems = verify_file(self.path)
        except OSError as error:
            # Never append with a fresh head when an existing chain cannot be read. That would create a
            # disconnected suffix while making the gateway look healthy.
            raise OSError(f"cannot read existing evidence chain at {self.path}") from error
        identity = self._identity()
        self._needs_separator = False
        if identity[2]:
            with self.path.open("rb") as stream:
                stream.seek(-1, os.SEEK_END)
                self._needs_separator = stream.read(1) != b"\n"
        # A torn/partial final line makes the file unreadable forever and can absorb
        # the recovery marker. Truncate only a trailing fragment that is not valid JSON,
        # but record an explicit discontinuity so operators can see evidence was lost.
        trimmed_torn_tail = False
        if not intact and identity[2] and problems and any("not JSON" in p for p in problems):
            with self.path.open("rb") as stream:
                data = stream.read()
            # remove a trailing partial line (no newline) that fails to parse
            if data and not data.endswith(b"\n"):
                nl = data.rfind(b"\n")
                candidate = data[nl + 1:] if nl >= 0 else data
                try:
                    json.loads(candidate)
                except Exception:
                    trimmed = data[: nl + 1] if nl >= 0 else b""
                    tmp = self.path.with_suffix(self.path.suffix + ".trim")
                    try:
                        with tmp.open("wb") as out:
                            out.write(trimmed)
                            out.flush()
                            os.fsync(out.fileno())
                        os.replace(tmp, self.path)
                        self._sync_directory()
                    finally:
                        if tmp.exists():
                            tmp.unlink()
                    identity = self._identity()
                    self._needs_separator = False
                    intact, count, head, problems = verify_file(self.path)
                    trimmed_torn_tail = True
        self._fingerprint = identity
        with self._head_lock:
            self._head = head
        self._total_records = count
        self.chain_valid = intact
        self.chain_problems = problems[:20]
        if not intact:
            self._append_locked("chain_break_detected", problems=problems[:20], records=count, resumed_from=head)
        elif trimmed_torn_tail:
            # Preserve an explicit discontinuity: a torn tail was discarded so future
            # appends remain well-formed, but the lost bytes must not be silent.
            self._append_locked(
                "chain_break_detected",
                problems=["trailing partial record truncated after torn write"],
                records=count,
                resumed_from=head,
                truncated_torn_tail=True,
            )
        else:
            self._emit_anchor()

    def _emit_anchor(self) -> None:
        try:
            self._anchor_stream.write(f"evidence_anchor head={self._head} records={self._total_records} "
                                      f"at={datetime.now(timezone.utc).isoformat()}\n")
            self._anchor_stream.flush()
        except (OSError, ValueError):
            pass
        self._since_anchor = 0
        self._anchored_at = time.monotonic()

    def _rotate_if_needed(self) -> None:
        limit = max(1024, int(os.environ.get("ORCHESTRATOR_EVIDENCE_SEGMENT_BYTES", str(64 * 1024 * 1024))))
        if not self.path or not self._head or not self.path.exists():
            return
        sealed = self.path.with_name(self.path.name + ".sealed-" + self._head)
        active = self.path.stat()
        # A previous writer may have linked the seal before stopping. Finish
        # that rotation even if this writer uses a larger segment limit.
        if active.st_size < limit and not (
            active.st_nlink > 1 and sealed.exists() and sealed.samefile(self.path)
        ):
            return
        with self.path.open("rb") as previous:
            os.fsync(previous.fileno())
        digest = file_digest(self.path)
        if sealed.exists():
            if file_digest(sealed) != digest:
                raise OSError("sealed evidence identity collision")
        else:
            # Link the existing inode before atomic replacement: interruption never loses the active chain.
            os.link(self.path, sealed)
        genesis = {"evidence_id": str(uuid.uuid4()), "event": "chain_genesis",
                   "recorded_at": datetime.now(timezone.utc).isoformat(), "previous_hash": None,
                   "sealed_predecessor": {"file": sealed.name, "sha256": digest, "head": self._head}}
        genesis["record_hash"] = record_hash(genesis)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".evidence-", delete=False) as stream:
                temporary = Path(stream.name)
                os.chmod(temporary, self.path.stat().st_mode & 0o777)
                stream.write(canonical(genesis) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            # Replacement publishes the genesis even when directory fsync fails.
            self._sync_pending = True
            self._needs_separator = False
            self._publish(genesis)
            self._emit_anchor()
            self._sync_directory()
        finally:
            if temporary and temporary.exists():
                temporary.unlink()

    def _sync_directory(self) -> None:
        descriptor = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
            self._sync_pending = False
        finally:
            os.close(descriptor)

    def _publish(self, record: dict[str, Any]) -> None:
        self._total_records += 1
        self._records.append(record)
        with self._head_lock:
            self._head = record["record_hash"]
        self._pending_stream.append(record)
        if self.path:
            self._fingerprint = self._identity()

    def append(self, event: str, **fields: Any) -> str:
        with self._transaction():
            return self._append_locked(event, **fields)

    def _append_locked(self, event: str, **fields: Any) -> str:
        self._rotate_if_needed()
        record = {
            "evidence_id": str(uuid.uuid4()),
            "event": event,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "previous_hash": self._head,
            **fields,
        }
        record["record_hash"] = record_hash(record)
        if self.path:
            with self.path.open("a", encoding="utf-8") as stream:
                stream.write(("\n" if self._needs_separator else "") + canonical(record) + "\n")
        self._needs_separator = False
        self._publish(record)
        self._since_anchor += 1
        if self._since_anchor >= ANCHOR_EVERY or time.monotonic() - self._anchored_at >= ANCHOR_SECONDS:
            self._emit_anchor()
        return record["evidence_id"]

    @property
    def head(self) -> str | None:
        with self._head_lock:
            return self._head

    def records(self) -> list[dict[str, Any]]:
        with self._lock:
            return [record.copy() for record in self._records]


def _main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "verify":
        print("usage: python3 -m orchestrator_runtime.evidence_cli verify <file>", file=sys.stderr)
        return 2
    intact, count, head, problems = verify_file(Path(argv[1]))
    print(json.dumps({"intact": intact, "records": count, "head": head, "problems": problems[:50]}, indent=1))
    return 0 if intact else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
