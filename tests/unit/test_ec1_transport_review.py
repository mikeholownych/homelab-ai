"""Regression tests for the offline HTTP adapter and wire response contract."""
import hashlib
import json
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/ec1"))
from transport import decode_request, response_envelope
from provider import Denied
from canonical import request_digest
from scripts.invariant_evidence import require


def test_exact_transport_numbers_invariant():
    require(decode_request(b'{"n":6e1}') == {"n": 60}, "EC_TRANSPORT_NUMBERS")
    for token in (b"60.000000000000001", b"0e257", b"0" * 257):
        try:
            decode_request(b'{"n":' + token + b'}')
        except Denied:
            continue
        require(False, "EC_TRANSPORT_NUMBERS")


def test_transport_envelopes_invariant():
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    validator = Draft202012Validator(schema)
    req = {"request_digest": "sha256:" + "1" * 64, "message_id": "request-1"}
    for status, payload in ((200, response_envelope(req, b"", 200, {"id": "job", "state": "admitted"}, True)),
                            (403, response_envelope(req, b"", 403, failure="unauthorized_request")),
                            (400, response_envelope(None, b"{", 400, failure="invalid_request"))):
        require(validator.is_valid(payload), "EC_TRANSPORT_ENVELOPE")
        require(payload["http_status"] == status, "EC_TRANSPORT_ENVELOPE")
        require(payload["request_digest"] == (req["request_digest"] if status != 400 else
                "sha256:" + hashlib.sha256(b"{").hexdigest()), "EC_TRANSPORT_ENVELOPE")
        if status == 200:
            require(payload["status"] == "accepted" and payload["cached_result"] is True
                    and "state" not in payload and "cached" not in payload, "EC_TRANSPORT_ENVELOPE")


def test_discovery_response_invariant():
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    payload = {"protocol_version": "1.0.0", "message_type": "discover_capabilities_response",
               "message_id": "m", "timestamp": "2026-12-27T12:00:00Z",
               "request_digest": "sha256:" + "0" * 64, "status": "completed",
               "worker_id": "worker", "profiles": ["qualification"], "expires_at": "2026-12-27T13:00:00Z"}
    validator = Draft202012Validator(schema)
    require(validator.is_valid(payload), "EC_DISCOVERY_RESPONSE")
    require(not validator.is_valid({**payload, "admission_fence": "authority"}), "EC_DISCOVERY_RESPONSE")


def test_post_handler_emits_valid_responses_invariant():
    from email.message import Message
    from io import BytesIO
    import hashlib
    from transport import handler_for
    from provider import Denied
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    validator = Draft202012Validator(schema)
    cert = b"test certificate"
    class Connection:
        def getpeercert(self, binary_form=False):
            return cert
        def settimeout(self, timeout):
            pass
    class Provider:
        def submit(self, principal, request, **context):
            if request.get("reject"):
                raise Denied("unauthorized_request", 403)
            return {"id": "job", "state": "admitted"}, False
    handler = handler_for(Provider(), {hashlib.sha256(cert).hexdigest(): "principal"}, {})
    for rejected in (False, True):
        body = json.dumps({"request_digest": "sha256:" + "1" * 64, "reject": rejected}).encode()
        obj = handler.__new__(handler)
        obj.connection, obj.path, obj.rfile, obj.wfile = Connection(), "/ec1/submit_job", BytesIO(body), BytesIO()
        obj.headers = Message()
        obj.headers["Content-Type"] = "application/json"
        obj.headers["Content-Length"] = str(len(body))
        statuses = []
        obj.send_response = statuses.append
        obj.send_header = lambda *args: None
        obj.end_headers = lambda: None
        obj.do_POST()
        payload = json.loads(obj.wfile.getvalue())
        require(statuses == [403 if rejected else 200] and validator.is_valid(payload)
                and payload["request_digest"] == "sha256:" + "1" * 64, "EC_POST_RESPONSE")


def test_qualifier_load_preserves_numeric_tokens_invariant(tmp_path):
    from qualify import load
    path = tmp_path / "fixture.json"
    path.write_text('{"n":100.0000000000000001}')
    try:
        load(path)
    except ValueError:
        pass
    else:
        require(False, "EC_QUALIFIER_NUMBERS")
    path.write_text('{"n":1e2}')
    require(load(path) == {"n": 100}, "EC_QUALIFIER_NUMBERS")


@pytest.mark.parametrize("field,value", [("lease_id", "lease"), ("lease_epoch", 1), ("fencing_token", "token")])
def test_discovery_no_grant_invariant(field, value):
    schema = json.loads((ROOT / "schemas/ec1/responses.schema.json").read_text())
    payload = {"protocol_version": "1.0.0", "message_type": "discover_capabilities_response",
               "message_id": "m", "timestamp": "2026-12-27T12:00:00Z",
               "request_digest": "sha256:" + "0" * 64, "status": "completed",
               "worker_id": "worker", "profiles": ["qualification"], "expires_at": "2026-12-27T13:00:00Z"}
    require(not Draft202012Validator(schema).is_valid({**payload, field: value}), "EC_DISCOVERY_NO_GRANT")


def test_partial_timeout_digest_invariant():
    from email.message import Message
    from io import BytesIO
    from transport import handler_for
    class Reader:
        def __init__(self):
            self.count = 0
        def read1(self, size):
            self.count += 1
            if self.count == 1:
                return b"{"
            raise TimeoutError()
    class Connection:
        def getpeercert(self, binary_form=False):
            return b"cert"
        def settimeout(self, timeout):
            pass
    handler = handler_for(None, {hashlib.sha256(b"cert").hexdigest(): "principal"}, {})
    obj = handler.__new__(handler)
    obj.connection, obj.path, obj.rfile, obj.wfile = Connection(), "/ec1/submit_job", Reader(), BytesIO()
    obj.headers = Message()
    obj.headers["Content-Type"] = "application/json"
    obj.headers["Content-Length"] = "2"
    statuses = []
    obj.send_response = statuses.append
    obj.send_header = lambda *args: None
    obj.end_headers = lambda: None
    obj.do_POST()
    payload = json.loads(obj.wfile.getvalue())
    require(statuses == [408] and payload["request_digest"] == "sha256:" + hashlib.sha256(b"{").hexdigest(),
            "EC_TIMEOUT_PARTIAL_DIGEST")
