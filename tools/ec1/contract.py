"""Normative EC-1 inventory identity and validation."""
import json
from decimal import Decimal
import re

from canonical import digest

FIELDS = frozenset({"format", "protocol_version", "digest_algorithm", "provider_source_commit",
                    "files", "schemas", "operations", "fixtures", "canonical_vectors",
                    "receipt_vector", "adrs", "digest"})


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def parse_unique(text):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "duplicate property")
            result[key] = value
        return result
    def number(token):
        require(len(token) <= 256, "numeric token length")
        exponent = re.search(r"[eE]([+-]?\d+)$", token)
        require(not exponent or abs(int(exponent.group(1))) <= 256, "numeric exponent")
        value = Decimal(token)
        require(value == value.to_integral_value() and abs(value) <= 9007199254740991,
                "numeric safe integer")
        return int(value)

    return json.loads(text, object_pairs_hook=pairs, parse_int=number, parse_float=number,
                      parse_constant=lambda _: require(False, "numeric constant"))


def preimage(manifest):
    require(isinstance(manifest, dict) and set(manifest) == FIELDS, "manifest fields")
    return {key: value for key, value in manifest.items() if key != "digest"}


def ordered(values):
    return values == sorted(set(values), key=lambda value: value.encode("utf-16-be"))


def valid_path(path):
    return (isinstance(path, str) and path and not path.startswith("/")
            and "\\" not in path and all(p not in ("", ".", "..") for p in path.split("/")))


def verify_contract(manifest, pin=None):
    body = preimage(manifest)
    require(body["format"] == "EC-1-byte-inventory-v2" and body["digest_algorithm"] == "sha256",
            "unsupported manifest schema")
    require(isinstance(body["protocol_version"], str) and
            re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", body["protocol_version"]), "protocol version")
    require(isinstance(body["provider_source_commit"], str) and
            re.fullmatch(r"[0-9a-f]{40}", body["provider_source_commit"]), "provider revision")
    files = body["files"]
    require(isinstance(files, list) and files, "file inventory")
    paths = []
    for entry in files:
        require(isinstance(entry, dict) and set(entry) == {"path", "bytes", "sha256"}, "file fields")
        require(valid_path(entry["path"]) and (type(entry["bytes"]) is int or
                type(entry["bytes"]) is float and entry["bytes"].is_integer())
                and 0 <= entry["bytes"] <= 9007199254740991
                and isinstance(entry["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]),
                "file entry")
        paths.append(entry["path"])
    require(ordered(paths), "file ordering")
    for field in ("schemas", "adrs"):
        values = body[field]
        require(isinstance(values, list) and all(valid_path(p) and p in paths for p in values)
                and ordered(values), field)
    require(isinstance(body["operations"], dict) and body["operations"], "operations")
    for target in body["operations"].values():
        require(isinstance(target, str) and target.split("#", 1)[0] in body["schemas"], "operation target")
    require(isinstance(body["fixtures"], list), "fixtures")
    fixture_paths = []
    for fixture in body["fixtures"]:
        require(isinstance(fixture, dict) and set(fixture) == {"path", "scenario"}
                and fixture["path"] in paths and isinstance(fixture["scenario"], str)
                and fixture["scenario"], "fixture")
        fixture_paths.append(fixture["path"])
    require(ordered(fixture_paths), "fixture ordering")
    require(body["canonical_vectors"] in paths and body["receipt_vector"] in paths, "vector paths")
    identity = digest(body)
    require(manifest["digest"] == identity, "manifest digest")
    require(pin is None or pin == identity, "obsolete contract pin")
    return identity
