"""Disposable offline provider controls. No transport or execution is enabled."""
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from canonical import request_digest
from provider import Denied, Principal, Provider, ReceiptTrust, encode, sha, sign_receipt, verify_receipt
from scripts.invariant_evidence import require


@pytest.fixture
def setup_provider(tmp_path):
    now = [1000]
    p = Provider(tmp_path / "state.sqlite", lambda: now[0])
    principal = Principal("tenant", "domain", "conformance-client", "worker-base-001", "session-A", "workload")
    request = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())["operation_sequence"][0]["request"]
    grant = p.grant(principal, "admission", request)
    request["admission_fence"] = grant
    request["request_digest"] = request_digest(request)
    candidate = request["candidate_manifest"]
    options = {"capability_expires": 2000, "expected_manifest": candidate["manifest_digest"],
               "expected_policy": candidate["policy_digest"]}
    return p, principal, request, options, now


def denied(reason, fn):
    with pytest.raises(Denied) as exc:
        fn()
    assert exc.value.reason == reason


def test_admission_idempotency_and_fence(setup_provider):
    p, who, request, options, now = setup_provider
    job, cached = p.submit(who, request, **options)
    assert not cached
    again, cached = p.submit(who, request, **options)
    assert cached and again["id"] == job["id"]
    altered = copy.deepcopy(request)
    altered["limits"]["cpu_seconds"] += 1
    altered["request_digest"] = request_digest(altered)
    denied("changed_key_payload", lambda: p.submit(who, altered, **options))
    other = copy.deepcopy(request)
    other["idempotency_key"] = "other"
    other["request_digest"] = request_digest(other)
    denied("replayed_lease", lambda: p.submit(who, other, **options))
    now[0] = 4600
    denied("stale_lease_epoch", lambda: p.renew(who, job["id"], job["epoch"], job["token"]))


def test_atomic_capacity_and_restart(setup_provider):
    p, who, request, options, now = setup_provider
    other = copy.deepcopy(request)
    other["idempotency_key"] = "other"
    other["attempt_id"] = "other-attempt"
    other["admission_fence"] = p.grant(who, "other-grant", other)
    other["request_digest"] = request_digest(other)
    def submit(req):
        try:
            return p.submit(who, req, **options)[0]
        except Denied as e:
            return e.reason
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, (request, other)))
    assert results.count("capacity_unavailable") == 1
    job = next(x for x in results if isinstance(x, dict))
    p.transition(who, job["id"], job["epoch"], job["token"], "running")
    reopened = Provider(p.database, lambda: now[0])
    reopened.recover()
    assert reopened.status(who, job["id"]) == "effects_unknown"
    assert reopened.cancel(who, job["attempt"], {"lease_id": job["grant_id"], "lease_epoch": job["epoch"], "fencing_token": job["token"]}, job["id"]) == "effects_unknown"
    denied("invalid_transition", lambda: reopened.transition(who, job["id"], job["epoch"], job["token"], "completed"))


def test_cancel_before_submit_and_renewal(setup_provider):
    p, who, request, options, now = setup_provider
    p.cancel(who, request["attempt_id"], request["admission_fence"])
    denied("cancelled", lambda: p.submit(who, request, **options))
    request["attempt_id"] += "-new"
    request["admission_fence"] = p.grant(who, "admission", request)
    request["request_digest"] = request_digest(request)
    job, _ = p.submit(who, request, **options)
    epoch, token = p.renew(who, job["id"], job["epoch"], job["token"], 100)
    denied("stale_lease_epoch", lambda: p.transition(who, job["id"], job["epoch"], job["token"], "running"))
    now[0] += 100
    denied("stale_lease_epoch", lambda: p.transition(who, job["id"], epoch, token, "running"))


def test_session_artifact_isolation(setup_provider):
    p, who, request, options, now = setup_provider
    job, _ = p.submit(who, request, **options)
    data = b"private session data"
    artifact, token = p.write_artifact(who, job["id"], encode(data), len(data), sha(data))
    result = p.fetch_artifact(who, job["id"], artifact, token, 7)
    assert result["content_base64url"] == encode(data[:7]) and result["truncated"]
    assert result["content_digest"] == sha(data[:7]) and result["artifact_digest"] == sha(data)
    other = Principal(who.tenant, who.domain, who.client, who.worker, "session-B", who.scope)
    denied("cross_session_artifact_isolation", lambda: p.fetch_artifact(other, job["id"], artifact, token))
    now[0] += 3600
    denied("cross_session_artifact_isolation", lambda: p.fetch_artifact(who, job["id"], artifact, token))


def receipt_context(fields):
    return {k: fields[k] for k in ("operation", "profile", "candidate_manifest_digest",
                                  "lease_id", "fencing_token", "limits")}


def test_receipt_authentication():
    from canonical import RECEIPT_FIELDS
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
    key = Ed25519PrivateKey.generate()
    fields = {k: vector[k] for k in RECEIPT_FIELDS}
    receipt = sign_receipt(fields, key)
    who = Principal("tenant", "domain", "client", "worker", "session", "workload")
    policy = ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)
    trust = {fields["signature_key_id"]: policy}
    assert verify_receipt(receipt, trust, who, receipt["job_id"], receipt_context(fields))
    assert not verify_receipt({**receipt, "job_id": "tampered"}, trust, who, receipt["job_id"], receipt_context(fields))
    assert not verify_receipt(receipt, {}, who, receipt["job_id"], receipt_context(fields))
    from dataclasses import replace
    assert not verify_receipt(receipt, {fields["signature_key_id"]: replace(policy, revoked=True)}, who, receipt["job_id"], receipt_context(fields))


def test_receipt_context_invariant():
    key = Ed25519PrivateKey.generate()
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
    from canonical import RECEIPT_FIELDS
    fields = {k: vector[k] for k in RECEIPT_FIELDS}
    who = Principal("tenant", "domain", "client", "worker", "session", "workload")
    trust = {fields["signature_key_id"]: ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)}
    wrong = sign_receipt({**fields, "lease_id": "other-lease"}, key)
    require(not verify_receipt(wrong, trust, who, fields["job_id"], receipt_context(fields)), "EC_RECEIPT_CONTEXT")


def test_consumed_grant_replacement_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    p.submit(who, request, **options)
    try:
        p.grant(who, "admission", request)
    except Denied as exc:
        require(exc.reason == "replayed_lease", "EC_GRANT_REPLACEMENT")
    else:
        require(False, "EC_GRANT_REPLACEMENT")


def test_cancel_by_attempt_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    job, _ = p.submit(who, request, **options)
    p.transition(who, job["id"], job["epoch"], job["token"], "running")
    result = p.cancel(who, request["attempt_id"], request["admission_fence"])
    require(result == "effects_unknown" and p.status(who, job["id"]) == "effects_unknown", "EC_CANCEL_ATTEMPT")


def test_provider_identity_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    altered = {**request, "worker_id": "other"}
    altered["request_digest"] = request_digest(altered)
    try:
        p.submit(who, altered, **options)
    except Denied as e:
        require(e.reason == "unauthorized_request", "EC_PROVIDER_IDENTITY")
    else:
        require(False, "EC_PROVIDER_IDENTITY")


def test_provider_lease_invariant(setup_provider):
    p, who, request, options, now = setup_provider
    now[0] = 4600
    options["capability_expires"] = 5000
    try:
        p.submit(who, request, **options)
    except Denied as e:
        require(e.reason == "expired_lease", "EC_PROVIDER_EXPIRY")
    else:
        require(False, "EC_PROVIDER_EXPIRY")


def test_provider_receipt_invariant():
    key = Ed25519PrivateKey.generate()
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
    from canonical import RECEIPT_FIELDS
    fields = {k: vector[k] for k in RECEIPT_FIELDS}
    signed = sign_receipt(fields, key)
    who = Principal("tenant", "domain", "client", "worker", "session", "workload")
    trust = ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)
    require(not verify_receipt({**signed, "signature": encode(bytes(64))},
                               {fields["signature_key_id"]: trust}, who, signed["job_id"], receipt_context(fields)), "EC_PROVIDER_SIGNATURE")


def test_provider_session_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    job, _ = p.submit(who, request, **options)
    artifact, token = p.write_artifact(who, job["id"], encode(b"x"), 1, sha(b"x"))
    assert p.fetch_artifact(who, job["id"], artifact, token)["size_bytes"] == 1
    other = Principal(who.tenant, who.domain, who.client, who.worker, "session-B", who.scope)
    try:
        p.fetch_artifact(other, job["id"], artifact, token)
    except Denied as e:
        require(e.reason == "cross_session_artifact_isolation", "EC_PROVIDER_SESSION")
    else:
        require(False, "EC_PROVIDER_SESSION")


def test_restart_uses_declared_status_query():
    from scenarios import execute

    fixture = json.loads((ROOT / "schemas/ec1/fixtures/worker_restart_mid_job.json").read_text())
    step = fixture["operation_sequence"][0]
    assert execute(fixture) == step["expected_response"]
    query = step["request"]
    query["job_id"] = "another-job"
    query["request_digest"] = request_digest(query)
    assert execute(fixture) == {
        "status": "rejected", "failure_class": "unauthorized_request", "http_status": 403,
    }


def test_fixture_expected_outcomes_are_enforced():
    from scenarios import qualify_scenarios
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/expired_lease.json").read_text())
    fixture["operation_sequence"][0]["expected_response"]["status"] = "accepted"
    with pytest.raises(ValueError, match="behavioral outcome mismatch"):
        qualify_scenarios([fixture])


def test_fixture_outcome_invariant():
    from scenarios import qualify_scenarios
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/expired_lease.json").read_text())
    fixture["operation_sequence"][0]["expected_response"]["status"] = "accepted"
    try:
        qualify_scenarios([fixture])
    except ValueError:
        return
    require(False, "EC_BEHAVIORAL_OUTCOME")


def test_provider_cancel_fence_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    fence = {**request["admission_fence"], "lease_epoch": 0}
    try:
        p.cancel(who, request["attempt_id"], fence)
    except Denied as e:
        require(e.reason == "stale_lease_epoch", "EC_PROVIDER_CANCEL_FENCE")
    else:
        require(False, "EC_PROVIDER_CANCEL_FENCE")


def test_provider_idempotency_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    p.submit(who, request, **options)
    request["limits"]["cpu_seconds"] += 1
    request["request_digest"] = request_digest(request)
    try:
        p.submit(who, request, **options)
    except Denied as e:
        require(e.reason == "changed_key_payload", "EC_PROVIDER_IDEMPOTENCY")
    else:
        require(False, "EC_PROVIDER_IDEMPOTENCY")


def test_provider_artifact_integrity_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    job, _ = p.submit(who, request, **options)
    try:
        p.write_artifact(who, job["id"], encode(b"x"), 1, sha(b"y"))
    except Denied as e:
        require(e.reason == "invalid_artifact", "EC_PROVIDER_ARTIFACT")
    else:
        require(False, "EC_PROVIDER_ARTIFACT")

def test_receipt_verification_clock_invariant():
    from datetime import datetime, timedelta
    from canonical import RECEIPT_FIELDS
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
    fields = {k: vector[k] for k in RECEIPT_FIELDS}
    key = Ed25519PrivateKey.generate()
    who = Principal("tenant", "domain", "client", "worker", "session", "workload")
    trust = {fields["signature_key_id"]: ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)}
    receipt = sign_receipt(fields, key)
    issued = datetime.fromisoformat(fields["issued_at"].replace("Z", "+00:00"))
    require(verify_receipt(receipt, trust, who, fields["job_id"], receipt_context(fields),
                           verification_time=issued - timedelta(seconds=300))
            and not verify_receipt(receipt, trust, who, fields["job_id"], receipt_context(fields),
                                   verification_time=issued - timedelta(seconds=301))
            and verify_receipt(receipt, trust, who, fields["job_id"], receipt_context(fields),
                               verification_time=issued + timedelta(days=30)), "EC_RECEIPT_CLOCK")
    wrong = sign_receipt({**fields, "job_id": "other-job"}, key)
    require(not verify_receipt(wrong, trust, who, fields["job_id"], receipt_context(fields),
                               verification_time=issued), "EC_RECEIPT_JOB")


def test_provider_version_precedence_invariant(setup_provider):
    p, who, request, options, now = setup_provider
    request["protocol_version"] = "2.0.0"
    try:
        p.submit(who, request, **options)
    except Denied as exc:
        require((exc.reason, exc.status) == ("incompatible_version", 400), "EC_VERSION_PRECEDENCE")
    else:
        require(False, "EC_VERSION_PRECEDENCE")


@pytest.mark.parametrize("name,field", [
    (name, field)
    for name in ("protocol-envelope", "submit-job", "query-status", "cancel-job",
                 "discover-capabilities", "responses", "event", "artifact-fetch", "artifact-write",
                 "receipt-verify")
    for field in (("worker_id",) if name in ("event", "responses") else ("worker_id", "client_id"))
])
def test_identity_bound_invariant(name, field):
    from jsonschema import Draft202012Validator
    from tools.ec1.qualify import schema
    doc = schema("artifact-receipt") if name.startswith("artifact-") or name == "receipt-verify" else schema(name)
    if name in ("artifact-fetch", "artifact-write", "receipt-verify"):
        key = {"artifact-fetch": "fetch_artifact", "artifact-write": "write_artifact",
               "receipt-verify": "verify_receipt"}[name]
        doc = doc["$defs"][key]
    elif name == "responses":
        doc = doc["definitions"]["base_response"]
    validator = Draft202012Validator(doc["properties"][field])
    require(validator.is_valid("x" * 256) and not validator.is_valid("x" * 257), "EC_IDENTITY_BOUND")


@pytest.mark.parametrize("name,field", [
    (name, field)
    for name in ("protocol-envelope", "submit-job", "query-status", "cancel-job",
                 "discover-capabilities", "responses", "event", "artifact-receipt")
    for field in ("tenant_id", "trust_domain", "session_id", "job_id", "lease_id", "fencing_token",
                  "receipt_id", "signature_key_id", "event_id", "message_id", "invocation_id", "correlation_id")
    if field in (ROOT / "schemas/ec1" / (name + ".schema.json")).read_text()
])
def test_additional_identity_bounds_invariant(name, field):
    from jsonschema import Draft202012Validator
    from tools.ec1.qualify import schema
    def definitions(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key == field and isinstance(child, dict) and child.get("type") == "string":
                    yield child
                yield from definitions(child)
        elif isinstance(value, list):
            for child in value:
                yield from definitions(child)
    fields = list(definitions(schema(name)))
    limit = 128 if field in ("job_id", "lease_id", "fencing_token") else 256
    require(bool(fields) and all(x.get("maxLength") == limit and
                                not Draft202012Validator(x).is_valid("x" * (limit + 1))
                                for x in fields), "EC_ADDITIONAL_IDENTITY_BOUND")


def test_provider_common_header_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    request["message_id"] = "invalid message id"
    request["request_digest"] = request_digest(request)
    try:
        p.submit(who, request, **options)
    except Denied as exc:
        require(exc.reason == "invalid_request", "EC_PROVIDER_HEADER")
    else:
        require(False, "EC_PROVIDER_HEADER")


@pytest.mark.parametrize("field", ["tenant_id", "trust_domain"])
def test_provider_identity_admission_invariant(setup_provider, field):
    from dataclasses import replace
    p, who, request, options, _ = setup_provider
    identity = "x" * 257
    who = replace(who, **({"tenant": identity} if field == "tenant_id" else {"domain": identity}))
    request[field] = identity
    request["request_digest"] = request_digest(request)
    try:
        p.submit(who, request, **options)
    except Denied as exc:
        require(exc.reason == "invalid_request", "EC_PROVIDER_IDENTITY_ADMISSION")
    else:
        require(False, "EC_PROVIDER_IDENTITY_ADMISSION")


def test_retry_new_message_metadata_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    first, _ = p.submit(who, request, **options)
    retry = copy.deepcopy(request)
    retry["message_id"] = "new-message"
    retry["timestamp"] = "2026-12-27T12:00:01Z"
    retry["invocation_id"] = "new-invocation"
    retry["correlation_id"] = "new-correlation"
    retry["request_digest"] = request_digest(retry)
    try:
        second, cached = p.submit(who, retry, **options)
    except Denied:
        require(False, "EC_RETRY_METADATA")
    require(cached and second["id"] == first["id"], "EC_RETRY_METADATA")


def test_status_by_client_attempt_invariant(setup_provider):
    p, who, request, options, now = setup_provider
    job, _ = p.submit(who, request, **options)
    p.transition(who, job["id"], job["epoch"], job["token"], "running")
    p.recover()
    query = json.loads((ROOT / "schemas/ec1/fixtures/lost_submit_reply.json").read_text())["operation_sequence"][0]["follow_up"]["request"]
    query.update(attempt_id=request["attempt_id"], endpoint_id=request["endpoint_id"])
    query["request_digest"] = request_digest(query)
    require(hasattr(p, "query_status"), "EC_STATUS_CLIENT_ATTEMPT")
    try:
        result = p.query_status(who, query)
    except Denied:
        result = None
    require(result == "effects_unknown", "EC_STATUS_CLIENT_ATTEMPT")


def test_status_identity_invariant(setup_provider):
    p, who, request, options, now = setup_provider
    job, _ = p.submit(who, request, **options)
    query = json.loads((ROOT / "schemas/ec1/fixtures/lost_submit_reply.json").read_text())["operation_sequence"][0]["follow_up"]["request"]
    query.update(attempt_id=request["attempt_id"], endpoint_id=request["endpoint_id"])
    def call(principal, **changes):
        q = {**query, **changes}
        q["request_digest"] = request_digest(q)
        return p.query_status(principal, q)
    require(hasattr(p, "query_status"), "EC_STATUS_IDENTITY")
    require(call(who, job_id=job["id"]) == "admitted", "EC_STATUS_IDENTITY")
    for changes in ({"endpoint_id": "other"}, {"attempt_id": "other"}, {"job_id": "other"}):
        try:
            call(who, **changes)
        except Denied:
            pass
        else:
            require(False, "EC_STATUS_IDENTITY")
    other = Principal(who.tenant, who.domain, who.client, who.worker, "other-session", who.scope)
    try:
        call(other)
    except Denied:
        pass
    else:
        require(False, "EC_STATUS_IDENTITY")


@pytest.mark.parametrize("boundary", ["owner", "endpoint", "attempt", "job"])
def test_status_lookup_boundary_invariant(setup_provider, boundary):
    p, who, request, options, now = setup_provider
    job, _ = p.submit(who, request, **options)
    query = json.loads((ROOT / "schemas/ec1/fixtures/lost_submit_reply.json").read_text())["operation_sequence"][0]["follow_up"]["request"]
    query.update(attempt_id=request["attempt_id"], endpoint_id=request["endpoint_id"])
    principal = who
    if boundary == "owner":
        principal = Principal(who.tenant, who.domain, who.client, who.worker, "other-session", who.scope)
    elif boundary == "endpoint":
        query["endpoint_id"] = "other"
    elif boundary == "attempt":
        query["attempt_id"] = "other"
    else:
        query["job_id"] = "other"
    query["request_digest"] = request_digest(query)
    try:
        p.query_status(principal, query)
    except Denied:
        return
    require(False, "EC_STATUS_" + boundary.upper())


def test_unknown_attempt_cannot_be_resubmitted_invariant(setup_provider):
    p, who, request, options, _ = setup_provider
    job, _ = p.submit(who, request, **options)
    p.transition(who, job["id"], job["epoch"], job["token"], "running")
    p.recover()
    changed = copy.deepcopy(request)
    changed["idempotency_key"] += "-new"
    changed["admission_fence"] = p.grant(who, "replacement-grant", changed)
    changed["request_digest"] = request_digest(changed)
    p.capacity = 2
    try:
        p.submit(who, changed, **options)
    except Denied as exc:
        require(exc.reason == "attempt_already_used", "EC_UNRECONCILED_ATTEMPT")
    else:
        require(False, "EC_UNRECONCILED_ATTEMPT")


@pytest.mark.parametrize("terminal", ["completed", "failed"])
def test_cancel_preserves_terminal_outcome_invariant(setup_provider, terminal):
    p, who, request, options, _ = setup_provider
    job, _ = p.submit(who, request, **options)
    p.transition(who, job["id"], job["epoch"], job["token"], "running")
    p.transition(who, job["id"], job["epoch"], job["token"], terminal)
    outcome = p.cancel(who, request["attempt_id"], request["admission_fence"], job["id"])
    require(outcome == terminal, "EC_CANCEL_TERMINAL_OUTCOME")
