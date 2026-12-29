"""Adversarial regression probes for review findings."""
import json
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from canonical import RECEIPT_FIELDS, receipt_preimage
from provider import Principal, ReceiptTrust, sign_receipt, verify_receipt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from scripts.invariant_evidence import require


@pytest.mark.parametrize("kind", ["submit", "status", "cancel", "error"])
def test_response_closure_invariant(kind):
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    base = {"protocol_version": "1.0.0", "message_type": {"submit": "submit_job_response", "status": "query_status_response",
            "cancel": "cancel_job_response", "error": "error_response"}[kind], "message_id": "m",
            "timestamp": "2026-12-27T12:00:00Z", "request_digest": "sha256:" + "0" * 64,
            "status": "completed", "job_id": "job", "failure_class": "denied"}
    if kind != "error":
        del base["failure_class"]
    else:
        del base["job_id"]
    definition = {"$ref": "#/definitions/" + kind + "_response", "definitions": schema["definitions"]}
    validator = Draft202012Validator(definition)
    require(validator.is_valid(base), "EC_RESPONSE_VALID")
    require(not validator.is_valid({**base, "unexpected_authority": True}), "EC_RESPONSE_CLOSURE")
    require(not Draft202012Validator(schema).is_valid(None), "EC_RESPONSE_ROOT")


def test_signed_worker_identity_invariant():
    vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
    require("worker_id" in RECEIPT_FIELDS and "worker_id" in vector, "EC_RECEIPT_WORKER")
    key = Ed25519PrivateKey.generate()
    fields = {k: vector[k] for k in RECEIPT_FIELDS}
    who = Principal("tenant", "domain", "client", fields["worker_id"], "session", "workload")
    trust = {fields["signature_key_id"]: ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)}
    context = {k: fields[k] for k in ("operation", "profile", "candidate_manifest_digest", "lease_id", "fencing_token", "limits")}
    signed = sign_receipt(fields, key)
    require(verify_receipt(signed, trust, who, fields["job_id"], context), "EC_RECEIPT_WORKER")
    wrong = sign_receipt({**fields, "worker_id": "other-worker"}, key)
    require(not verify_receipt(wrong, trust, who, fields["job_id"], context), "EC_RECEIPT_WORKER")
    require(receipt_preimage(wrong) != receipt_preimage(signed), "EC_RECEIPT_WORKER")


def test_cancel_fixture_response_invariant():
    from scenarios import execute
    fixture = json.loads((ROOT / "schemas/ec1/fixtures/cancel_race.json").read_text())
    expected = fixture["operation_sequence"][0]["expected_response"]
    try:
        observed = execute(fixture)
    except ValueError:
        require(False, "EC_CANCEL_RESPONSE")
    require("outcome" not in expected and "outcome" not in observed and observed == expected,
            "EC_CANCEL_RESPONSE")



@pytest.mark.parametrize("kind,wire_type", [
    ("submit", "submit_job_response"), ("status", "query_status_response"),
    ("cancel", "cancel_job_response"), ("error", "error_response")])
def test_response_dispatch_invariant(kind, wire_type):
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    response = {"protocol_version": "1.0.0", "message_type": wire_type, "message_id": "m",
                "timestamp": "2026-12-27T12:00:00Z", "request_digest": "sha256:" + "0" * 64,
                "status": "completed"}
    response.update({"failure_class": "denied"} if kind == "error" else {"job_id": "job"})
    validator = Draft202012Validator(schema)
    require(validator.is_valid(response), "EC_RESPONSE_DISPATCH")
    require(not validator.is_valid({**response, "message_type": "bogus"}), "EC_RESPONSE_DISPATCH")
    definition = Draft202012Validator({"$ref": "#/definitions/" + kind + "_response",
                                       "definitions": schema["definitions"]})
    require(not definition.is_valid({**response, "message_type": "bogus"}), "EC_RESPONSE_DISPATCH")
    if kind != "error":
        del response["job_id"]
        require(not validator.is_valid(response), "EC_RESPONSE_DISPATCH")
        if kind in ("status", "cancel"):
            require(validator.is_valid({**response, "attempt_id": "attempt"}), "EC_RESPONSE_DISPATCH")


@pytest.mark.parametrize("side", ["request", "response"])
@pytest.mark.parametrize("field", ["artifact_id", "transfer_token"])
def test_artifact_reference_bounds_invariant(side, field):
    limit = {"artifact_id": 256, "transfer_token": 4096}[field]
    name = "artifact-receipt" if side == "request" else "responses"
    schema = json.loads((ROOT / f"schemas/ec1/{name}.schema.json").read_text())
    definition = (schema["$defs"]["fetch_artifact"] if side == "request"
                  else schema["definitions"]["artifact"])
    validator = Draft202012Validator(definition["properties"][field])
    require(validator.is_valid("x") and validator.is_valid("x" * limit)
            and not validator.is_valid("") and not validator.is_valid("x" * (limit + 1)),
            "EC_ARTIFACT_REFERENCE_BOUND")
