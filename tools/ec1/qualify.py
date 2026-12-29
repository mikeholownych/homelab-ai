"""Offline EC-1 schema, fixture and canonical-vector qualification."""
import json
import re
from datetime import datetime
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from canonical import canonical, digest, request_digest, manifest_digest, content_digest

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "schemas/ec1"
MAP = {
    "discover_capabilities": "discover-capabilities",
    "submit_job": "submit-job",
    "query_status": "query-status",
    "cancel_job": "cancel-job",
    "fetch_artifact": "artifact-receipt",
    "write_artifact": "artifact-receipt",
    "verify_receipt": "artifact-receipt",
}


def unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key: " + key)
        obj[key] = value
    return obj


def load(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_object,
                      parse_constant=lambda value: reject_constant(value))


def reject_constant(value):
    raise ValueError("invalid JSON constant: " + value)


FORMAT = FormatChecker()


@FORMAT.checks("date-time", raises=(ValueError, TypeError))
def check_datetime(value):
    if not isinstance(value, str):
        return True
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", value):
        return False
    datetime.fromisoformat(value.replace("Z", "+00:00"))
    return True


def require(condition, detail):
    if not condition:
        raise ValueError(f"EC-1 qualification failed: {detail}")


def schema(name):
    return load(BASE / (name + ".schema.json"))


def validate_header(request):
    doc = schema("protocol-envelope")
    header = {key: value for key, value in request.items() if key in doc["properties"]}
    return sorted(Draft202012Validator(doc, format_checker=FORMAT).iter_errors(header),
                  key=lambda e: str(e.path))


def validate_request(operation, request):
    doc = schema(MAP[operation])
    if MAP[operation] == "artifact-receipt":
        doc = {**doc, "$ref": "#/$defs/" + operation}
    return sorted(Draft202012Validator(doc, format_checker=FORMAT).iter_errors(request),
                  key=lambda e: str(e.path))


def qualify():
    for path in sorted(BASE.glob("*.schema.json")):
        Draft202012Validator.check_schema(load(path))
    count = 0
    fixtures = []
    categories = set()
    envelope = schema("protocol-envelope")
    require(set(envelope['properties']['message_type']['enum']) == set(MAP), 'check at line 76')
    header_validator = Draft202012Validator(envelope, format_checker=FORMAT)
    for path in sorted((BASE / "fixtures").glob("*.json")):
        fixture = load(path)
        fixtures.append(fixture)
        Draft202012Validator(schema("conformance-fixture")).validate(fixture)
        categories.add(fixture["category"])
        for step in fixture["operation_sequence"]:
            for item in [step] + ([step["follow_up"]] if "follow_up" in step else []):
                op, request = item["operation"], item["request"]
                errors = validate_request(op, request)
                header = {k: v for k, v in request.items() if k in envelope["properties"]}
                header_errors = list(header_validator.iter_errors(header))
                if fixture["category"] == "incompatibility":
                    require(len(errors) == 1 and errors[0].validator == 'const' and (list(errors[0].path) == ['protocol_version']), errors)
                    require(len(header_errors) == 1 and list(header_errors[0].path) == ['protocol_version'], 'check at line 90')
                else:
                    require(not errors, (path, op, [e.message for e in errors]))
                    require(not header_errors, (path, op, [e.message for e in header_errors]))
                require(request['request_digest'] == request_digest(request), (path, op))
                if op == "write_artifact":
                    import base64
                    import hashlib
                    encoded = request["content_base64url"]
                    content = base64.b64decode(encoded + "=" * (-len(encoded) % 4),
                                               altchars=b"-_", validate=True)
                    require(base64.urlsafe_b64encode(content).decode().rstrip("=") == encoded
                            and len(content) == request["size_bytes"]
                            and "sha256:" + hashlib.sha256(content).hexdigest() == request["content_digest"],
                            "artifact content binding")
                if fixture["category"] == "stale_lease_epoch":
                    state = fixture["initial_state"]
                    require(not state["lease_expired"] and not state["lease_consumed"]
                            and request["admission_fence"]["lease_epoch"] < state["current_lease_epoch"],
                            "stale epoch must be independent of expiry and consumption")
                if fixture["category"] == "replayed_lease":
                    state = fixture["initial_state"]
                    require(not state["lease_expired"] and state["lease_consumed"],
                            "consumed fence must be unexpired")
                if op == "submit_job":
                    require(request['candidate_manifest']['manifest_digest'] == manifest_digest(request['candidate_manifest']), 'check at line 96')
                    previous = fixture["initial_state"].get("previous_submission")
                    if previous and fixture["category"] in {"same_key_duplicate", "changed_key_payload"}:
                        require((previous['content_digest'] == content_digest(request)) == (fixture['category'] == 'same_key_duplicate'), 'check at line 99')
                count += 1
    required = set(schema("conformance-fixture")["properties"]["category"]["enum"])
    require(categories == required, (required - categories, categories - required))
    vectors = load(ROOT / "tools/ec1/vectors.json")
    for vector in vectors:
        require(canonical(vector['input']).hex() == vector['hex'], 'check at line 105')
        require(digest(vector['input']) == vector['digest'], 'check at line 106')
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from canonical import receipt_preimage
    vector = load(ROOT / "tools/ec1/receipt-vector.json")
    receipt = vector["receipt"]
    Draft202012Validator(
        {"$ref": "#/definitions/receipt", "definitions": schema("responses")["definitions"]},
        format_checker=FORMAT,
    ).validate(receipt)
    preimage = receipt_preimage(receipt)
    require(preimage.hex() == vector['preimage_hex'], 'check at line 117')
    import hashlib
    require('sha256:' + hashlib.sha256(preimage).hexdigest() == receipt['digest'], 'check at line 119')
    signature = base64.urlsafe_b64decode(receipt["signature"] + "==")
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(vector["public_key_hex"])).verify(signature, preimage)
    from scenarios import qualify_scenarios
    qualify_scenarios(fixtures)
    return count


if __name__ == "__main__":
    print(f"{qualify()} mapped requests and canonical vectors passed")
