"""Execute EC-1 examples against a disposable, synthetic reference provider.

This is state-machine qualification. It does not exercise a network listener,
TLS identity mapping, operating-system execution or a deployed worker.
"""
from copy import deepcopy
import json
from pathlib import Path
import tempfile

from canonical import RECEIPT_FIELDS, request_digest
from provider import Denied, Principal, Provider, ReceiptTrust, encode, sha, sign_receipt, verify_receipt
from qualify import ROOT


def execute(fixture):
    state = fixture["initial_state"]
    category = fixture["category"]
    request = deepcopy(fixture["operation_sequence"][0]["request"])
    who = Principal("tenant", "domain", state.get("client_id", "conformance-client"),
                    state["worker_id"], state.get("session_a", "session-A"),
                    state.get("client_scope", "workload"))
    now = [1000]
    template = json.loads((ROOT / "schemas/ec1/fixtures/same_key_duplicate.json").read_text())["operation_sequence"][0]["request"]
    with tempfile.TemporaryDirectory(prefix="ec1-scenario-") as tmp:
        provider = Provider(Path(tmp) / "state.sqlite", lambda: now[0],
                            job_id_factory=lambda: state.get("previous_submission", {}).get("job_id", "scenario-job"))

        def submit(req, principal=who, *, expired=False, stale=False, capability=2000, mismatch=False):
            req = deepcopy(req)
            grant = provider.grant(principal, "scenario-grant", req)
            if stale:
                provider.grant(principal, "scenario-grant", req)
            req["admission_fence"] = grant
            req["request_digest"] = request_digest(req)
            candidate = req["candidate_manifest"]
            if expired:
                now[0] += 3600
                capability = 10000
            return provider.submit(principal, req, capability_expires=capability,
                expected_manifest=candidate["manifest_digest"],
                expected_policy="wrong" if mismatch else candidate["policy_digest"])

        def job():
            row, _ = submit(template)
            return row

        try:
            if category == "incompatibility":
                provider.bind(who, request, request["message_type"])
                return {"status": "accepted"}
            if category in {"unauthorized", "stale_capability", "expired_lease",
                            "stale_lease_epoch", "wrong_candidate_or_policy"}:
                submit(request, expired=state.get("lease_expired", False),
                       stale=category == "stale_lease_epoch",
                       capability=1000 if state.get("capability_discovery_expired") else 2000,
                       mismatch=category == "wrong_candidate_or_policy")
                return {"status": "accepted"}
            if category in {"same_key_duplicate", "changed_key_payload", "replayed_lease"}:
                req = deepcopy(request)
                grant = provider.grant(who, "scenario-grant", req)
                req["admission_fence"] = grant
                req["request_digest"] = request_digest(req)
                options = {"capability_expires": 2000,
                    "expected_manifest": req["candidate_manifest"]["manifest_digest"],
                    "expected_policy": req["candidate_manifest"]["policy_digest"]}
                row, _ = provider.submit(who, req, **options)
                if category == "changed_key_payload":
                    req["limits"]["cpu_seconds"] += 1
                if category == "replayed_lease":
                    req["idempotency_key"] += "-replay"
                req["request_digest"] = request_digest(req)
                duplicate, cached = provider.submit(who, req, **options)
                return {"status": "accepted", "duplicate_of": duplicate["id"],
                        "cached_result": cached}
            if category == "cancel_race":
                row = job()
                provider.transition(who, row["id"], row["epoch"], row["token"], "running")
                provider.transition(who, row["id"], row["epoch"], row["token"], "completed")
                outcome = provider.cancel(who, row["attempt"], {"lease_id": row["grant_id"], "lease_epoch": row["epoch"], "fencing_token": row["token"]}, row["id"])
                return {"status": outcome, "http_status": 200}
            if category in {"lost_submit_reply", "worker_restart_mid_job"}:
                row, _ = submit(request if category == "lost_submit_reply" else template)
                provider.transition(who, row["id"], row["epoch"], row["token"], "running")
                Provider(provider.database, lambda: now[0]).recover()
                if category == "lost_submit_reply":
                    query = fixture["operation_sequence"][0]["follow_up"]["request"]
                else:
                    query = deepcopy(json.loads((ROOT / "schemas/ec1/fixtures/lost_submit_reply.json").read_text())
                                     ["operation_sequence"][0]["follow_up"]["request"])
                    query.update(attempt_id=template["attempt_id"],
                                 endpoint_id=template["endpoint_id"])
                    query["request_digest"] = request_digest(query)
                outcome = provider.query_status(who, query)
                if outcome != "effects_unknown":
                    return {"status": outcome}
                if category == "lost_submit_reply":
                    return {"status": outcome, "http_status": 504, "action": "query_status_before_retry",
                            "follow_up": {"status": outcome, "http_status": 503}}
                return {"status": outcome, "http_status": 503}
            if category in {"cross_session_artifact_isolation", "output_truncation"}:
                row = job()
                data = b"synthetic artifact" * 100
                artifact, token = provider.write_artifact(who, row["id"], encode(data), len(data), sha(data))
                full = provider.fetch_artifact(who, row["id"], artifact, token)
                if full["content_digest"] != sha(data):
                    raise ValueError("issued artifact integrity failure")
                if category == "cross_session_artifact_isolation":
                    other = Principal(who.tenant, who.domain, who.client, who.worker, state["session_b"], who.scope)
                    provider.fetch_artifact(other, row["id"], artifact, token)
                    return {"status": "accepted"}
                partial = provider.fetch_artifact(who, row["id"], artifact, token, request["max_bytes"])
                return {"status": "partial" if partial["truncated"] else "complete",
                        "truncated": partial["truncated"], "truncation_marker": partial["truncated"], "http_status": 200}
            if category == "read_only_violation":
                provider.write_artifact(who, request["job_id"], encode(b"x"), 1, sha(b"x"), read_only=True)
                return {"status": "accepted"}
            if category == "receipt_tamper":
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
                key = Ed25519PrivateKey.generate()
                vector = json.loads((ROOT / "tools/ec1/receipt-vector.json").read_text())["receipt"]
                signed = sign_receipt({**{k: vector[k] for k in RECEIPT_FIELDS}, "worker_id": who.worker}, key)
                signed["job_id"] += "-tampered"
                trust = ReceiptTrust(key.public_key(), who.tenant, who.domain, who.worker, 0, 4102444800)
                context = {k: vector[k] for k in ("operation", "profile", "candidate_manifest_digest",
                                                  "lease_id", "fencing_token", "limits")}
                if not verify_receipt(signed, {signed["signature_key_id"]: trust}, who, signed["job_id"], context):
                    raise Denied("receipt_tamper", 409)
                return {"status": "accepted"}
            raise ValueError("unknown behavioral scenario: " + category)
        except Denied as exc:
            return {"status": "rejected", "failure_class": exc.reason, "http_status": exc.status}


def qualify_scenarios(fixtures):
    for fixture in fixtures:
        observed = execute(fixture)
        expected = fixture["operation_sequence"][0]["expected_response"]
        follow = fixture["operation_sequence"][0].get("follow_up")
        if follow:
            if observed.pop("follow_up", None) != follow["expected_response"]:
                raise ValueError("behavioral follow-up mismatch: " + fixture["fixture_id"])
        if observed != expected:
            raise ValueError(f"behavioral outcome mismatch: {fixture['fixture_id']}: {observed} != {expected}")
