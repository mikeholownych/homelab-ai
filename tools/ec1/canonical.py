"""EC-1 RFC 8785 subset: Unicode scalar strings and safe integer numbers."""
import hashlib
import json
import math


def canonical(value):
    def encode(v):
        if v is None or type(v) is bool:
            return json.dumps(v)
        if type(v) is float:
            if not math.isfinite(v) or not v.is_integer():
                raise ValueError("nonintegral or nonfinite number")
            v = int(v)
        if type(v) is int:
            if abs(v) > 9007199254740991:
                raise ValueError("integer outside interoperable range")
            return str(v)
        if type(v) is str:
            v.encode("utf-8", errors="strict")
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if type(v) is list:
            return "[" + ",".join(map(encode, v)) + "]"
        if type(v) is dict:
            if any(type(k) is not str for k in v):
                raise ValueError("object keys must be strings")
            keys = sorted(v, key=lambda k: k.encode("utf-16-be", errors="strict"))
            return "{" + ",".join(encode(k) + ":" + encode(v[k]) for k in keys) + "}"
        raise ValueError("unsupported EC-1 JSON value")
    return encode(value).encode("utf-8")


def digest(value):
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def request_digest(request):
    return digest({k: v for k, v in request.items()
                   if k not in {"request_digest", "invocation_id", "correlation_id"}})


RECEIPT_FIELDS = frozenset({
    "receipt_id", "job_id", "worker_id", "protocol_version", "operation", "profile",
    "exit_code", "started_at", "completed_at", "output_digest",
    "candidate_manifest_digest", "lease_id", "fencing_token", "limits",
    "observed_at", "issued_at", "signature_algorithm", "signature_key_id",
})


def receipt_preimage(receipt):
    return canonical({key: receipt[key] for key in RECEIPT_FIELDS})


def manifest_digest(manifest):
    return digest({k: v for k, v in manifest.items() if k != "manifest_digest"})


def content_digest(request):
    fields = {"worker_id", "client_id", "client_scope", "tenant_id", "trust_domain",
              "operation", "profile", "attempt_id", "endpoint_id", "admission_fence",
              "candidate_manifest", "limits", "read_only", "lease_duration_seconds"}
    return digest({k: v for k, v in request.items() if k in fields})


def event_digest(event):
    """Bind all event content except its digest and transport cursor."""
    return digest({key: value for key, value in event.items() if key not in {"digest", "cursor"}})
