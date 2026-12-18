#!/usr/bin/env python3
"""Capture EPQ-05 key-custody, secret-isolation and access-control evidence."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from orchestrator_runtime import clients as client_mod  # noqa: E402


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(argv: list[str], **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, **kwargs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grafana-host", default="mike@10.0.8.2")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "assurance/evidence/epq-05-key-custody-isolation.json")
    args = parser.parse_args(argv)
    spec_path = ROOT / "spec/aihost-system.spec.yml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    release_digest = spec["release_binding"]["release_manifest_digest"]
    head = run(["git", "rev-parse", "HEAD"], cwd=ROOT).stdout.strip()
    now = datetime.now(timezone.utc).isoformat()

    # Release signing public key fingerprint and repository custody checks.
    module_spec = importlib.util.spec_from_file_location("release_bundle", ROOT / "scripts/release-bundle.py")
    rb = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(rb)
    pub_path = ROOT / "trust/release-signing.pub"
    fingerprint = rb.key_fingerprint(rb.load_public_key(pub_path))
    tracked = run(["git", "ls-files"], cwd=ROOT).stdout.splitlines()
    private_tracked = [p for p in tracked if "release-signing.key" in p or p.endswith(".key") and "trust/" in p]
    pub_text = pub_path.read_text(encoding="utf-8")

    # Live tmpfs runtime secret isolation on the observability host.
    remote = run([
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", args.grafana_host,
        "sudo -n sh -c 'findmnt -no FSTYPE --target /run/aihost-observability; "
        "stat -c \"%a %U:%G %n\" /run/aihost-observability/*'",
    ], timeout=30)
    tmpfs_lines = [line.strip() for line in remote.stdout.splitlines() if line.strip()]
    tmpfs_type = tmpfs_lines[0] if tmpfs_lines else None
    tmpfs_files = []
    for line in tmpfs_lines[1:]:
        parts = line.split(None, 2)
        if len(parts) == 3:
            tmpfs_files.append({"mode": parts[0], "owner": parts[1], "path": parts[2]})
    tmpfs_ok = (remote.returncode == 0 and tmpfs_type == "tmpfs"
                and len(tmpfs_files) >= 2
                and all(item["mode"] == "600" and item["owner"] == "root:root" for item in tmpfs_files))

    vault_secrets_task = ROOT / "roles/vault_secrets/tasks/main.yml"
    obs_secrets_unit = ROOT / "roles/observability/templates/aihost-observability-secrets.service.j2"
    isolation_source_ok = (
        "tmpfs" in vault_secrets_task.read_text(encoding="utf-8")
        and 'mode: "0600"' in vault_secrets_task.read_text(encoding="utf-8")
        and "tmpfs" in obs_secrets_unit.read_text(encoding="utf-8")
    )

    # Access-control matrix bound to the authoritative spec and runtime scope constants.
    matrix = spec.get("access_control_matrix") or {}
    principals = matrix.get("principals") or {}
    declared_scopes = {p: set(v.get("scopes") or []) for p, v in principals.items() if isinstance(v, dict)}
    scope_matrix_ok = (
        {"workload", "qualification", "monitoring", "admin", "telemetry"} <= {
            s for scopes in declared_scopes.values() for s in scopes
        }
        and declared_scopes.get("unauthenticated") == set()
        and principals.get("workload", {}).get("worker_pinning") == "denied"
        and principals.get("monitoring", {}).get("worker_pinning") == "denied"
        and principals.get("qualification", {}).get("worker_pinning") == "allowed"
        and principals.get("qualification", {}).get("candidate_pinning") == "allowed"
        and principals.get("admin", {}).get("worker_pinning") == "allowed"
        and principals.get("admin", {}).get("candidate_pinning") == "denied"
        and set(client_mod.SCOPES) == {"workload", "qualification", "monitoring", "admin", "telemetry"}
        and set(client_mod.PINNING_SCOPES) == {"admin", "qualification"}
        and set(client_mod.CANDIDATE_PINNING_SCOPES) == {"qualification"}
    )

    rbac_tests = run([
        str(ROOT / ".venv/bin/pytest"),
        "tests/test_wave2_rbac.py", "tests/test_no_secrets.py",
        "tests/test_gateway_auth_hardening.py", "tests/test_vault_contract.py",
        "-q", "--tb=short",
    ], cwd=ROOT, timeout=600)
    tail_lines = [line for line in rbac_tests.stdout.splitlines() if line.strip()][-6:]

    drill_path = ROOT / "assurance/evidence/epq-06-vault-restore-drill.json"
    drill = json.loads(drill_path.read_text(encoding="utf-8")) if drill_path.exists() else {}
    drill_ok = bool(drill.get("ok")) and not drill.get("environment", {}).get("production_vault_contacted", True)

    policy_doc = ROOT / "docs/security/key-custody-and-rotation.md"
    checks = {
        "trust_anchor_is_public_only": "BEGIN PUBLIC KEY" in pub_text and "PRIVATE KEY" not in pub_text,
        "private_signing_key_not_tracked": not private_tracked,
        "key_custody_policy_recorded": policy_doc.is_file(),
        "vault_tmpfs_runtime_mode_0600": tmpfs_ok,
        "secret_isolation_source_checks": isolation_source_ok,
        "access_control_matrix_bound_to_spec": bool(matrix) and scope_matrix_ok,
        "rbac_and_secret_tests_pass": rbac_tests.returncode == 0,
        "isolated_vault_restore_unseal_verified": drill_ok,
    }
    ok = all(checks.values())
    doc = {
        "schema_version": "1.0.0",
        "evidence_id": "EPQ-WAVE4-KEY-CUSTODY-ISOLATION",
        "generated_at": now,
        "baseline_head": head,
        "release_manifest_digest": release_digest,
        "approval_reference": "Operator instruction for EPQ Wave 4 (2026-12-18), Single-Organization Enterprise Standard profile",
        "release_signing": {
            "trust_anchor": "trust/release-signing.pub",
            "trust_anchor_sha256": sha256_file(pub_path),
            "key_fingerprint": fingerprint,
            "public_only": "PRIVATE KEY" not in pub_text,
            "private_key_tracked_paths": private_tracked,
        },
        "custody_policy": {
            "path": str(policy_doc.relative_to(ROOT)),
            "sha256": sha256_file(policy_doc),
        },
        "vault_tmpfs_isolation": {
            "host": args.grafana_host,
            "mount_type": tmpfs_type,
            "files": tmpfs_files,
            "roles_vault_secrets_sha256": sha256_file(vault_secrets_task),
            "observability_secrets_unit_sha256": sha256_file(obs_secrets_unit),
        },
        "isolated_restore_unseal": {
            "evidence": str(drill_path.relative_to(ROOT)),
            "evidence_sha256": sha256_file(drill_path) if drill_path.exists() else None,
            "ok": drill_ok,
            "rto_seconds": (drill.get("timing") or {}).get("rto_seconds"),
            "production_vault_contacted": (drill.get("environment") or {}).get("production_vault_contacted"),
            "sealed_false_after_unseal": (drill.get("checks") or {}).get("sealed_false_after_unseal"),
            "active_leader": (drill.get("checks") or {}).get("active_leader"),
            "approle_login_succeeds": (drill.get("checks") or {}).get("approle_login_succeeds"),
        },
        "access_control_matrix": {
            "spec_sha256": sha256_file(spec_path),
            "principals": principals,
            "boundaries": matrix.get("boundaries"),
            "enforcement": matrix.get("enforcement"),
            "runtime_scopes": list(client_mod.SCOPES),
            "runtime_pinning_scopes": sorted(client_mod.PINNING_SCOPES),
            "runtime_candidate_pinning_scopes": sorted(client_mod.CANDIDATE_PINNING_SCOPES),
        },
        "rbac_tests": {
            "command": ".venv/bin/pytest tests/test_wave2_rbac.py tests/test_no_secrets.py tests/test_gateway_auth_hardening.py tests/test_vault_contract.py -q --tb=short",
            "exit_code": rbac_tests.returncode,
            "tail": tail_lines,
        },
        "checks": checks,
        "ok": ok,
    }
    doc["digest"] = hashlib.sha256(
        json.dumps({k: v for k, v in doc.items() if k != "digest"},
                   sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"ok": ok, "checks": checks, "output": str(args.output)}, sort_keys=True))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
