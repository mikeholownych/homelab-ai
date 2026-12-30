#!/usr/bin/env python3
"""EPQ-16 machine-verifiable assurance case and release-gate tracker.

Records may be VERIFIED only when release-bound, current, independently
verified evidence satisfies the L3 gate.  All commands are read-only except
``render-tracker``, which writes the two generated tracker artefacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parents[1]
RECORD_SCHEMA = ROOT / "schemas/assurance-case-record.schema.json"
TRACKER_SCHEMA = ROOT / "schemas/assurance-tracker.schema.json"
RECORDS_DIR = ROOT / "assurance/records"
TRACKER_JSON = ROOT / "assurance/EPQ-1.0-tracker.json"
TRACKER_MD = ROOT / "docs/assurance/EPQ-1.0-tracker.md"
WORK_PACKAGES = tuple(f"EPQ-{index:02d}" for index in range(1, 17))
CONFIG_INPUTS = (
    "spec/aihost-system.spec.yml",
    "inventory/production/host_vars/ai-5820-01.yml",
    "inventory/production/host_vars/ai-ms-s1-max-01.yml",
    "profiles/hardware/d5820_dual_b65.yml",
    "profiles/hardware/ms_s1_max_strix_halo.yml",
    "schemas/assurance-case-record.schema.json",
    "schemas/assurance-tracker.schema.json",
)
GENERATED_AT = "2026-12-18T00:00:00Z"


class AssuranceError(Exception):
    """Validation or verification failure."""


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AssuranceError(f"cannot read JSON {path}: {exc}") from exc


def normalized_spec_bytes(root: Path) -> bytes:
    path = root / "spec/aihost-system.spec.yml"
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec.get("release_binding", {})["release_manifest_digest"] = None
    return yaml.safe_dump(spec, sort_keys=True, allow_unicode=True, width=4096).encode("utf-8")


def latest_manifest(root: Path) -> Path:
    # Selection is controlled by the explicit system-spec binding. A directory
    # name or timestamp never authorizes a release. Signature verification is
    # performed separately by the release verifier.
    spec = yaml.safe_load((root / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    digest = spec.get("release_binding", {}).get("release_manifest_digest")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise AssuranceError("explicit release manifest digest is required")
    matches = []
    for path in (root / "evidence/releases").glob("*/release-manifest.json"):
        if path.is_symlink() or path.parent.is_symlink():
            raise AssuranceError("symlink release manifest is forbidden")
        manifest = load_json(path)
        if not isinstance(manifest, dict) or not isinstance(manifest.get("signature"), dict):
            raise AssuranceError("invalid release manifest or signature shape")
        if manifest["signature"].get("signed_payload_sha256") == digest:
            matches.append(path)
    if len(matches) != 1:
        raise AssuranceError("release binding must select exactly one manifest")
    return matches[0]


def release_identity(root: Path, manifest_path: Path) -> dict[str, str]:
    manifest = load_json(manifest_path)
    spec = yaml.safe_load((root / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    bound = spec.get("release_binding", {}).get("release_manifest_digest")
    expected = manifest["signature"]["signed_payload_sha256"]
    if bound != expected:
        raise AssuranceError("system spec release binding does not match the selected manifest")
    payload = canonical_json({key: value for key, value in manifest.items() if key != "signature"})
    if sha256_bytes(payload) != expected:
        raise AssuranceError("release manifest signed payload digest is inconsistent")
    return {
        "version": spec.get("spec_revision", "unknown"),
        "commit": manifest["source"]["commit"],
        "release_manifest_digest": expected,
        "system_spec_digest": sha256_bytes(normalized_spec_bytes(root)),
    }


def config_digest(root: Path, release: dict[str, str]) -> str:
    values = {
        "system_spec_digest": release["system_spec_digest"],
        "release_manifest_digest": release["release_manifest_digest"],
        "inputs": {
            rel: sha256_file(root / rel) if (root / rel).is_file() else None
            for rel in CONFIG_INPUTS
        },
    }
    return sha256_bytes(canonical_json(values))


def evidence_digest(entries: list[dict[str, Any]]) -> str:
    normalized = sorted(
        (
            {"evidence_id": entry["evidence_id"], "path": entry["path"], "sha256": entry["sha256"]}
            for entry in entries
        ),
        key=lambda item: (item["path"], item["sha256"], item["evidence_id"]),
    )
    return sha256_bytes(canonical_json(normalized))


def verification_digest(record: dict[str, Any]) -> str:
    """Canonical digest binding a claim's verifier to its release and evidence.

    The verification_digest field itself is excluded, as is any evidence content
    that is already covered by evidence_digest.  This keeps the value stable
    while still changing whenever the verifier, release, config or evidence set
    changes.
    """
    verification = record["verification"]
    value = {
        "claim_id": record["claim_id"],
        "release_manifest_digest": record["release"]["release_manifest_digest"],
        "system_spec_digest": record["release"]["system_spec_digest"],
        "config_digest": record["config_digest"],
        "evidence_digest": record["evidence_digest"],
        "verifier": verification["verifier"],
        "executed_at": verification["executed_at"],
        "exit_code": verification["exit_code"],
        "independent": verification["independent"],
    }
    return sha256_bytes(canonical_json(value))


def blockers_from_notes(record: dict[str, Any]) -> list[str]:
    notes = record.get("notes", "")
    prefix = "BLOCKERS:"
    if not notes.startswith(prefix):
        return []
    head = notes.splitlines()[0][len(prefix):].strip()
    return [item.strip() for item in head.split(";") if item.strip()]


def load_records(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for epq_id in WORK_PACKAGES:
        path = RECORDS_DIR if root == ROOT else root / "assurance/records"
        record = load_json(path / f"{epq_id}.json")
        records[epq_id] = record
    return records


def schema_errors(value: Any, schema_path: Path) -> list[str]:
    schema = load_json(schema_path)
    validator = jsonschema.Draft202012Validator(schema)
    return sorted(error.message for error in validator.iter_errors(value))


def record_errors(record: dict[str, Any]) -> list[str]:
    errors = schema_errors(record, RECORD_SCHEMA)
    if record.get("claim_id") != record.get("work_package"):
        errors.append("claim_id must equal work_package for seed records")
    if not blockers_from_notes(record) and record.get("state") != "VERIFIED":
        errors.append("non-verified record must list blockers in notes")
    if record.get("state") == "VERIFIED":
        verification = record.get("verification", {})
        if verification.get("independent") is not True:
            errors.append("VERIFIED record requires independent verification")
        if verification.get("executed_at") is None:
            errors.append("VERIFIED record requires an executed verification timestamp")
        if verification.get("verification_digest") != verification_digest(record):
            errors.append("VERIFIED record verification_digest is missing or inconsistent")
        if blockers_from_notes(record):
            errors.append("VERIFIED record must not retain blockers")
        scopes = {entry.get("scope") for entry in record.get("evidence", [])}
        if not scopes.intersection({"ci", "live-probe", "installed-host", "independent-review"}):
            errors.append("VERIFIED record requires independently executed evidence (ci/live-probe/installed-host/review)")
        paths = [entry.get("path", "") for entry in record.get("evidence", [])]
        if not any(path.startswith("evidence/releases/") for path in paths):
            errors.append("VERIFIED record requires release-manifest-bound evidence")
        if not any(path in {"spec/aihost-system.spec.yml", "docs/system-spec.md"} for path in paths):
            errors.append("VERIFIED record requires system-spec-bound evidence")
    return errors


def validate(root: Path) -> int:
    errors: list[str] = []
    records = load_records(root)
    for epq_id, record in records.items():
        errors.extend(f"{epq_id}: {error}" for error in record_errors(record))
    tracker_path = TRACKER_JSON if root == ROOT else root / "assurance/EPQ-1.0-tracker.json"
    tracker = load_json(tracker_path)
    errors.extend(f"tracker: {error}" for error in schema_errors(tracker, TRACKER_SCHEMA))
    expected_satisfied = sum(1 for record in records.values() if record["state"] == "VERIFIED")
    if tracker["satisfied"] != expected_satisfied:
        errors.append(f"tracker satisfied={tracker['satisfied']} but records contain {expected_satisfied} VERIFIED")
    for entry in tracker["work_packages"]:
        record = records.get(entry["epq_id"])
        if not record:
            errors.append(f"tracker references unknown {entry['epq_id']}")
            continue
        if entry["state"] != record["state"]:
            errors.append(f"{entry['epq_id']}: tracker state differs from record")
        if entry["claim_ids"] != [record["claim_id"]]:
            errors.append(f"{entry['epq_id']}: tracker claim_ids differ from record")
        if entry["blockers"] != blockers_from_notes(record):
            errors.append(f"{entry['epq_id']}: tracker blockers differ from record notes")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"validate: OK ({len(records)} records, {expected_satisfied}/16 VERIFIED)")
    return 0


def verify_history(root: Path, records: dict[str, dict[str, Any]]) -> None:
    """Verify the explicitly ordered, byte-bound archived predecessor chain."""
    index = load_json(root / "assurance/history-index.json")
    if not isinstance(index, dict) or set(index) - set(WORK_PACKAGES):
        raise AssuranceError("invalid predecessor index")
    for epq_id, current in records.items():
        entries = index.get(epq_id, [])
        if not isinstance(entries, list):
            raise AssuranceError("invalid predecessor index")
        previous = None
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict) or set(entry) != {"path", "sha256"}:
                raise AssuranceError("invalid predecessor entry")
            if not isinstance(entry["path"], str):
                raise AssuranceError("invalid predecessor path")
            rel = Path(entry["path"])
            if (len(rel.parts) != 4 or rel.parts[:2] != ("assurance", "history")
                    or rel.name != epq_id + ".json" or rel in seen):
                raise AssuranceError("invalid predecessor path")
            seen.add(rel)
            path = root / rel
            if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
                raise AssuranceError("missing predecessor archive")
            if sha256_file(path) != entry["sha256"]:
                raise AssuranceError("predecessor archive digest mismatch")
            archived = load_json(path)
            if not isinstance(archived, dict) or archived.get("previous_record_digest") != previous:
                raise AssuranceError("predecessor archive link mismatch")
            previous = entry["sha256"]
        if current.get("previous_record_digest") != previous:
            raise AssuranceError(f"{epq_id}: predecessor link mismatch")


def verify(root: Path, manifest_path: Path) -> int:
    errors: list[str] = []
    if validate(root) != 0:
        return 1
    try:
        verify_history(root, load_records(root))
    except AssuranceError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    release = release_identity(root, manifest_path)
    expected_config = config_digest(root, release)
    spec = yaml.safe_load((root / "spec/aihost-system.spec.yml").read_text(encoding="utf-8"))
    expected_engines = {
        name: value["runtime_digest"].removeprefix("sha256:")
        for name, value in spec.get("engines", {}).items() if value.get("lifecycle") == "active"
    }
    expected_models = {
        name: value["artifact_sha256"][0]
        for name, value in spec.get("models", {}).items()
        if value.get("lifecycle") == "active" and value.get("artifact_sha256")
    }
    for epq_id, record in load_records(root).items():
        if record["release"] != release:
            errors.append(f"{epq_id}: release binding is stale")
        if record["config_digest"] != expected_config:
            errors.append(f"{epq_id}: config_digest is stale")
        if record["engine_digests"] != expected_engines:
            errors.append(f"{epq_id}: engine_digests do not match the release")
        if record["model_digests"] != expected_models:
            errors.append(f"{epq_id}: model_digests do not match the release")
        actual_evidence = []
        for entry in record["evidence"]:
            path = root / entry["path"]
            if not path.is_file():
                errors.append(f"{epq_id}: evidence file is missing: {entry['path']}")
                continue
            if sha256_file(path) != entry["sha256"]:
                errors.append(f"{epq_id}: evidence digest mismatch: {entry['path']}")
            actual_evidence.append(entry)
        if record["evidence_digest"] != evidence_digest(actual_evidence):
            errors.append(f"{epq_id}: evidence_digest is inconsistent")
        if record["state"] == "VERIFIED" and record["verification"].get("exit_code") != 0:
            errors.append(f"{epq_id}: VERIFIED record has a failing verifier")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    satisfied = sum(1 for record in load_records(root).values() if record["state"] == "VERIFIED")
    print(f"verify: OK ({satisfied}/16 verified; digests current)")
    return 0


def render_tracker(root: Path, manifest_path: Path) -> int:
    release = release_identity(root, manifest_path)
    records = load_records(root)
    tracker = {
        "schema_version": "1.0.0",
        "assessment_id": "EPQ-1.0",
        "release_gate": "L3-ENTERPRISE-PRODUCTION-READY",
        "release_manifest_digest": release["release_manifest_digest"],
        "system_spec_digest": release["system_spec_digest"],
        "satisfied": sum(1 for record in records.values() if record["state"] == "VERIFIED"),
        "total": len(WORK_PACKAGES),
        "generated_at": GENERATED_AT,
        "work_packages": [
            {
                "epq_id": epq_id,
                "state": records[epq_id]["state"],
                "claim_ids": [records[epq_id]["claim_id"]],
                "blockers": blockers_from_notes(records[epq_id]),
            }
            for epq_id in WORK_PACKAGES
        ],
    }
    errors = schema_errors(tracker, TRACKER_SCHEMA)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    tracker_path = TRACKER_JSON if root == ROOT else root / "assurance/EPQ-1.0-tracker.json"
    md_path = TRACKER_MD if root == ROOT else root / "docs/assurance/EPQ-1.0-tracker.md"
    tracker_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    tracker_path.write_text(json.dumps(tracker, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        "# EPQ-1.0 assurance tracker",
        "",
        f"- Release gate: `{tracker['release_gate']}`",
        f"- Satisfied: **{tracker['satisfied']}/{tracker['total']}**",
        f"- Release manifest digest: `{tracker['release_manifest_digest']}`",
        f"- System spec digest: `{tracker['system_spec_digest']}`",
        f"- Generated at: `{tracker['generated_at']}`",
        "",
        "No claim is marked VERIFIED until release-bound, current, independently verified",
        "evidence exists. This tracker is the authoritative machine state; it is regenerated",
        "from `assurance/records/EPQ-*.json` by `scripts/assurance_case.py render-tracker`.",
        "",
        "| Work package | State | Blockers |",
        "|---|---|---|",
    ]
    for entry in tracker["work_packages"]:
        blockers = ", ".join(f"`{item}`" for item in entry["blockers"]) or "—"
        lines.append(f"| {entry['epq_id']} | `{entry['state']}` | {blockers} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"render-tracker: OK ({tracker['satisfied']}/{tracker['total']})")
    return 0


def invalidate(root: Path, changed_path: str, now: datetime) -> int:
    records = load_records(root)
    affected: list[dict[str, Any]] = []
    for epq_id, record in records.items():
        reasons: list[str] = []
        for trigger in record["requalification_triggers"]:
            paths = trigger.get("paths", [])
            if any(changed_path == path or changed_path.startswith(path.rstrip("/") + "/") for path in paths):
                reasons.append(f"{trigger['type']}: {trigger['condition']}")
            if trigger["type"] == "time_expiry" and trigger.get("max_age_days"):
                collected = datetime.fromisoformat(record["evidence"][0]["collected_at"].replace("Z", "+00:00"))
                if (now - collected).days > trigger["max_age_days"]:
                    reasons.append("time_expiry: evidence age exceeds max_age_days")
        if reasons:
            affected.append({"claim_id": epq_id, "state": record["state"], "reasons": reasons})
    print(json.dumps({
        "changed_path": changed_path,
        "checked_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "affected": affected,
        "gate_blocked": bool(affected),
    }, sort_keys=True))
    return 0


def gate(root: Path, manifest_path: Path) -> int:
    if verify(root, manifest_path) != 0:
        return 1
    tracker = load_json(TRACKER_JSON if root == ROOT else root / "assurance/EPQ-1.0-tracker.json")
    if tracker["satisfied"] != 16 or tracker["total"] != 16:
        print(f"release gate refused: {tracker['satisfied']}/{tracker['total']} claims VERIFIED", file=sys.stderr)
        return 1
    print("release gate: 16/16 VERIFIED")
    return 0


def digest_files(paths: list[str]) -> int:
    entries = []
    for raw in paths:
        path = Path(raw)
        entries.append({
            "evidence_id": path.name,
            "path": str(path),
            "sha256": sha256_file(path),
            "collected_at": GENERATED_AT,
            "collector": "assurance-case-digest",
            "scope": "source",
        })
    print(evidence_digest(entries))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--manifest", type=Path, help="release manifest (default: latest under evidence/releases)")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("validate", "validate schemas, records and tracker consistency"),
        ("verify", "verify release/config/engine/model/evidence digest currency"),
        ("gate", "enforce 16/16 VERIFIED for release promotion"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.set_defaults(func=name)
    render = sub.add_parser("render-tracker", help="regenerate tracker JSON and Markdown")
    render.set_defaults(func="render-tracker")
    invalidate_cmd = sub.add_parser("invalidate", help="report records affected by a changed path")
    invalidate_cmd.add_argument("--changed-path", required=True)
    invalidate_cmd.add_argument("--now", default=GENERATED_AT)
    invalidate_cmd.set_defaults(func="invalidate")
    digest_cmd = sub.add_parser("digest", help="print canonical evidence digest for files")
    digest_cmd.add_argument("--files", nargs="+", required=True)
    digest_cmd.set_defaults(func="digest")
    verification_cmd = sub.add_parser(
        "verification-digest", help="print canonical verification digest for a claim record"
    )
    verification_cmd.add_argument("--claim", required=True)
    verification_cmd.set_defaults(func="verification-digest")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = args.root.resolve()
    try:
        if args.func == "digest":
            return digest_files(args.files)
        if args.func == "verification-digest":
            records = load_records(root)
            if args.claim not in records:
                raise AssuranceError(f"unknown claim: {args.claim}")
            print(verification_digest(records[args.claim]))
            return 0
        if args.func == "invalidate":
            now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
            return invalidate(root, args.changed_path, now)
        manifest = (args.manifest or latest_manifest(root)).resolve()
        if args.func == "validate":
            return validate(root)
        if args.func == "verify":
            return verify(root, manifest)
        if args.func == "render-tracker":
            return render_tracker(root, manifest)
        if args.func == "gate":
            return gate(root, manifest)
        raise AssuranceError(f"unknown command: {args.func}")
    except AssuranceError as exc:
        print(f"assurance error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
