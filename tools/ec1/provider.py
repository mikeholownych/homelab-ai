"""Offline EC-1 reference state machine. No transport listener or execution capability.

Principals and admission grants must originate in a trusted controller adapter.
SQLite transactions serialize admission, ownership and fence changes.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json
import secrets
import sqlite3

from canonical import canonical, content_digest, manifest_digest, receipt_preimage, request_digest
from qualify import FORMAT, schema, validate_header, validate_request
from jsonschema import Draft202012Validator

MAX_ARTIFACT = 1048576
MAX_LEASE = 3600


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def decode(value):
    if not isinstance(value, str) or len(value) > (MAX_ARTIFACT * 4 + 2) // 3:
        raise Denied("invalid_artifact", 400)
    try:
        data = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    except ValueError as exc:
        raise Denied("invalid_artifact", 400) from exc
    if encode(data) != value or len(data) > MAX_ARTIFACT:
        raise Denied("invalid_artifact", 400)
    return data


class Denied(Exception):
    def __init__(self, reason, status):
        super().__init__(reason)
        self.reason, self.status = reason, status


@dataclass(frozen=True)
class Principal:
    tenant: str
    domain: str
    client: str
    worker: str
    session: str
    scope: str

    def owner(self):
        return json.dumps([self.tenant, self.domain, self.client, self.worker, self.session, self.scope],
                          separators=(",", ":"))


class Provider:
    def __init__(self, database, clock, capacity=1, retention=30 * 86400, job_id_factory=None):
        if capacity < 1 or retention < 1:
            raise ValueError("invalid configuration")
        self.database, self.clock = str(database), clock
        self.capacity, self.retention = capacity, retention
        self.job_id_factory = job_id_factory or (lambda: secrets.token_hex(16))
        with self.tx() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS grants (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, epoch INTEGER NOT NULL,
              token TEXT NOT NULL, expires INTEGER NOT NULL, consumed INTEGER NOT NULL,
              binding TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, idem TEXT NOT NULL, digest TEXT NOT NULL,
              attempt TEXT NOT NULL, grant_id TEXT NOT NULL, epoch INTEGER NOT NULL,
              token TEXT NOT NULL, state TEXT NOT NULL, expires INTEGER NOT NULL,
              UNIQUE(owner, idem));
            CREATE TABLE IF NOT EXISTS cancellations (
              owner TEXT NOT NULL, attempt TEXT NOT NULL, PRIMARY KEY(owner, attempt));
            CREATE TABLE IF NOT EXISTS artifacts (
              id TEXT PRIMARY KEY, owner TEXT NOT NULL, job TEXT NOT NULL, data BLOB NOT NULL,
              digest TEXT NOT NULL, token_hash TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS events (
              job TEXT NOT NULL, seq INTEGER NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL,
              created INTEGER NOT NULL, PRIMARY KEY(job, seq));
            CREATE TABLE IF NOT EXISTS event_heads (
              job TEXT PRIMARY KEY, seq INTEGER NOT NULL, digest TEXT NOT NULL);
            """)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            if db.in_transaction:
                db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def bind(self, principal, request, operation):
        if isinstance(request, dict) and isinstance(request.get("protocol_version"), str) and request["protocol_version"] != "1.0.0":
            raise Denied("incompatible_version", 400)
        if validate_request(operation, request) or validate_header(request):
            raise Denied("invalid_request", 400)
        if (request["worker_id"] != principal.worker or request["client_id"] != principal.client
                or request["client_scope"] != principal.scope
                or request.get("tenant_id", principal.tenant) != principal.tenant
                or request.get("trust_domain", principal.domain) != principal.domain
                or request.get("session_id", principal.session) != principal.session):
            raise Denied("unauthorized_request", 403)
        if request["request_digest"] != request_digest(request):
            raise Denied("request_digest", 400)

    @staticmethod
    def binding(request):
        return canonical({"attempt": request["attempt_id"], "endpoint": request["endpoint_id"],
                          "operation": request["operation"], "candidate": request["candidate_manifest"]["manifest_digest"],
                          "policy": request["candidate_manifest"]["policy_digest"]}).decode()

    def grant(self, principal, grant_id, request, duration=3600):
        """Controller-only in-process entry point; never exposed as a worker operation."""
        if not 1 <= duration <= MAX_LEASE:
            raise Denied("invalid_lease_duration", 400)
        with self.tx() as db:
            old = db.execute("SELECT * FROM grants WHERE id=?", (grant_id,)).fetchone()
            if old and old["owner"] != principal.owner():
                raise Denied("unauthorized_request", 403)
            if old and old["consumed"]:
                raise Denied("replayed_lease", 409)
            epoch = old["epoch"] + 1 if old else 1
            token = secrets.token_hex(32)
            db.execute("INSERT OR REPLACE INTO grants VALUES (?,?,?,?,?,0,?)",
                       (grant_id, principal.owner(), epoch, token, self.clock() + duration, self.binding(request)))
            return {"lease_id": grant_id, "lease_epoch": epoch, "fencing_token": token}

    def submit(self, principal, request, *, capability_expires, expected_manifest, expected_policy):
        self.bind(principal, request, "submit_job")
        if principal.scope != "workload":
            raise Denied("unauthorized_request", 403)
        candidate = request["candidate_manifest"]
        if (candidate["manifest_digest"] != manifest_digest(candidate)
                or candidate["manifest_digest"] != expected_manifest
                or candidate["policy_digest"] != expected_policy):
            raise Denied("wrong_candidate_or_policy", 400)
        fingerprint = content_digest(request)
        owner = principal.owner()
        fence = request["admission_fence"]
        with self.tx() as db:
            previous = db.execute("SELECT * FROM jobs WHERE owner=? AND idem=?",
                                  (owner, request["idempotency_key"])).fetchone()
            if previous:
                if previous["digest"] != fingerprint:
                    raise Denied("changed_key_payload", 409)
                return dict(previous), True
            if self.clock() >= capability_expires:
                raise Denied("stale_capability", 409)
            grant = db.execute("SELECT * FROM grants WHERE id=?", (fence["lease_id"],)).fetchone()
            if not grant or grant["owner"] != owner:
                raise Denied("unauthorized_request", 403)
            if self.clock() >= grant["expires"]:
                raise Denied("expired_lease", 410)
            if grant["binding"] != self.binding(request):
                raise Denied("stale_lease_epoch", 409)
            if grant["epoch"] != fence["lease_epoch"] or not hmac.compare_digest(grant["token"], fence["fencing_token"]):
                raise Denied("stale_lease_epoch", 409)
            if grant["consumed"]:
                raise Denied("replayed_lease", 409)
            if db.execute("SELECT 1 FROM cancellations WHERE owner=? AND attempt=?",
                          (owner, request["attempt_id"])).fetchone():
                raise Denied("cancelled", 409)
            # An attempt identifies one admission even if a caller changes its key.
            # Unknown effects must remain bound to the original durable job.
            if db.execute("SELECT 1 FROM jobs WHERE owner=? AND attempt=?",
                          (owner, request["attempt_id"])).fetchone():
                raise Denied("attempt_already_used", 409)
            active = db.execute("SELECT count(*) FROM jobs WHERE state IN ('admitted','running','effects_unknown')").fetchone()[0]
            if active >= self.capacity:
                raise Denied("capacity_unavailable", 409)
            job = self.job_id_factory()
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (job, owner, request["idempotency_key"], fingerprint, request["attempt_id"],
                        fence["lease_id"], grant["epoch"], grant["token"], "admitted", grant["expires"]))
            db.execute("UPDATE grants SET consumed=1 WHERE id=?", (fence["lease_id"],))
            self._event(db, job, "admitted")
            return dict(db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()), False

    def _event(self, db, job, state):
        previous = db.execute("SELECT seq,digest FROM event_heads WHERE job=?", (job,)).fetchone()
        seq = previous["seq"] + 1 if previous else 0
        body = {"job_id": job, "sequence": seq, "state": state}
        if previous:
            body["previous_digest"] = previous["digest"]
        data = canonical(body)
        db.execute("INSERT INTO events VALUES (?,?,?,?,?)", (job, seq, data.decode(), sha(data), self.clock()))
        db.execute("INSERT OR REPLACE INTO event_heads VALUES (?,?,?)", (job, seq, sha(data)))

    def _job(self, db, principal, job):
        row = db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job, principal.owner())).fetchone()
        if not row:
            raise Denied("unauthorized_request", 403)
        return row

    def status(self, principal, job):
        with self.tx() as db:
            return self._job(db, principal, job)["state"]

    def query_status(self, principal, request):
        """Resolve a client-known attempt without requiring a submit reply."""
        self.bind(principal, request, "query_status")
        with self.tx() as db:
            rows = db.execute(
                "SELECT jobs.*, grants.binding FROM jobs JOIN grants ON grants.id=jobs.grant_id "
                "WHERE jobs.owner=? AND jobs.attempt=? AND grants.owner=jobs.owner",
                (principal.owner(), request["attempt_id"])).fetchall()
            matches = [row for row in rows
                       if json.loads(row["binding"])["endpoint"] == request["endpoint_id"]]
            if len(matches) != 1 or ("job_id" in request and request["job_id"] != matches[0]["id"]):
                raise Denied("unauthorized_request", 403)
            return matches[0]["state"]

    def transition(self, principal, job, epoch, token, target):
        """Synthetic controller transition; no process is launched."""
        with self.tx() as db:
            row = self._job(db, principal, job)
            grant = db.execute("SELECT * FROM grants WHERE id=?", (row["grant_id"],)).fetchone()
            if (not grant or grant["owner"] != principal.owner() or epoch != row["epoch"]
                    or epoch != grant["epoch"] or not hmac.compare_digest(token, row["token"])
                    or not hmac.compare_digest(token, grant["token"]) or self.clock() >= row["expires"]
                    or self.clock() >= grant["expires"]):
                raise Denied("stale_lease_epoch", 409)
            allowed = {"admitted": {"running", "cancelled"}, "running": {"completed", "failed"}}
            if target not in allowed.get(row["state"], set()):
                raise Denied("invalid_transition", 409)
            db.execute("UPDATE jobs SET state=? WHERE id=?", (target, job))
            self._event(db, job, target)

    def renew(self, principal, job, epoch, token, duration=3600):
        if not 1 <= duration <= MAX_LEASE:
            raise Denied("invalid_lease_duration", 400)
        with self.tx() as db:
            row = self._job(db, principal, job)
            grant = db.execute("SELECT * FROM grants WHERE id=?", (row["grant_id"],)).fetchone()
            if (not grant or grant["owner"] != principal.owner() or row["epoch"] != epoch
                    or grant["epoch"] != epoch or not hmac.compare_digest(token, row["token"])
                    or not hmac.compare_digest(token, grant["token"]) or self.clock() >= row["expires"]
                    or self.clock() >= grant["expires"] or row["state"] not in {"admitted", "running"}):
                raise Denied("stale_lease_epoch", 409)
            expires, next_epoch, next_token = self.clock() + duration, epoch + 1, secrets.token_hex(32)
            db.execute("UPDATE grants SET expires=?,epoch=?,token=? WHERE id=?",
                       (expires, next_epoch, next_token, row["grant_id"]))
            db.execute("UPDATE jobs SET expires=?,epoch=?,token=? WHERE id=?",
                       (expires, next_epoch, next_token, job))
            return next_epoch, next_token

    def cancel(self, principal, attempt, fence, job=None):
        with self.tx() as db:
            grant = db.execute("SELECT * FROM grants WHERE id=?", (fence["lease_id"],)).fetchone()
            if (not grant or grant["owner"] != principal.owner() or grant["epoch"] != fence["lease_epoch"]
                    or not hmac.compare_digest(grant["token"], fence["fencing_token"])
                    or json.loads(grant["binding"])["attempt"] != attempt or self.clock() >= grant["expires"]):
                raise Denied("stale_lease_epoch", 409)
            if job is None:
                matches = db.execute("SELECT id FROM jobs WHERE owner=? AND attempt=?",
                                     (principal.owner(), attempt)).fetchall()
                if len(matches) > 1:
                    raise Denied("identity_mismatch", 409)
                if matches:
                    job = matches[0]["id"]
            if job:
                row = self._job(db, principal, job)
                if (row["attempt"] != attempt or row["grant_id"] != fence["lease_id"]
                        or row["epoch"] != fence["lease_epoch"]
                        or not hmac.compare_digest(row["token"], fence["fencing_token"])):
                    raise Denied("identity_mismatch", 409)
                if row["state"] in {"completed", "failed", "cancelled", "effects_unknown"}:
                    return row["state"]
                state = "cancelled" if row["state"] == "admitted" else "effects_unknown"
                db.execute("UPDATE jobs SET state=? WHERE id=?", (state, job))
                self._event(db, job, state)
            else:
                state = "cancelled"
            db.execute("INSERT OR IGNORE INTO cancellations VALUES (?,?)", (principal.owner(), attempt))
            return state

    def recover(self):
        """Controller startup marks in-flight effects uncertain; never re-executes."""
        with self.tx() as db:
            rows = db.execute("SELECT id FROM jobs WHERE state='running'").fetchall()
            for row in rows:
                db.execute("UPDATE jobs SET state='effects_unknown' WHERE id=?", (row["id"],))
                self._event(db, row["id"], "effects_unknown")

    def write_artifact(self, principal, job, encoded, size, digest, *, read_only=False, ttl=3600):
        if read_only:
            raise Denied("read_only_violation", 403)
        data = decode(encoded)
        if type(size) is not int or len(data) != size or sha(data) != digest or not 1 <= ttl <= MAX_LEASE:
            raise Denied("invalid_artifact", 400)
        artifact, token = secrets.token_hex(16), secrets.token_urlsafe(32)
        with self.tx() as db:
            self._job(db, principal, job)
            db.execute("INSERT INTO artifacts VALUES (?,?,?,?,?,?,?)",
                       (artifact, principal.owner(), job, data, digest, sha(token.encode()), self.clock() + ttl))
        return artifact, token

    def fetch_artifact(self, principal, job, artifact, token, max_bytes=MAX_ARTIFACT):
        if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_ARTIFACT or len(token) > 4096:
            raise Denied("invalid_artifact", 400)
        with self.tx() as db:
            row = db.execute("SELECT * FROM artifacts WHERE id=?", (artifact,)).fetchone()
            if (not row or row["owner"] != principal.owner() or row["job"] != job
                    or not hmac.compare_digest(row["token_hash"], sha(token.encode()))
                    or self.clock() >= row["expires"]):
                raise Denied("cross_session_artifact_isolation", 403)
            data = bytes(row["data"])
            if sha(data) != row["digest"]:
                raise Denied("artifact_integrity", 409)
            part = data[:max_bytes]
            return {"content_base64url": encode(part), "size_bytes": len(part),
                    "content_digest": sha(part), "total_size_bytes": len(data),
                    "artifact_digest": row["digest"], "truncated": len(part) < len(data)}

    def expire_events(self):
        with self.tx() as db:
            return db.execute("DELETE FROM events WHERE created <= ?", (self.clock() - self.retention,)).rowcount


def sign_receipt(fields, private_key):
    """Caller supplies an authorized signer; tests use only ephemeral fixture keys."""
    preimage = receipt_preimage(fields)
    return {**fields, "digest": sha(preimage), "signature": encode(private_key.sign(preimage))}


@dataclass(frozen=True)
class ReceiptTrust:
    key: object
    tenant: str
    domain: str
    worker: str
    valid_from: int
    valid_until: int
    revoked: bool = False


def verify_receipt(receipt, trusted_keys, principal, job, expected, *, verification_time=None, skew_seconds=300):
    """Verify against trusted admission context, never values taken from the receipt."""
    try:
        receipt_schema = {"$ref": "#/definitions/receipt",
                          "definitions": schema("responses")["definitions"]}
        if not Draft202012Validator(receipt_schema, format_checker=FORMAT).is_valid(receipt):
            return False
        required_context = {"operation", "profile", "candidate_manifest_digest",
                            "lease_id", "fencing_token", "limits"}
        if set(expected) != required_context or any(receipt[k] != expected[k] for k in required_context):
            return False
        if receipt["protocol_version"] != "1.0.0":
            return False
        if receipt["signature_algorithm"] != "Ed25519":
            return False
        trust = trusted_keys[receipt["signature_key_id"]]
        issued = datetime.fromisoformat(receipt["issued_at"].replace("Z", "+00:00"))
        started, completed, observed = (
            datetime.fromisoformat(receipt[k].replace("Z", "+00:00"))
            for k in ("started_at", "completed_at", "observed_at"))
        verified_at = verification_time if verification_time is not None else datetime.now(timezone.utc)
        if (not isinstance(verified_at, datetime) or verified_at.tzinfo is None
                or type(skew_seconds) is not int or skew_seconds < 0):
            return False
        if issued > verified_at + timedelta(seconds=skew_seconds):
            return False
        if not started <= completed <= observed <= issued:
            return False
        if (issued.tzinfo is None or trust.revoked or receipt["job_id"] != job
                or receipt["worker_id"] != principal.worker
                or (trust.tenant, trust.domain, trust.worker) != (principal.tenant, principal.domain, principal.worker)
                or not trust.valid_from <= issued.timestamp() < trust.valid_until):
            return False
        preimage = receipt_preimage(receipt)
        if sha(preimage) != receipt["digest"]:
            return False
        signature = base64.b64decode(receipt["signature"] + "=" * (-len(receipt["signature"]) % 4),
                                     altchars=b"-_", validate=True)
        trust.key.verify(signature, preimage)
        return True
    except (KeyError, ValueError, TypeError, OverflowError):
        return False
    except Exception as exc:
        from cryptography.exceptions import InvalidSignature
        if isinstance(exc, InvalidSignature):
            return False
        raise
