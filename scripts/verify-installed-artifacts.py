#!/usr/bin/env python3
"""Read-only activation verification of installed model, engine and CLI artifacts.

The verifier never materializes, downloads or mutates artifacts.  It compares
digests observed on a host against the authoritative system spec and the pinned
host-vars values, and fails closed on any missing, mismatched or expired item.
It is intended to run as a deployment preflight before gateway/worker activation
so that a divergent artifact cannot be promoted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "spec/aihost-system.spec.yml"
HOST_VARS = ROOT / "inventory/production/host_vars"
MISMATCH_EXIT = 78
HEX64 = __import__("re").compile(r"^[0-9a-f]{64}$")


class VerificationError(Exception):
    """Fail-closed verification error."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def receipt_digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def load_spec(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise VerificationError(f"cannot read system spec {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise VerificationError("system spec must be a mapping")
    return data


def digest(value: Any) -> str | None:
    text = str(value or "").removeprefix("sha256:").strip().lower()
    return text if HEX64.fullmatch(text) else None


def expected_from_spec(spec: dict[str, Any]) -> dict[str, str]:
    """Build the authoritative digest map for artifacts we can verify on disk."""
    expected: dict[str, str] = {}
    for name, model in sorted(spec.get("models", {}).items()):
        if model.get("lifecycle") != "active":
            continue
        # Prefer explicit raw byte pins for on-disk verification.  artifact_sha256
        # remains the logical gateway artifact_digest bound by the release manifest.
        raw_pins = model.get("artifact_file_sha256") or model.get("artifact_sha256") or []
        for index, value in enumerate(raw_pins):
            found = digest(value)
            if found:
                expected[f"model:{name}:{index}"] = found
    for name, engine in sorted(spec.get("engines", {}).items()):
        if engine.get("lifecycle") != "active":
            continue
        found = digest(engine.get("runtime_digest"))
        if found:
            expected[f"engine:{name}"] = found
    return expected


def expected_cli_from_host_vars(host_vars_dir: Path = HOST_VARS) -> dict[str, str]:
    """Pin the strata CLI digest per host from production inventory."""
    result: dict[str, str] = {}
    for path in sorted(host_vars_dir.glob("*.yml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        found = digest(data.get("strata_worker_cli_sha256"))
        if found:
            result[path.stem] = found
    return result


def _walk_valid_until(value: Any, path: str, out: list[tuple[str, Any]]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            if key == "valid_until":
                out.append((child, item))
            _walk_valid_until(item, child, out)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk_valid_until(item, f"{path}[{index}]", out)


def expiry_checks(spec: dict[str, Any], as_of: datetime) -> list[str]:
    """Machine-enforce every declared capability/evidence valid_until anywhere in the spec."""
    errors: list[str] = []
    declared: list[tuple[str, Any]] = []
    _walk_valid_until(spec, "", declared)
    for path, raw in declared:
        try:
            deadline = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            errors.append(f"{path} has malformed valid_until {raw!r}")
            continue
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if as_of >= deadline:
            errors.append(f"{path} valid_until expired at {deadline.isoformat()}")
    return errors


def observed_entries(observed: dict[str, Any], host: str) -> dict[str, tuple[str, str]]:
    """Return {artifact_key: (digest, source)} for a host.

    ``artifacts`` are locally hashed files or container metadata; ``reported``
    are worker-reported runtime digests (for example the locked Loom Python
    runtime fingerprint) that cannot be hashed as a single file.  Both are
    checked fail-closed and labelled with their source.
    """
    hosts = observed.get("hosts") if isinstance(observed, dict) else None
    entry = hosts.get(host) if isinstance(hosts, dict) else None
    result: dict[str, tuple[str, str]] = {}
    if isinstance(entry, dict):
        for section, source in (("artifacts", "hash"), ("runtime", "runtime"),
                                ("reported", "reported")):
            values = entry.get(section)
            if isinstance(values, dict):
                for key, value in values.items():
                    result[str(key)] = (str(value).strip().lower(), source)
    return result


def verify(spec: dict[str, Any], observed: dict[str, Any], *, as_of: datetime,
           cli_by_host: dict[str, str] | None = None) -> dict[str, Any]:
    errors: list[str] = []
    expected = expected_from_spec(spec)
    cli = cli_by_host or expected_cli_from_host_vars()
    checks: list[dict[str, Any]] = []

    hosts = observed.get("hosts") if isinstance(observed, dict) else None
    if not isinstance(hosts, dict) or not hosts:
        errors.append("observed evidence has no hosts")
        hosts = {}

    seen: set[str] = set()
    for host in sorted(hosts):
        actual = observed_entries(observed, host)
        host_cli = cli.get(host)
        allowed = dict(expected)
        if host_cli:
            allowed["strata_cli"] = host_cli
        for key in sorted(actual):
            got, source = actual[key]
            want = allowed.get(key)
            if want is None:
                # An artifact not pinned by the spec or inventory is not trusted.
                checks.append({"host": host, "artifact": key, "status": "UNPINNED",
                               "source": source, "expected_sha256": None,
                               "observed_sha256": got})
                errors.append(f"{host}: unpinned artifact {key} is not declared in spec/inventory")
                continue
            seen.add(key)
            ok = digest(got) == want
            checks.append({
                "host": host,
                "artifact": key,
                "source": source,
                "expected_sha256": want,
                "observed_sha256": got,
                "status": "PASS" if ok else "FAIL",
            })
            if not ok:
                errors.append(f"{host}: {key} observed {got!r} != pinned {want}")
        if host_cli:
            if "strata_cli" not in actual:
                errors.append(f"{host}: required strata_cli attestation is missing")
            else:
                seen.add("strata_cli")

    # Every active artifact pinned by the spec must be attested by at least one host.
    for key in sorted(expected):
        if key not in seen:
            errors.append(f"no host attested expected artifact {key}")

    errors.extend(expiry_checks(spec, as_of))
    result: dict[str, Any] = {
        "schema_version": "1.0.0",
        "as_of": as_of.isoformat(),
        "ok": not errors,
        "status": "ok" if not errors else "mismatch",
        "checks": checks,
        "errors": errors,
    }
    result["receipt_sha256"] = receipt_digest(result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC)
    parser.add_argument("--observed", type=Path, required=True,
                        help="JSON file of host-observed artifact digests")
    parser.add_argument("--output", type=Path, help="write the JSON receipt here")
    parser.add_argument("--as-of", help="ISO-8601 timestamp for valid_until checks")
    parser.add_argument("--json", action="store_true", help="print the receipt as JSON")
    args = parser.parse_args(argv)

    try:
        spec = load_spec(args.spec)
        observed = json.loads(args.observed.read_text(encoding="utf-8"))
        as_of = (datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
                 if args.as_of else datetime.now(timezone.utc))
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
        receipt = verify(spec, observed, as_of=as_of)
    except (OSError, json.JSONDecodeError, VerificationError) as exc:
        print(f"installed-artifact verification error: {exc}", file=sys.stderr)
        return MISMATCH_EXIT

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(receipt, sort_keys=True))
    elif not receipt["ok"]:
        print("\n".join(receipt["errors"]), file=sys.stderr)
    else:
        print(f"verify-installed-artifacts: OK ({len(receipt['checks'])} checks)")
    return 0 if receipt["ok"] else MISMATCH_EXIT


if __name__ == "__main__":
    raise SystemExit(main())
