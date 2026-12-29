"""Offline specification checks. No provider runtime is exercised."""
import hashlib
import json
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from canonical import canonical, digest, receipt_preimage
from qualify import MAP, qualify, schema, validate_request
from rules import lease_current, idempotency_result, cancellation_result, retry_after_missing_history


def test_contract_fixtures():
    assert qualify() >= 16


def test_canonical_order_and_escaping():
    assert canonical({"\ue000": 1, "😀": 2, "/": "/"}) == '{"/":"/","😀":2,"\ue000":1}'.encode()
    for value in [float("nan"), 1.5, 9007199254740992, "\ud800"]:
        with pytest.raises((ValueError, UnicodeError)):
            canonical(value)


def test_digest_and_receipt_coverage():
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())
    r = vector["receipt"]
    original = receipt_preimage(r)
    assert "sha256:" + hashlib.sha256(original).hexdigest() == r["digest"]
    for key in ("limits", "observed_at", "issued_at", "fencing_token", "signature_key_id"):
        altered = {**r, key: None}
        assert receipt_preimage(altered) != original
    assert digest({"x": 1}) != digest({"x": 2})


def test_schema_security_and_mapping():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    assert not validate_request("submit_job", request)
    assert validate_request("query_status", request)
    assert validate_request("submit_job", {**request, "unexpected_authority": True})
    for key in ("request_digest", "limits", "candidate_manifest"):
        assert validate_request("submit_job", {k: v for k, v in request.items() if k != key})
    assert validate_request("submit_job", {**request, "limits": {**request["limits"], "max_pids": 0}})


def test_mandatory_operations():
    assert set(MAP) == {"discover_capabilities", "submit_job", "query_status", "cancel_job",
                        "fetch_artifact", "write_artifact", "verify_receipt"}
    required = {"incompatibility", "unauthorized", "stale_capability", "expired_lease",
                "replayed_lease", "stale_lease_epoch", "same_key_duplicate", "changed_key_payload", "lost_submit_reply",
                "worker_restart_mid_job", "cancel_race", "output_truncation", "receipt_tamper",
                "wrong_candidate_or_policy", "read_only_violation", "cross_session_artifact_isolation"}
    found = {json.loads(p.read_text())["category"] for p in (ROOT / "schemas/ec1/fixtures").glob("*.json")}
    assert found == required


def test_lease_boundary():
    assert lease_current(9, 10, 2, 2)
    assert not lease_current(10, 10, 2, 2)
    assert not lease_current(9, 10, 1, 2)
    assert not lease_current(9, 10, 2, 2, consumed=True)


def test_idempotency_and_cancellation():
    assert idempotency_result(None, "a") == "new"
    assert idempotency_result("a", "a") == "cached"
    assert idempotency_result("a", "b") == "conflict"
    assert cancellation_result("completed", True) == "completed"
    assert cancellation_result("running", True) == "cancelled"
    assert cancellation_result("running", False) == "effects_unknown"
    assert retry_after_missing_history() == "effects_unknown"


from scripts.invariant_evidence import require


def test_sort_invariant():
    require(canonical({"\ue000": 1, "😀": 2}) == '{"😀":2,"\ue000":1}'.encode(), "EC_CANON_SORT")


def test_digest_invariant():
    require(digest({}) == "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a", "EC_DIGEST")


def test_required_security_invariant():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    require(bool(validate_request("submit_job", {k: v for k, v in request.items() if k != "limits"})),
            "EC_REQUIRED_LIMITS")


def test_unknown_security_invariant():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    require(bool(validate_request("submit_job", {**request, "unrecognized_authority": True})),
            "EC_UNKNOWN_FIELD")


def test_constraint_invariant():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    request["limits"]["max_pids"] = 0
    require(bool(validate_request("submit_job", request)), "EC_LIMIT_BOUND")


def test_mapping_invariant():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    require(not validate_request("submit_job", request) and bool(validate_request("query_status", request)),
            "EC_MAPPING")


def test_envelope_mapping_invariant():
    require(set(schema("protocol-envelope")["properties"]["message_type"]["enum"]) == set(MAP),
            "EC_ENVELOPE_MAPPING")


def test_scenarios_invariant():
    categories = {json.loads(p.read_text())["category"] for p in (ROOT / "schemas/ec1/fixtures").glob("*.json")}
    require("replayed_lease" in categories, "EC_REPLAY_SCENARIO")


def test_lease_invariant():
    require(not lease_current(10, 10, 2, 2), "EC_LEASE_FENCE")


def test_consumed_lease_invariant():
    require(not lease_current(9, 10, 2, 2, consumed=True), "EC_LEASE_CONSUMED")


def test_idempotency_invariant():
    require(idempotency_result("a", "b") == "conflict", "EC_IDEMPOTENCY")


def test_cancel_invariant():
    require(cancellation_result("completed", True) == "completed" and
            cancellation_result("running", False) == "effects_unknown", "EC_CANCEL_ORDER")


def test_unknown_effects_invariant():
    require(retry_after_missing_history() == "effects_unknown", "EC_UNKNOWN_EFFECTS")


def test_cancellation_fence_invariant():
    from rules import attempt_transition
    identity = ("operation", "attempt", "endpoint", "lease", 1)
    stale = ("operation", "attempt", "endpoint", "lease", 0)
    require(attempt_transition("pending", identity, identity, "cancel") == "cancelled"
            and attempt_transition("cancelled", identity, identity, "admit") == "cancelled"
            and attempt_transition("pending", identity, stale, "cancel") == "rejected",
            "EC_CANCEL_FENCE")


def test_event_chain_invariant():
    from rules import event_chain_current
    from canonical import event_digest
    first = {"sequence": 0, "payload": {"a": 1}}
    previous = event_digest(first)
    require(event_chain_current(first, 0, None)
            and event_chain_current({"sequence": 1, "previous_digest": previous}, 1, previous)
            and event_digest({**first, "digest": "ignored", "cursor": "ignored"}) == previous
            and not event_chain_current({"sequence": 1, "previous_digest": "wrong"}, 1, previous)
            and not event_chain_current({"sequence": 2, "previous_digest": previous}, 1, previous)
            and event_digest({**first, "payload": {"a": 2}}) != previous,
            "EC_EVENT_CHAIN")


def test_artifact_integrity_invariant():
    from rules import artifact_current
    data = b"artifact"
    checksum = hashlib.sha256(data).hexdigest()
    require(artifact_current("s", "s", "j", "j", data, len(data), checksum)
            and not artifact_current("other", "s", "j", "j", data, len(data), checksum)
            and not artifact_current("s", "s", "other", "j", data, len(data), checksum)
            and not artifact_current("s", "s", "j", "j", b"Artifact", len(data), checksum)
            and not artifact_current("s", "s", "j", "j", data, len(data) + 1, checksum),
            "EC_ARTIFACT_INTEGRITY")


def test_stale_epoch_invariant():
    require(not lease_current(9, 10, 1, 2), "EC_STALE_EPOCH")


def test_artifact_token_invariant():
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/output_truncation.json").read_text())
    request = fixture["operation_sequence"][0]["request"]
    require(not validate_request("fetch_artifact", request)
            and bool(validate_request("fetch_artifact", {k: v for k, v in request.items() if k != "transfer_token"})),
            "EC_ARTIFACT_TOKEN")
